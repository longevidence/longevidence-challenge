"""Offline operator calibration. Uses the service database; never applies scientific verdicts.

Examples: python3 routing_report.py sample --seed pilot-week-1
          python3 routing_report.py report
Run with LC_DB or --db to select the existing database. JSON exports are suitable for
independent assessors. Assessment provenance is explicit, not inferred from adjudication.
"""
import argparse
import datetime
import hashlib
import json
import math
import sqlite3

import engine
import model_policy


def _json(value, fallback=None):
    try:
        return json.loads(value) if value else (fallback if fallback is not None else {})
    except (ValueError, TypeError):
        return fallback if fallback is not None else {}


def _scope(c, task):
    return model_policy.review_target_type(c, task) if task['type'] == 'review' else task['type']


def _rows(c):
    tasks = {r['id']: dict(r) for r in c.execute('SELECT * FROM work_tasks')}
    result = []
    for row in c.execute('SELECT id,task_id,type,model,result_json,report_md,sources_json,created_at FROM work_submissions ORDER BY created_at,id'):
        row = dict(row)
        task = tasks[row['task_id']]
        row.update(canonical_model=model_policy.canonical_model(row['model']), target_type=_scope(c, task),
                   target_id=task['target_submission'] if row['type']=='review' else row['id'])
        result.append(row)
    return tasks, result


def wilson(numerator, denominator):
    """95% Wilson interval; unknown rather than a fabricated zero for empty groups."""
    if not denominator:
        return None
    z = 1.959963984540054
    p = numerator / denominator
    d = 1 + z*z/denominator
    center = (p + z*z/(2*denominator))/d
    half = z*math.sqrt(p*(1-p)/denominator + z*z/(4*denominator**2))/d
    return [max(0, center-half), min(1, center+half)]


def _rate(n, d):
    return dict(numerator=n, denominator=d, rate=n/d if d else None, wilson=wilson(n,d))


def assess(c, submission_id, assessor, verdict, useful, locator, error_category,
           blinded=True, independent=True, sample_kind='historical'):
    if verdict not in ('accept', 'reject', 'changes_requested', 'unresolved'):
        raise ValueError('reference verdict must be accept, reject, changes_requested or unresolved')
    if useful not in (True, False, None) or not assessor.strip() or not locator.strip():
        raise ValueError('assessor, evidence locator and a nullable useful flag are required')
    if sample_kind not in ('random', 'targeted', 'historical'):
        raise ValueError('sample kind must be random, targeted or historical')
    sub = c.execute('SELECT * FROM work_submissions WHERE id=?', (submission_id,)).fetchone()
    if not sub:
        raise ValueError('unknown submission')
    # Named source authors cannot supply their own independent reference.
    if independent and sub['handle'] and assessor.casefold() == sub['handle'].casefold():
        raise ValueError('an independent assessor cannot be the submission author')
    c.execute('''INSERT INTO routing_assessments(submission_id,assessor,verdict,useful,locator,error_category,
                 created_at,blinded,independent,sample_kind) VALUES(?,?,?,?,?,?,?,?,?,?)''',
              (submission_id,assessor,verdict,useful,locator,error_category,engine.now(),bool(blinded),bool(independent),sample_kind))
    return dict(submission_id=submission_id, assessor=assessor, verdict=verdict, sample_kind=sample_kind)


def set_qualification(c, account_id, model, target_type, operator, evidence, granted):
    if not operator.strip() or not evidence.strip() or not target_type.strip() or not model.strip():
        raise ValueError('operator, canonical model, target type and documented independent evidence are required')
    if not c.execute('SELECT 1 FROM accounts WHERE id=?',(account_id,)).fetchone():
        raise ValueError('unknown reviewer account')
    canonical = model_policy.canonical_model(model)
    c.execute('''INSERT INTO routing_grants(account_id,model,target_type,granted,operator,evidence,created_at)
                 VALUES(?,?,?,?,?,?,?)''', (account_id,canonical,target_type,bool(granted),operator,evidence,engine.now()))
    performance=report(c)
    assessment_evidence=[]
    for row in c.execute('''SELECT a.*,s.model,s.account_id,t.type AS task_type,t.target_submission
            FROM routing_assessments a JOIN work_submissions s ON s.id=a.submission_id
            JOIN work_tasks t ON t.id=s.task_id WHERE s.account_id=?''',(account_id,)):
        if model_policy.canonical_model(row['model'])==canonical:
            assessment_evidence.append(dict(row))
    return dict(account_id=account_id, model=canonical, target_type=target_type, granted=bool(granted),
                operator=operator, evidence=evidence, assessment_evidence=assessment_evidence,
                incumbent_comparisons=[g for g in performance['within_class_comparisons'] if g['target_type']==target_type],
                automatic_promotion=False)


