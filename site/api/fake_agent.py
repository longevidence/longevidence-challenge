"""Deterministic stand-in for a donor's agent, used by tests. Reads a worker prompt on stdin and prints
a valid submission envelope for the task type. FAKE_OUTCOME=falsify makes red-teams and tests falsify hypotheses."""
import json
import os
import re
import sys

LONG = 'This report explains what was checked, which sources were read, what was found and what remains uncertain. ' * 3
SRC = [{'url': 'https://example.org/paper', 'note': 'primary source used for this test fixture', 'read': 'full_text'}]
DATA = [{'name': 'Released kinetics', 'url': 'https://example.org/data', 'version': 'v1', 'accessed': '2026-12-01'}]


def result_for(task, outcome='pass', serial=0):
    t = task['type']
    tag = f' (fixture {serial})'
    if t == 'catalogue':
        return dict(summary='A model with restricted access', resources=[dict(kind='model', name='Example',
                    url='https://example.org/model', access='closed', source=SRC[0]['url'],
                    finding='Only aggregate results have been published.', locator='Availability, p. 8')])
    if t == 'map':
        return dict(summary='Best published result is far from the target; the main limit is measurement coverage.' + tag,
                    target_gap='About a factor of three from the organizers target on the main metric.',
                    state_of_the_art=[dict(finding='Best measured value so far', number='3.2', source='https://doi.org/10.1000/a')],
                    bottlenecks=['Sparse paired measurements'], datasets=[dict(name='Example set', url='https://example.org/data', what='kinetics')],
                    open_questions=['Which assay differences explain the spread?'], contradictions=[])
    if t == 'audit':
        return dict(claim='The study establishes the effect in humans.' + tag, verdict='not_supported', source={'url': 'https://doi.org/10.1000/b'},
                    findings=[dict(point='Only a biomarker was measured', location='Results, Table 2', uncertainty='small sample')], defects=[], reproduced=None)
    if t == 'hypothesize':
        return dict(question='Can flexibility predict enzyme turnover?',hidden_assumption='The measurement conditions are comparable.',
                    bull_case='The observed association motivates a test.',bear_case='Temperature could explain the entire signal.',
                    competing_explanation='Different assay temperatures affect turnover.',what_remains_untested='Independent datasets have yet to be checked.',
                    what_would_change='A failed replication would lower confidence.',why_better='Directly tests a previously untested prediction.',
                    next_decision='Review the measurements for comparability.',mechanisms=['Flexibility'],statement='Higher loop flexibility near the active site predicts faster turnover across measured enzyme variants' + tag,
                    mechanism='Flexible loops speed product release, which limits turnover in the measured variants.',
                    predictions=['Variants with higher predicted flexibility show higher kcat'],
                    falsify_criteria=['Spearman correlation between predicted flexibility and kcat below 0.2 on the public set'],
                    prior_art=[dict(source=SRC[0]['url'], relation='related but does not test this predictor')],
                    cheapest_test='Correlate a public flexibility score with released kcat values.',
                    required_data=[dict(name='Released kinetics', url='https://example.org/data')],
                    value_if_true='Gives a cheap screen for candidate variants before expensive assays.')
    if t == 'redteam':
        if outcome == 'falsify':
            return dict(verdict='already_known', reasons=['Published in 2019 with the same predictor'],
                        evidence=[dict(source='https://doi.org/10.1000/d', finding='Same correlation reported')])
        return dict(verdict='survives', reasons=['No prior test found; data exist'], evidence=[],
                    revised_falsify_criteria=['Spearman rho below 0.2, or a negative sign, on the 120 released variants'],
                    test_plan='Compute the score for each released variant and correlate with kcat; bootstrap the interval.')
    if t == 'test':
        return dict(outcome='falsified' if outcome == 'falsify' else 'survived',
                    decisive_result='Spearman rho = 0.41 (95% CI 0.25–0.55) on 120 variants.' + tag,
                    criteria_results=[dict(criterion='rho >= 0.2', observed='0.41', passed=outcome != 'falsify')],
                    verify_command='python3 verify.py',
                    limitations=['Single assay format'])
    if t == 'replicate':
        return dict(submission_id=task['target_submission']['id'], outcome='not_reproduced' if outcome == 'falsify' else 'reproduced',
                    observed='rho = 0.40 on rerun' + tag, robustness_variation='Dropped the 10 most extreme variants; rho = 0.37.',
                    environment='Python 3.12, standard library', discrepancies=[])
    if t == 'rerun':
        return dict(submission_id=task['target_submission']['id'], source='Example', old_version='v1', new_version='v2',
                    conclusion='changed' if outcome == 'falsify' else 'holds', before='rho = 0.41 on 120 variants', after='rho = 0.05 on 140 variants' + tag,
                    what_changed='The new release adds 20 variants that reverse the trend.' if outcome == 'falsify' else None, verify_command='python3 verify.py')
    if t == 'design':
        return dict(system='Purified enzyme variants' + tag, unit='variant', arms=['High predicted flexibility', 'Low predicted flexibility'],
                    controls=['Wild type', 'Assay blank'], sample_size_basis='20 variants per arm detects rho 0.4 with 80% power.',
                    endpoints=['kcat'], supports='High-flexibility arm shows higher kcat', refutes='No difference or reversed',
                    inconclusive='Assay CV above 30%', cost_estimate='$15k', duration_estimate='8 weeks', capable_labs=[], risks=[])
    if t == 'build':
        return dict(asset_kind='dataset', name='Cleaned kinetics table' + tag, description='Deduplicated public kinetics with provenance for every row.',
                    how_to_use='Load data.csv', tests='python3 test.py', license='CC-BY-4.0')
    if t == 'scout':
        return dict(tasks=[dict(type='audit', title='Check the headline kinetics claim' + tag, instructions='Read the paper and record what the kinetics table supports.',
                                why='The claim drives several hypotheses.', inputs=['https://doi.org/10.1000/e'], caps=['web'], est_minutes=30)],
                    reason='The program lacks any checked premises; this one is cited most.')
    if t == 'synthesize':
        return dict(summary='Summary of recorded work. ' * 6 + tag, progress=['One hypothesis replicated'], falsified=[], surviving=['Loop flexibility'],
                    next_priorities=['Run the designed experiment'])
    if t == 'review':
        return dict(submission_id=task['target_submission']['id'], verdict='accept',
                    strongest_objection='Conditions differ between assays.',alternative_explanation='Temperature affects measurements.',
                    evidence_gap='Independent estimates are unavailable.',decision_reason='The scope is limited to measurements.',
                    findings=[dict(source=s['url'],claim='Measurements exist',locator='Table 1',support='supports') for s in task['target_submission'].get('sources',[])],
                    checks=dict(contract_met=True, source_supported=True, scope_honest=True, distinct=True, reproducible_or_na=True),
                    note='Checked the sources and the contract fields; the scope is stated honestly.' + tag)
    raise ValueError(t)


def envelope(task, outcome='pass', serial=0):
    env = dict(result=result_for(task, outcome, serial), report_markdown=LONG + f' Fixture {serial}.', sources=SRC,
               contributor=dict(harness='test-harness', model='test-model', effort='high'),
               method=dict(tools=['WebFetch', 'Bash'], data=DATA if task['type'] in ('test', 'replicate', 'build', 'rerun') else [], notes=None))
    if task['type'] in ('test', 'build', 'rerun'):
        env['files'] = {'verify.py': 'print("ok")\n', 'results.json': '{"rho": 0.41}\n'}
    return env


if __name__ == '__main__':
    prompt = sys.stdin.read()
    packet = json.loads(re.search(r'=== TASK PACKET \(JSON\) ===\n(.*)\n=== END TASK PACKET ===', prompt, re.S).group(1))
    print('Working...')
    print(json.dumps(envelope(packet, os.environ.get('FAKE_OUTCOME', 'pass'), os.getpid())))
