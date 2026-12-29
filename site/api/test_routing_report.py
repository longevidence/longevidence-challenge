"""Calibration uses independent references, measured intervals and reproducible blind samples."""
import json
import sqlite3
import unittest

import accounts
import missions
import mission_events
import engine
import handoffs
import routing_schema
import routing_report as rr


class Reports(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)
        engine.migrate(self.c)
        accounts.migrate(self.c)
        missions.migrate(self.c)
        mission_events.migrate(self.c)
        handoffs.migrate(self.c)
        routing_schema.migrate(self.c)
        self.task = engine.create_task(self.c, 'audit', 'p', 'Audit title', 'Primary evidence instructions')

    def sub(self, kind='audit', model='Muse Spark', result=None, target=None):
        task = self.task
        if kind == 'review':
            task = engine.create_task(self.c, kind, 'p', 'Review title', 'Check primary evidence', target_submission=target)
        return self.c.execute('''INSERT INTO work_submissions(task_id,type,program_id,model,result_json,report_md,
            sources_json,digest,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (task, kind, 'p', model, json.dumps(result or {}), 'CANDIDATE SECRET', '[{"url":"https://evidence.test"}]',
             str(self.c.execute('SELECT count(*) FROM work_submissions').fetchone()[0]), engine.now(), engine.now())).lastrowid

    def assess(self, sid, verdict='accept', useful=True, **kw):
        return rr.assess(self.c, sid, 'independent-reader', verdict, useful, 'doi:primary', 'none', **kw)

    def test_measured_rates_aggregate_intervals_and_leave_unknowns(self):
        a, b = self.sub(), self.sub()
        self.assess(a)
        self.assess(b, useful=False)
        self.c.execute("INSERT INTO attempts(id,lease_hash,task_id,started_at,last_contact_at,model) VALUES(1,'h',?,?,?,'Muse Spark')", (self.task, engine.now(), engine.now()))
        self.c.execute('INSERT INTO routing_attempts(submission_id,attempt_id) VALUES(?,1)', (a,))
        for seconds in (900, 2700):
            self.c.execute('INSERT INTO attempt_intervals(attempt_id,started_at,ended_at,seconds) VALUES(1,?,?,?)', (engine.now(), engine.now(), seconds))
        g = rr.report(self.c)['groups'][0]
        self.assertEqual((g['submissions'], g['active_hours'], g['missing_timing']), (2, 1, 1))
        self.assertEqual(g['useful_per_measured_hour'], 1)
        self.assertEqual(g['measured_assessed'], 1)

    def test_review_false_decisions_use_blinded_references_not_operations(self):
        target = self.sub()
        a = self.sub('review', result={'verdict':'accept'}, target=target)
        b = self.sub('review', result={'verdict':'reject'}, target=target)
        self.assess(a, 'reject')
        self.assess(b, 'accept')
        g = next(g for g in rr.report(self.c)['groups'] if g['task_type']=='review')
        self.assertEqual(g['false_accepts']['numerator'], 1)
        self.assertEqual(g['false_adverse']['denominator'], 1)
        self.assertGreater(g['false_accepts']['wilson'][0], 0)
        self.assertEqual(g['unique_targets'], 1)

    def test_sampling_is_repeatable_and_reviews_hide_opinion_and_decision(self):
        target = self.sub(result={'finding':'TARGET EVIDENCE'})
        self.c.execute("UPDATE work_submissions SET report_md='Target report' WHERE id=?", (target,))
        sid = self.sub('review', result={'verdict':'reject', 'secret':'OPINION'}, target=target)
        self.assertEqual(rr.sample(self.c, seed='x'), rr.sample(self.c, seed='x'))
        item = next(x for x in rr.sample(self.c, seed='x')['random'] if x['submission_id']==sid)
        encoded = json.dumps(item)
        for secret in ('OPINION', 'CANDIDATE SECRET', 'Muse Spark', 'verdict', 'status'):
            self.assertNotIn(secret, encoded)
        self.assertIn('TARGET EVIDENCE', encoded)

    def test_first_thirty_then_ten_percent_and_disputes_are_separate(self):
        for _ in range(50):
            self.sub()
        self.c.execute("INSERT INTO work_reviews(submission_id,reviewer,kind,verdict,note,created_at) VALUES(50,'human','human','reject','dispute',?)", (engine.now(),))
        got = rr.sample(self.c, seed='fixed')
        self.assertTrue(set(range(1,31)) <= {x['submission_id'] for x in got['random']})
        self.assertEqual([x['submission_id'] for x in got['targeted']], [50])
        self.assertEqual(got, rr.sample(self.c, seed='fixed'))

    def test_grant_requires_evidence_and_revocation_is_scoped(self):
        import model_policy
        self.c.execute("INSERT INTO accounts(id,handle,created_at) VALUES(1,'reviewer',?)", (engine.now(),))
        with self.assertRaises(ValueError):
            rr.set_qualification(self.c, 1, 'Muse Spark', 'audit', 'operator', '', True)
        rr.set_qualification(self.c, 1, 'Muse Spark', 'audit', 'operator', 'Independent historical assessment doi:x', True)
        rr.set_qualification(self.c, 1, 'Muse Spark', 'test', 'operator', 'Independent assessment doi:y', True)
        rr.set_qualification(self.c, 1, 'Muse Spark', 'audit', 'operator', 'Weekly independent review', False)
        self.assertFalse(model_policy.qualified(self.c, 1, 'muse-spark', 'audit'))
        self.assertTrue(model_policy.qualified(self.c, 1, 'muse-spark', 'test'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM routing_grants').fetchone()[0], 3)

    def test_grant_rejects_unknown_account(self):
        with self.assertRaises(ValueError):
            rr.set_qualification(self.c, 999, 'Muse Spark', 'audit', 'operator', 'Independent assessment', True)

    def test_operational_assessments_are_excluded_from_reference(self):
        sid = self.sub()
        self.assess(sid, blinded=False)
        self.assertEqual(rr.report(self.c)['groups'][0]['assessed'], 0)

    def test_matched_last_thirty_review_pairs_trigger_excess_errors(self):
        for index in range(30):
            target = self.sub()
            spark = self.sub('review', result={'verdict':'reject' if index<3 else 'accept'}, target=target)
            astra = self.sub('review', model='gpt-6.3-astra', result={'verdict':'accept'}, target=target)
            self.assess(spark, sample_kind='random')
            self.assess(astra, sample_kind='random')
        report = rr.report(self.c)
        pairs = report['comparisons'][0]
        self.assertEqual(pairs['matched_pairs'], 30)
        self.assertEqual(pairs['excess_wrong_verdicts'], 3)
        self.assertTrue(report['thresholds']['three_excess_errors_in_30_matched_pairs'])

    def test_adjudication_time_counts_attempt_once_for_multiple_decisions(self):
        target = self.sub()
        sid = self.sub('review', result={'verdict':'accept'}, target=target)
        self.c.execute("INSERT INTO attempts(id,lease_hash,task_id,model,started_at,last_contact_at) VALUES(1,'h',?,'Muse Spark',?,?)", (self.task,engine.now(),engine.now()))
        self.c.execute('INSERT INTO routing_attempts VALUES(?,1)', (sid,))
        self.c.execute('INSERT INTO attempt_intervals(attempt_id,started_at,ended_at,seconds) VALUES(1,?,?,1800)', (engine.now(),engine.now()))
        for verdict in ('accept','reject'):
            resolution = self.c.execute("INSERT INTO work_reviews(submission_id,reviewer,kind,verdict,note,review_submission,created_at) VALUES(?,'a','agent',?,'',?,?)", (target,verdict,sid,engine.now())).lastrowid
            opinion = self.sub('review', result={'verdict':verdict}, target=target)
            self.c.execute('INSERT INTO review_opinions(submission_id,target_id,task_id,model,reason,created_at,resolution_id) VALUES(?,?,?,?,?,?,?)',
                           (opinion,target,self.task,'Muse Spark','pilot',engine.now(),resolution))
        r = rr.report(self.c)
        self.assertEqual(r['adjudicator_time_hours'], .5)
        self.assertEqual(len(r['end_to_end_wait_hours']), 2)

    def test_review_dispute_export_includes_candidate_as_targeted_without_opinion(self):
        target = self.sub()
        sid = self.sub('review', result={'verdict':'reject'}, target=target)
        self.c.execute("INSERT INTO work_reviews(submission_id,reviewer,kind,verdict,note,review_submission,created_at) VALUES(?,'a','agent','reject','',?,?)", (target,sid,engine.now()))
        targeted = rr.sample(self.c)['targeted']
        self.assertIn(sid, [x['submission_id'] for x in targeted])

    def test_targeted_assessments_have_separate_rates(self):
        a, b = self.sub(), self.sub()
        self.assess(a, useful=True, sample_kind='random')
        self.assess(b, useful=False, sample_kind='targeted')
        g = rr.report(self.c)['groups'][0]
        self.assertEqual(g['useful']['rate'], 1)
        self.assertEqual(g['targeted_useful']['rate'], 0)

    def test_thresholds_report_pending_without_crediting_opinions(self):
        target = self.sub()
        sid = self.sub('review', result={'verdict':'accept'}, target=target)
        self.c.execute('INSERT INTO review_opinions(submission_id,target_id,task_id,model,reason,created_at) VALUES(?,?,?,?,?,?)',
                       (sid,target,self.task,'Muse Spark','pilot',engine.ago(hours=49)))
        r = rr.report(self.c)
        self.assertTrue(r['thresholds']['oldest_over_48_hours'])
        self.assertEqual(r['advice']['unresolved_targets'], 1)
        self.assertEqual(r['accepted_science'], 0)

    def test_aggregate_report_threshold_uses_complete_pairs_only(self):
        for i in range(30):
            target = self.sub()
            for model in ('Muse Spark', 'gpt-6.3-astra'):
                verdict = 'reject' if i < 3 and model == 'Muse Spark' else 'accept'
                sid = self.sub('review', model=model, result={'verdict': verdict}, target=target)
                self.assess(sid, sample_kind='random')
            if i == 28:
                self.assertIsNone(rr.report(self.c)['thresholds']['three_excess_errors_in_30_matched_pairs'])
        summary = rr.aggregate_report(rr.report(self.c))
        self.assertTrue(summary['thresholds']['three_excess_errors_in_30_matched_pairs'])
        self.assertEqual(summary['comparisons'][0]['excess_wrong_verdicts'], 3)
        self.assertEqual(summary['spark_assessed_reviews'], 30)
        for field in ('grants', 'assessment_evidence', 'pairs', 'account_id', 'assessor'):
            self.assertNotIn('"' + field + '"', json.dumps(summary))

    def test_unavailable_is_an_escalation_not_a_false_adverse_verdict(self):
        target = self.sub()
        sid = self.sub('review', result={'evidence_status':'unavailable', 'verdict':'changes_requested'}, target=target)
        self.assess(sid, 'accept')
        review = next(g for g in rr.report(self.c)['groups'] if g['task_type']=='review')
        self.assertEqual(review['escalations'], 1)
        self.assertEqual(review['false_adverse']['denominator'], 0)