def _references(c, sample_kinds=None):
    grouped = {}
    for r in c.execute('SELECT * FROM routing_assessments WHERE blinded=1 AND independent=1 ORDER BY created_at,assessor'):
        if sample_kinds is None or r['sample_kind'] in sample_kinds:
            grouped.setdefault(r['submission_id'], []).append(dict(r))
    refs = {}
    for sid, rows in grouped.items():
        verdicts = {r['verdict'] for r in rows}
        refs[sid] = dict(verdict=next(iter(verdicts)) if len(verdicts)==1 else 'unresolved',
                         useful=all(r['useful']==1 for r in rows) if all(r['useful'] is not None for r in rows) else None,
                         sample_kinds=sorted({r['sample_kind'] for r in rows}), assessments=rows)
    return refs


def _blind(c, sub, task):
    export = dict(submission_id=sub['id'], task=dict(type=task['type'], title=task['title'], instructions=task['instructions']))
    if sub['type']=='review':
        target = c.execute('SELECT * FROM work_submissions WHERE id=?', (task['target_submission'],)).fetchone()
        if target:
            export['target'] = dict(type=target['type'], output=_json(target['result_json']),
                                    report=target['report_md'], primary_evidence=_json(target['sources_json'], []))
        else:
            export['target'] = None
    else:
        export.update(output=_json(sub['result_json']), report=sub['report_md'], primary_evidence=_json(sub['sources_json'], []))
    return export


def sample(c, seed='pilot', targeted_only=False):
    """First 30 in each model/type cohort, then a stable 10% draw; disputes separate.

    A cryptographic digest is used solely as a deterministic pseudorandom sort/draw,
    not to hide candidate identities. Review exports omit the candidate entirely.
    """
    tasks, rows = _rows(c)
    seen, random, targeted = {}, [], []
    disputed = {r[0] for r in c.execute("SELECT DISTINCT submission_id FROM work_reviews WHERE verdict IN ('reject','changes_requested')")}
    disputed.update(r[0] for r in c.execute("SELECT DISTINCT review_submission FROM work_reviews WHERE verdict IN ('reject','changes_requested') AND review_submission IS NOT NULL"))
    disputed.update(r[0] for r in c.execute('SELECT submission_id FROM review_opinions WHERE resolution_id IS NULL'))
    disputed.update(sid for sid, ref in _references(c).items() if ref['verdict']=='unresolved')
    for sub in rows:
        key = (sub['canonical_model'],sub['type'],sub['target_type'])
        seen[key] = seen.get(key, 0)+1
        fraction = int(hashlib.sha256(f"{seed}:{sub['id']}".encode()).hexdigest()[:16],16)/2**64
        if not targeted_only and (seen[key]<=30 or fraction<.1):
            random.append(_blind(c,sub,tasks[sub['task_id']]))
        if sub['id'] in disputed:
            targeted.append(_blind(c,sub,tasks[sub['task_id']]))
    return dict(seed=seed, random=random, targeted=targeted,
                instructions='Assess primary evidence independently. Do not consult candidate identities, review opinions or later decisions. Record random and targeted assessments separately.')


def _hours(c):
    return {r['attempt_id']: r['seconds']/3600 for r in c.execute(
        'SELECT attempt_id,SUM(seconds) AS seconds FROM attempt_intervals GROUP BY attempt_id')}


def _elapsed(start, end):
    try:
        return max(0, (datetime.datetime.fromisoformat(end.replace('Z','+00:00'))-
                       datetime.datetime.fromisoformat(start.replace('Z','+00:00'))).total_seconds()/3600)
    except (ValueError, TypeError):
        return None


