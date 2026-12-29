"""Review authority uses real migrated service databases and transactions."""
import json
import os
from unittest.mock import patch

import engine
import fake_agent
import work_views
from test_dispatch import Base


class ReviewPolicy(Base):
    def setUp(self):
        super().setUp()
        self.mode = patch.dict(os.environ, LC_MODEL_ROUTING='pilot')
        self.mode.start()
        self.addCleanup(self.mode.stop)
        self.task('cryo', 'audit')
        got = self.claim('author', types=['audit'], model='gpt-6.3-astra')
        self.target = self.send(got, 'author', 'gpt-6.3-astra')['id']

    def send(self, got, who, model, verdict=None, unavailable=False, authenticated=True):
        with self.db() as c:
            packet = engine.packet(c, c.execute('SELECT * FROM work_tasks WHERE id=?', (got['task']['id'],)).fetchone(), '')
            payload = fake_agent.envelope(packet)
            payload.update(lease=got['token'], contributor=dict(handle=who, model=model, harness='test', effort='high'))
            if verdict:
                payload['result']['verdict'] = verdict
                payload['result']['note'] += ' ' + who
            if unavailable:
                payload['result'].update(evidence_status='unavailable', locator='Abstract unavailable')
            return engine.submit(c, payload, None, '', self.account(who) if authenticated else None)

    def grant(self, who, model='gpt-6.3-astra'):
        import model_policy
        with self.db() as c:
            c.execute('INSERT INTO routing_grants(account_id,model,target_type,granted,operator,evidence,created_at) VALUES(?,?,?,?,?,?,?)',
                      (self.account(who), model_policy.canonical_model(model), 'audit', 1, 'operator', 'Independent assessment', engine.now()))

    def test_spark_verdicts_are_advice_without_effects(self):
        for verdict in ('accept', 'reject', 'changes_requested'):
            with self.subTest(verdict=verdict):
                who = 'spark-' + verdict
                got = self.claim(who, types=['review'], model='muse-spark')
                if got is None:
                    # Outstanding work requires grants even for additional claims.
                    with self.db() as c:
                        t = c.execute('SELECT * FROM work_tasks WHERE target_submission=?', (self.target,)).fetchone()
                        token = 'ticket-' + verdict
                        c.execute('INSERT INTO leases(token_hash,task_id,handle,model,account_id,created_at,expires_at,routing_pilot) VALUES(?,?,?,?,?,?,?,1)',
                                  (engine.token_hash(token), t['id'], who, 'muse-spark', self.account(who), engine.now(), engine.later(60)))
                        got = dict(task=dict(t), token=token)
                receipt = self.send(got, who, 'muse-spark', verdict)
                self.assertEqual(receipt['review_disposition'], 'advisory')
                with self.db() as c:
                    self.assertEqual(engine.submission(c, self.target)['status'], 'unreviewed')
                    self.assertEqual(c.execute('SELECT COUNT(*) FROM work_reviews').fetchone()[0], 0)
                    t = c.execute('SELECT * FROM work_tasks WHERE target_submission=?', (self.target,)).fetchone()
                    self.assertEqual((t['status'], t['accepted']), ('open', 0))
                    self.assertIn('Advisory', work_views.submission_page(c, receipt['id'], ''))

    def test_pending_case_requires_independent_grant_and_resolves_once(self):
        spark = self.claim('spark', types=['review'], model='muse-spark')
        late = self.claim('late', types=['review'], model='unknown')
        self.send(spark, 'spark', 'muse-spark', 'accept')
        with patch.dict(os.environ, LC_MODEL_ROUTING='off'):
            self.assertIsNone(self.claim('spark', types=['review'], model='muse-spark'))
            self.assertEqual(self.send(late, 'late', 'unknown', 'reject')['review_disposition'], 'advisory')
            self.grant('judge')
            got = self.claim('judge', types=['review'], model='gpt-6.3-astra')
            self.assertIsNotNone(got)
            res = self.send(got, 'judge', 'gpt-6.3-astra', 'accept')
        self.assertEqual(res['review_disposition'], 'decisive')
        with self.db() as c:
            self.assertEqual(engine.submission(c, self.target)['status'], 'agent_accepted')
            self.assertEqual(c.execute('SELECT COUNT(*) FROM review_opinions WHERE resolution_id IS NULL').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_reviews').fetchone()[0], 1)

    def test_unavailable_and_human_reversal(self):
        got = self.claim('reader', types=['review'], model='gpt-6.3-astra')
        res = self.send(got, 'reader', 'gpt-6.3-astra', 'accept', unavailable=True)
        self.assertEqual(res['review_disposition'], 'advisory')
        with self.db() as c:
            result = json.loads(engine.submission(c, res['id'])['result_json'])
            self.assertEqual(result['verdict'], 'changes_requested')
            self.assertFalse(result['checks']['source_supported'])
            engine.human_decide(c, self.target, 'accept', 'human', 'Checked the primary evidence.')
        with self.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM review_opinions WHERE resolution_id IS NULL').fetchone()[0], 0)
            engine.human_decide(c, self.target, 'reject', 'human', 'Rechecked and found an error.')
        with self.db() as c:
            self.assertEqual(engine.submission(c, self.target)['status'], 'rejected')

    def test_resolution_closes_other_tasks_and_late_ticket_cannot_reopen(self):
        spark = self.claim('spark', types=['review'], model='muse-spark')
        late = self.claim('late', types=['review'], model='muse-spark')
        self.send(spark, 'spark', 'muse-spark', 'accept')
        self.grant('judge')
        with self.db() as c:
            another = engine.create_task(c, 'review', 'cryo', 'Independent adjudication', 'Read source', target_submission=self.target)
            c.execute("UPDATE work_tasks SET created_at=? WHERE id=?", (engine.ago(days=4), another))
        judge = self.claim('judge', types=['review'], model='gpt-6.3-astra')
        self.assertEqual(judge['task']['id'], another)
        self.send(judge, 'judge', 'gpt-6.3-astra', 'accept')
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE target_submission=? AND status='open'", (self.target,)).fetchone()[0], 0)
        with patch.dict(os.environ, LC_MODEL_ROUTING='off'):
            self.assertEqual(self.send(late, 'late', 'muse-spark', 'reject')['review_disposition'], 'already-settled')
        with self.db() as c:
            self.assertEqual(engine.submission(c, self.target)['status'], 'agent_accepted')
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_reviews').fetchone()[0], 1)

    def test_pilot_assignment_survives_rollback_and_mismatched_grant_is_advice(self):
        spark = self.claim('spark', types=['review'], model='muse-spark')
        self.grant('judge')
        judge = self.claim('judge', types=['review'], model='gpt-6.3-astra')
        with patch.dict(os.environ, LC_MODEL_ROUTING='off'):
            self.assertEqual(self.send(spark, 'spark', 'unknown', 'accept')['review_disposition'], 'advisory')
            self.assertEqual(self.send(judge, 'judge', 'gpt-6.3-astra', 'accept', authenticated=False)['review_disposition'], 'advisory')

    def test_late_access_gap_on_legacy_ticket_cannot_create_stranded_case(self):
        with patch.dict(os.environ, LC_MODEL_ROUTING='off'):
            first = self.claim('first', types=['review'], model='test-model')
            late = self.claim('late', types=['review'], model='test-model')
            self.send(first, 'first', 'test-model', 'accept')
            receipt = self.send(late, 'late', 'test-model', 'changes_requested', unavailable=True)
            self.assertEqual(receipt['review_disposition'], 'already-settled')
            with self.db() as c:
                self.assertEqual(c.execute('SELECT count(*) FROM review_opinions WHERE resolution_id IS NULL').fetchone()[0], 0)