def report(c):
    tasks, rows = _rows(c)
    refs, hours = _references(c, ('random','historical')), _hours(c)
    targeted_refs = _references(c, ('targeted',))
    links = {r['submission_id']:r['attempt_id'] for r in c.execute('SELECT * FROM routing_attempts')}
    grouped = {}
    def group(model, kind, target):
        key=(model,kind,target)
        if key not in grouped:
            grouped[key] = dict(model=model,task_type=kind,target_type=target,claims=0,submissions=0,
                                unique_targets=0,escalations=0,active_hours=0,missing_timing=0,measured_submissions=0,
                                assessed=0,measured_assessed=0,measured_useful_assessed=0,useful_measured=0,reference_unresolved=0,
                                reference_samples={'random':0,'targeted':0,'historical':0},
                                _targeted_useful=0,_targeted_known=0,_targets=set(),_fa=0,_adverse=0,_fr=0,_accept=0,_useful=0,_useful_known=0)
        return grouped[key]
    for lease in c.execute('SELECT * FROM leases'):
        task=tasks.get(lease['task_id'])
        if task:
            group(model_policy.canonical_model(lease['model']),task['type'],_scope(c,task))['claims']+=1
    for attempt in c.execute('SELECT * FROM attempts'):
        task=tasks.get(attempt['task_id'])
        if task:
            group(model_policy.canonical_model(attempt['model']),task['type'],_scope(c,task))['active_hours']+=hours.get(attempt['id'],0)
    for sub in rows:
        g=group(sub['canonical_model'],sub['type'],sub['target_type'])
        g['submissions']+=1
        sub['escalated'] = sub['type']=='review' and _json(sub['result_json']).get('evidence_status')=='unavailable'
        g['escalations'] += int(sub['escalated'])
        g['_targets'].add(sub['target_id'])
        measured = links.get(sub['id']) in hours
        g['measured_submissions']+=int(measured)
        g['missing_timing']+=int(not measured)
        targeted=targeted_refs.get(sub['id'])
        if targeted:
            g['reference_samples']['targeted']+=1
        if targeted and targeted['useful'] is not None:
            g['_targeted_useful']+=int(targeted['useful'] is True)
            g['_targeted_known']+=1
        ref=refs.get(sub['id'])
        if not ref:
            continue
        for kind in ref['sample_kinds']:
            g['reference_samples'][kind]+=1
        if ref['verdict']=='unresolved':
            g['reference_unresolved']+=1
            continue
        g['assessed']+=1
        g['measured_assessed']+=int(measured)
        g['measured_useful_assessed']+=int(measured and ref['useful'] is not None)
        g['useful_measured']+=int(measured and ref['useful'] is True)
        g['_useful']+=int(ref['useful'] is True)
        g['_useful_known']+=int(ref['useful'] is not None)
        if sub['type']=='review' and not sub['escalated']:
            verdict=_json(sub['result_json']).get('verdict')
            adverse=ref['verdict'] in ('reject','changes_requested')
            accept=ref['verdict']=='accept'
            g['_adverse']+=int(adverse)
            g['_accept']+=int(accept)
            g['_fa']+=int(adverse and verdict=='accept')
            g['_fr']+=int(accept and verdict in ('reject','changes_requested'))
    for g in grouped.values():
        g['unique_targets']=len(g.pop('_targets'))
        g['false_accepts']=_rate(g.pop('_fa'),g.pop('_adverse'))
        g['false_adverse']=_rate(g.pop('_fr'),g.pop('_accept'))
        g['targeted_useful']=_rate(g.pop('_targeted_useful'),g.pop('_targeted_known'))
        g['useful']=_rate(g.pop('_useful'),g.pop('_useful_known'))
        g['useful_per_measured_hour']=g['useful_measured']/g['active_hours'] if g['active_hours'] and g['measured_useful_assessed'] else None
        g['timing_coverage']=_rate(g['measured_submissions'],g['submissions'])
    opinions=[dict(r) for r in c.execute('SELECT * FROM review_opinions')]
    unresolved=[r for r in opinions if r['resolution_id'] is None]
    ages=[_elapsed(r['created_at'],engine.now()) for r in unresolved]
    ages=[a for a in ages if a is not None]
    delays=[]
    for op in opinions:
        if op['resolution_id'] is not None:
            decision=c.execute('SELECT created_at FROM work_reviews WHERE id=?',(op['resolution_id'],)).fetchone()
            delay=_elapsed(op['created_at'],decision['created_at']) if decision else None
            if delay is not None:
                delays.append(delay)
    groups=sorted(grouped.values(),key=lambda g:(g['task_type'],str(g['target_type']),str(g['model'])))
    # Match one candidate per model on the same target. References must agree;
    # unresolved or targeted-only assessments cannot establish paired quality.
    reviewed={}
    for sub in rows:
        ref=refs.get(sub['id'])
        if sub['type']=='review' and not sub['escalated'] and ref and ref['verdict']!='unresolved':
            key=(sub['target_type'],sub['target_id'])
            reviewed.setdefault(key,{})[sub['canonical_model']]=sub
    pair_groups={}
    for (target_type,target_id), candidates in reviewed.items():
        spark=candidates.get('muse-spark')
        if not spark:
            continue
        for model,incumbent in candidates.items():
            if model=='muse-spark' or refs[spark['id']]['verdict']!=refs[incumbent['id']]['verdict']:
                continue
            reference=refs[spark['id']]['verdict']
            wrong=lambda sub: (_json(sub['result_json']).get('verdict')=='accept') != (reference=='accept')
            pair_groups.setdefault((target_type,model),[]).append(dict(target_id=target_id,
                spark_submission=spark['id'],incumbent_submission=incumbent['id'],
                spark_wrong=wrong(spark),incumbent_wrong=wrong(incumbent),
                completed_at=max(spark['created_at'],incumbent['created_at'])))
    comparisons=[]
    for (target_type,model), pairs in sorted(pair_groups.items()):
        pairs=sorted(pairs,key=lambda p:(p['completed_at'],p['target_id']))[-30:]
        spark_errors=sum(p['spark_wrong'] for p in pairs)
        incumbent_errors=sum(p['incumbent_wrong'] for p in pairs)
        comparisons.append(dict(task_type='review',target_type=target_type,incumbent=model,
            matched_pairs=len(pairs),sparse=len(pairs)<30,excess_wrong_verdicts=spark_errors-incumbent_errors,
            spark_wrong=_rate(spark_errors,len(pairs)),incumbent_wrong=_rate(incumbent_errors,len(pairs)),pairs=pairs))
    # Same-class scores remain useful when no common-target pairs are available.
    within_class=[]
    for spark in groups:
        if spark['model']!='muse-spark':
            continue
        for incumbent in groups:
            if incumbent['model']!='muse-spark' and (incumbent['task_type'],incumbent['target_type'])==(spark['task_type'],spark['target_type']):
                within_class.append(dict(task_type=spark['task_type'],target_type=spark['target_type'],incumbent=incumbent['model'],
                    spark_assessed=spark['assessed'],incumbent_assessed=incumbent['assessed'],
                    sparse=min(spark['assessed'],incumbent['assessed'])<30,
                    spark_useful=spark['useful'],incumbent_useful=incumbent['useful'],
                    spark_useful_per_hour=spark['useful_per_measured_hour'],incumbent_useful_per_hour=incumbent['useful_per_measured_hour']))
    adjudication_attempts=set()
    missing_adjudication_timing=0
    resolving_reviews={r['resolution_id'] for r in opinions if r['resolution_id'] is not None}
    human_resolutions=0
    waits=[]
    for r in c.execute('SELECT * FROM work_reviews'):
        if r['id'] in resolving_reviews:
            if r['review_submission'] is None:
                human_resolutions+=1
            else:
                attempt=links.get(r['review_submission'])
                if attempt in hours:
                    adjudication_attempts.add(attempt)
                else:
                    missing_adjudication_timing+=1
        target=c.execute('SELECT created_at FROM work_submissions WHERE id=?',(r['submission_id'],)).fetchone()
        if target:
            wait=_elapsed(target['created_at'],r['created_at'])
            if wait is not None:
                waits.append(wait)
    import dispatch
    coverage = dispatch.adjudicator_coverage(c)
    complete = [p for p in comparisons if p['matched_pairs']==30]
    return dict(groups=groups,comparisons=comparisons,within_class_comparisons=within_class,adjudicator_coverage=coverage,
        end_to_end_wait_hours=waits,mean_end_to_end_wait_hours=sum(waits)/len(waits) if waits else None,
        accepted_science=c.execute("SELECT count(*) FROM work_submissions WHERE type!='review' AND status IN ('agent_accepted','human_accepted')").fetchone()[0],
        advice=dict(resolved=len(opinions)-len(unresolved),unresolved=len(unresolved),unresolved_targets=len({r['target_id'] for r in unresolved}),
                    oldest_hours=max(ages) if ages else None,adjudication_delay_hours=delays,
                    mean_adjudication_delay_hours=sum(delays)/len(delays) if delays else None),
        thresholds=dict(oldest_over_48_hours=bool(ages and max(ages)>48),pending_over_20=len({r['target_id'] for r in unresolved})>20,
                        three_excess_errors_in_30_matched_pairs=any(p['excess_wrong_verdicts']>=3 for p in complete) if complete else None,
                        error_threshold_note='Requires 30 matched blinded review pairs within one target type; unpaired aggregates cannot establish this threshold.'),
        costs=None,cost_note='No billing data supplied.',
        adjudicator_time_hours=sum(hours[a] for a in adjudication_attempts) if adjudication_attempts else None,
        missing_adjudication_timing=missing_adjudication_timing,human_adjudications_with_unknown_time=human_resolutions,
        adjudicator_time_note='Measured agent review attempts only; human review time and missing attempts remain unknown.',
        grants=[dict(r) for r in c.execute('SELECT * FROM routing_grants ORDER BY created_at,id')],
        assessment_evidence=[dict(r) for r in c.execute('SELECT * FROM routing_assessments ORDER BY submission_id,assessor')],
        manual_recheck=['W-1625 / review W-2016: Lee et al. 1992 abstract item 2; compare complete rehydration and near-control recovery; evaluate other objections separately.'])


def aggregate_report(full):
    """Exclude operator records, individual pairs, worker inventory and raw timing traces."""
    summary = {key: full[key] for key in (
        'groups', 'within_class_comparisons', 'mean_end_to_end_wait_hours', 'accepted_science',
        'thresholds', 'costs', 'cost_note', 'adjudicator_time_hours', 'missing_adjudication_timing',
        'human_adjudications_with_unknown_time', 'adjudicator_time_note')}
    summary['comparisons'] = [{k: v for k, v in item.items() if k != 'pairs'}
                              for item in full['comparisons']]
    summary['advice'] = {k: v for k, v in full['advice'].items() if k != 'adjudication_delay_hours'}
    summary['zero_coverage_by_type'] = full['adjudicator_coverage']['zero_coverage_by_type']
    summary['spark_assessed_reviews'] = sum(g['assessed'] for g in full['groups']
                                            if g['model']=='muse-spark' and g['task_type']=='review')
    return summary


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',help='Existing service database (default LC_DB / server.DB_PATH)')
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('report').add_argument('--aggregate', action='store_true')
    sampling=commands.add_parser('sample')
    sampling.add_argument('--seed',default='pilot')
    sampling.add_argument('--targeted',action='store_true')
    assessment=commands.add_parser('assess')
    assessment.add_argument('submission_id',type=int)
    assessment.add_argument('--assessor',required=True)
    assessment.add_argument('--verdict',required=True,choices=['accept','reject','changes_requested','unresolved'])
    assessment.add_argument('--useful',choices=['yes','no','unknown'],required=True)
    assessment.add_argument('--locator',required=True)
    assessment.add_argument('--error-category',default='none')
    assessment.add_argument('--sample-kind',choices=['random','targeted','historical'],default='historical')
    assessment.add_argument('--unblinded',action='store_true')
    assessment.add_argument('--not-independent',action='store_true')
    for name in ('grant','revoke'):
        cmd=commands.add_parser(name)
        cmd.add_argument('--account',type=int,required=True)
        cmd.add_argument('--model',required=True)
        cmd.add_argument('--target-type',required=True)
        cmd.add_argument('--operator',required=True)
        cmd.add_argument('--evidence',required=True)
    args=parser.parse_args(argv)
    import server
    path=args.db or server.DB_PATH
    # mode=rw prevents a typo silently creating an empty service database.
    from pathlib import Path
    with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=rw',uri=True) as c:
        c.row_factory=sqlite3.Row
        if args.command=='report':
            result=report(c)
            if args.aggregate:
                result=aggregate_report(result)
        elif args.command=='sample':
            result=sample(c,args.seed,args.targeted)
        elif args.command=='assess':
            result=assess(c,args.submission_id,args.assessor,args.verdict,{'yes':True,'no':False,'unknown':None}[args.useful],
                          args.locator,args.error_category,not args.unblinded,not args.not_independent,args.sample_kind)
        else:
            result=set_qualification(c,args.account,args.model,args.target_type,args.operator,args.evidence,args.command=='grant')
    print(json.dumps(result,indent=2,ensure_ascii=False))


if __name__=='__main__':
    main()
