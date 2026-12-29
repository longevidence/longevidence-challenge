"""Deterministic routing: eligibility, donor choice, hardware, protected commitments, target shares of auto-routed
agent-hours, priorities, pauses, model fit, self-evaluation, the read-only forecast and the claim and mission routes."""
import json
import os

import model_policy
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import accounts
import dispatch
import engine
import handoffs
import missions
import server

REAL_REPLENISH = engine.replenish
BIG = dict(cpu_cores=16, ram_gb=64, disk_free_gb=500, gpus=[dict(model='RTX 4090', memory_gb=24)], os='linux', arch='x86_64')
CPU = dict(cpu_cores=8, ram_gb=16, disk_free_gb=100, gpus=[], os='linux', arch='x86_64')
CAPS = ['web', 'exec']


class Base(unittest.TestCase):
    """A service database with the seeded problems closed and a small test problem, so every ranking is predictable."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = (server.DB_PATH, server.TASKS_DIR, server.SEED_INVESTIGATIONS, server.BASE)
        self.addCleanup(lambda: setattr(server, 'DB_PATH', saved[0]) or setattr(server, 'TASKS_DIR', saved[1])
                        or setattr(server, 'SEED_INVESTIGATIONS', saved[2]) or setattr(server, 'BASE', saved[3]))
        server.DB_PATH = str(Path(self.tmp.name) / 'dispatch.db')
        server.TASKS_DIR = Path(self.tmp.name)
        server.SEED_INVESTIGATIONS = Path(self.tmp.name) / 'none.json'
        server.init_db()
        patcher = mock.patch.object(engine, 'replenish', lambda c: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        dispatch._last_sweep = 0.0
        self.when = engine.ago(hours=1)
        self.accounts = {}
        with server.db() as c:
            c.execute("UPDATE problems SET status='closed'")
            c.execute("UPDATE work_tasks SET status='closed'")
            c.execute("INSERT INTO problems(id,number,title,summary,weight,created_at) VALUES('px',NULL,'Test problem','A problem for routing tests.',1,?)", (engine.now(),))
            for pid in ('cryo', 'itp', 'other', 'side'):
                c.execute('INSERT INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)', (pid, 'px', pid.upper(), f'Goal of {pid}.', engine.now()))

    def db(self):
        return server.db()

    def account(self, who):
        if who not in self.accounts:
            with self.db() as c:
                self.accounts[who] = c.execute('INSERT INTO accounts(handle,created_at) VALUES(?,?)', (who, engine.now())).lastrowid
        return self.accounts[who]

    def task(self, program, kind='audit', title=None, **cols):
        with self.db() as c:
            t = engine.create_task(c, kind, program, title or f'{kind} in {program}', 'Do the work.', est_minutes=cols.pop('est_minutes', 60),
                                   needed=cols.pop('needed', 1))
            cols.setdefault('created_at', self.when)
            if 'needs' in cols:
                cols['needs_json'] = json.dumps(cols.pop('needs'))
            sets = ', '.join(f'{k}=?' for k in cols)
            c.execute(f'UPDATE work_tasks SET {sets} WHERE id=?', list(cols.values()) + [t])
        return t

    def mission(self, slug, program, **spec):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            m = missions.create_mission(c, dict(slug=slug, program_id=program, title=f'Mission {slug}', objective=f'Objective of {slug}.', **spec), 'tester')
        return m['id']

    def claim(self, who, choice=None, hardware=BIG, model=None, protocol=2, caps=CAPS, types=None, resume=None):
        with self.db() as c:
            return dispatch.claim(c, caps, types, who, model, None, account_id=self.account(who), hardware=dispatch.clean_hardware(hardware),
                                  choice=choice, protocol=protocol, resume=resume)

    def charge(self, got, hours=1.0):
        """Record evidenced work for a claim's attempt, as heartbeats would."""
        with self.db() as c:
            a = c.execute('SELECT * FROM attempts WHERE id=?', (got['attempt_id'],)).fetchone()
            c.execute('''INSERT INTO attempt_intervals(attempt_id,account_id,task_id,mission_id,program_id,chosen,model,started_at,ended_at,seconds)
                         VALUES(?,?,?,?,?,?,?,?,?,?)''', (a['id'], a['account_id'], a['task_id'], a['mission_id'], a['program_id'], a['chosen'],
                                                         a['model'], engine.ago(hours=hours), engine.now(), hours * 3600))

    def shares(self):
        with self.db() as c:
            return dispatch.shares(c)

    def forecast(self, limit=20):
        with self.db() as c:
            return dispatch.forecast(c, limit)


class Routing(Base):
    def test_model_strength_and_fit(self):
        self.assertEqual([dispatch.model_strength(m) for m in ('claude-opus-5-5', 'anthropic/claude-haiku-4', 'gpt-5-mini', 'gpt-5.2', 'test-model', None)],
                         [1, -1, -1, 1, 0, 0])
        self.assertGreater(dispatch.fit('claude-opus-5-5', 'research'), 1)
        self.assertLess(dispatch.fit('claude-opus-5-5', 'housekeeping'), 1)
        self.assertGreater(dispatch.fit('gemini-2.5-flash', 'housekeeping'), 1)
        self.assertEqual(dispatch.fit('my-local-model', 'housekeeping'), 1.0)

    def test_policy_aliases_bands_and_fit(self):
        self.assertEqual(model_policy.canonical_model('Provider/Muse Spark'), 'muse-spark')
        self.assertEqual(model_policy.canonical_model('muse_spark'), 'muse-spark')
        self.assertFalse(model_policy.is_spark('Muse Ember'))
        self.assertEqual(model_policy.model_strength('openai/GPT-6.3-Astra'), 1)
        self.assertEqual(model_policy.model_strength('GPT-6.3-Astra-mini'), -1)
        self.assertEqual(model_policy.task_band(dict(type='review')), 'T3')
        self.assertEqual(model_policy.task_band(dict(type='review'), pending=True), 'T4')
        self.assertEqual(model_policy.task_band(dict(type='synthesize', difficulty='housekeeping')), 'T1')
        self.assertIsNone(model_policy.task_band(dict(type='future')))

    def test_pilot_spark_audit_beats_review_and_keeps_choice(self):
        audit = self.task('other', 'audit')
        review = self.task('other', 'review')
        self.task('side', 'review')
        with mock.patch.dict(os.environ, LC_MODEL_ROUTING='pilot'):
            got = self.claim('spark', model='provider/Muse Spark', choice=dict(kind='program', id='other'))
        self.assertEqual(got['task']['id'], audit)
        self.assertEqual(got['task']['band'], 'T2')
        self.assertIn('Spark T2', got['reason'])
        with self.db() as c:
            self.assertEqual(c.execute('SELECT routing_pilot FROM leases WHERE task_id=?', (audit,)).fetchone()[0], 1)
        self.assertTrue(review)

    def test_granted_astra_uses_band_prior_without_receiving_other_grants(self):
        self.task('other', 'map')
        uid = self.account('expert')
        with self.db() as c, mock.patch.dict(os.environ, LC_MODEL_ROUTING='pilot'):
            c.execute('INSERT INTO routing_grants(account_id,model,target_type,granted,operator,evidence,created_at) VALUES(?,?,?,?,?,?,?)',
                      (uid, 'gpt-6.3-astra', 'audit', 1, 'operator', 'assessment', engine.now()))
            worker = dispatch.worker(CAPS, ['map'], 'expert', account_id=uid, model='gpt-6.3-astra')
            ranked = dispatch.rank(c, dispatch.context(c), worker)
            self.assertIn('strong model T3', ranked[0]['reason'])
            self.assertFalse(model_policy.qualified(c, uid, 'gpt-6.3-astra', 'map'))

    def test_shadow_returns_original_and_compares_same_snapshot(self):
        audit = self.task('other', 'audit')
        review = self.task('other', 'review')
        with mock.patch.dict(os.environ, LC_MODEL_ROUTING='shadow'):
            got = self.claim('spark', model='muse-spark')
        self.assertEqual(got['task']['id'], review)
        self.assertEqual(got['task']['shadow']['candidate_task_id'], audit)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM leases').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT routing_pilot FROM leases').fetchone()[0], 0)

    def pending_case(self):
        task = self.task('other', 'audit')
        with self.db() as c:
            target = c.execute("INSERT INTO work_submissions(task_id,type,program_id,handle,model,result_json,report_md,digest,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (task, 'audit', 'other', 'author', 'muse-ember', '{}', 'r', 'target', 'unreviewed', engine.now(), engine.now())).lastrowid
        review = self.task('other', 'review', target_submission=target, needs=dict(ram_gb=32))
        owner = self.account('opinion')
        with self.db() as c:
            opinion = c.execute("INSERT INTO work_submissions(task_id,type,program_id,handle,model,result_json,report_md,digest,status,created_at,updated_at,account_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                (review, 'review', 'other', 'opinion', 'muse-spark', '{}', 'r', 'opinion', 'unreviewed', engine.now(), engine.now(), owner)).lastrowid
            c.execute('INSERT INTO review_opinions(submission_id,target_id,task_id,account_id,model,reason,created_at) VALUES(?,?,?,?,?,?,?)',
                      (opinion, target, review, owner, 'muse-spark', 'pilot', engine.now()))
        return target, review

    def grant(self, who, model='gpt-6.3-astra', target_type='audit', granted=1):
        account = self.account(who)
        with self.db() as c:
            c.execute('INSERT INTO routing_grants(account_id,model,target_type,granted,operator,evidence,created_at) VALUES(?,?,?,?,?,?,?)',
                      (account, model, target_type, granted, 'operator', 'independent evidence', engine.now()))
        return account

    def test_pending_eligibility_survives_rollback(self):
        target, review = self.pending_case()
        self.assertIsNone(self.claim('ordinary', model='gpt-6.3-astra', types=['review']))
        self.grant('opinion', 'muse-spark')
        self.assertIsNone(self.claim('opinion', model='muse-spark', types=['review']))
        self.grant('qualified')
        got = self.claim('qualified', model='gpt-6.3-astra', types=['review'])
        self.assertEqual(got['task']['id'], review)
        self.assertEqual(got['task']['band'], 'T4')
        self.assertTrue(target)

    def test_pending_coverage_applies_hardware_and_prior_opinion_rules(self):
        target, review = self.pending_case()
        good = self.grant('qualified')
        owner = self.grant('opinion', 'muse-spark')
        workers = [dispatch.worker(CAPS, account_id=good, handle='qualified', model='gpt-6.3-astra', hardware=dispatch.clean_hardware(BIG)),
                   dispatch.worker(CAPS, account_id=owner, handle='opinion', model='muse-spark', hardware=dispatch.clean_hardware(BIG))]
        with self.db() as c:
            report = dispatch.adjudicator_coverage(c, workers)
        self.assertEqual(report['cases'][0]['eligible_count'], 1)
        self.assertEqual(report['cases'][0]['target_id'], target)
        workers[0]['hardware'] = dispatch.clean_hardware(CPU)
        with self.db() as c:
            report = dispatch.adjudicator_coverage(c, workers)
        self.assertEqual(report['zero_coverage_by_type'], {'audit': 1})
        self.assertEqual(report['cases'][0]['task_id'], review)

    def test_shadow_coverage_forecasts_prospective_cases_and_deduplicates_workers(self):
        original = self.task('other', 'audit')
        with self.db() as c:
            target = c.execute("INSERT INTO work_submissions(task_id,type,program_id,handle,model,result_json,report_md,digest,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (original, 'audit', 'other', 'author', 'muse-ember', '{}', 'r', 'prospective', 'unreviewed', engine.now(), engine.now())).lastrowid
        review = self.task('other', 'review', target_submission=target)
        good = self.grant('qualified')
        w = dispatch.worker(CAPS, account_id=good, handle='qualified', model='gpt-6.3-astra', hardware=dispatch.clean_hardware(BIG))
        with self.db() as c, mock.patch.dict(os.environ, LC_MODEL_ROUTING='shadow'), mock.patch.object(dispatch, 'rank', wraps=dispatch.rank) as rank:
            report = dispatch.adjudicator_coverage(c, [w, w])
        self.assertEqual(rank.call_count, 1)
        self.assertEqual(report['cases'][0]['eligible_count'], 1)
        self.assertEqual(report['cases'][0]['task_id'], review)
        self.assertFalse(report['cases'][0]['pending'])
        self.assertIsNone(report['cases'][0]['oldest_opinion_at'])

    def test_hardware_matching(self):
        gpu = dict(gpu_memory_gb=24, gpu=True)
        self.assertTrue(dispatch.fits({}, None))
        self.assertFalse(dispatch.fits(gpu, None))
        self.assertFalse(dispatch.fits(gpu, dispatch.clean_hardware(CPU)))
        self.assertTrue(dispatch.fits(gpu, dispatch.clean_hardware(BIG)))
        self.assertFalse(dispatch.fits(dict(gpu='H100'), dispatch.clean_hardware(BIG)))
        self.assertFalse(dispatch.fits(dict(ram_gb=128), dispatch.clean_hardware(BIG)))
        self.assertTrue(dispatch.fits(dict(ram_gb=32, disk_gb=200), dispatch.clean_hardware(BIG)))

    def test_no_capable_workers(self):
        gpu_task = self.task('cryo', 'build', needs=dict(gpu_memory_gb=24, gpu=True))
        self.task('other', 'audit')
        self.assertIsNone(self.claim('a', choice=dict(kind='program', id='cryo'), hardware=None))
        self.assertIsNone(self.claim('b', choice=dict(kind='program', id='cryo'), hardware=CPU))
        self.assertEqual(self.claim('c', choice=dict(kind='program', id='other'), hardware=CPU)['task']['program_id'], 'other')
        old = self.claim('d', protocol=1, hardware=None)          # an old client gets only work any machine can run
        self.assertNotEqual(old['task']['id'], gpu_task)
        self.assertEqual(self.claim('e', choice=dict(kind='program', id='cryo'), hardware=BIG)['task']['id'], gpu_task)

    def test_empty_queue_and_chosen_scope_never_widens(self):
        self.assertIsNone(self.claim('a'))
        m = self.mission('empty', 'cryo')
        self.task('other', 'audit')
        self.assertIsNone(self.claim('b', choice=dict(kind='mission', id='empty')))
        with self.assertRaises(engine.Rejected) as e:
            self.claim('b', choice=dict(kind='mission', id='no-such-mission'))
        self.assertEqual(e.exception.code, 404)
        self.assertEqual(self.claim('c')['task']['program_id'], 'other')
        with self.db() as c:
            alts = dispatch.alternatives(c, dispatch.worker(CAPS, model=None, hardware=dispatch.clean_hardware(BIG), protocol=2))
        self.assertEqual(alts[0]['kind'], 'auto')
        self.assertIn(('program', 'other'), [(a['kind'], a.get('id')) for a in alts])
        f = self.forecast()
        self.assertTrue(any(u['mission_id'] == m for u in f['unmet']) or m not in f['shortfall'])

    def test_areas_choose_their_programs(self):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.create_area(c, 'enabling', 'Enabling biotechnology', 'tester')
            missions.create_area(c, 'cryobiology', 'Cryobiology', 'tester', parent_id='enabling')
            missions.link_area(c, 'cryobiology', 'program', 'cryo', 'tester')
        self.task('other', 'audit')
        t = self.task('cryo', 'audit')
        self.assertEqual(self.claim('a', choice=dict(kind='area', id='enabling'))['task']['id'], t)
        self.assertIsNone(self.claim('a', choice=dict(kind='area', id='enabling')))   # already on it; nothing else there

    def test_protected_commitment_comes_first(self):
        itp = self.task('itp', 'audit')
        cryo = self.mission('flagship', 'cryo', priority='P0', target_share=0.2,
                            protected=[dict(what='ITP', kind='program', id='itp', min_share=0.3)])
        self.task('cryo', 'audit', mission_id=cryo)
        got = self.claim('a')
        self.assertEqual(got['task']['id'], itp)
        self.assertIn('protected', got['reason'])
        self.charge(got, 1)
        got = self.claim('b')
        self.assertEqual(got['mission_id'], cryo)
        self.assertIn('shortfall', got['reason'])

    def test_donor_choice_counts_apart_from_shares(self):
        flag = self.mission('flagship', 'cryo', priority='P0', target_share=0.2)
        side = self.mission('side-quest', 'side', priority='P2')
        self.task('cryo', 'audit', mission_id=flag)
        s = self.task('side', 'audit', mission_id=side)
        got = self.claim('a', choice=dict(kind='mission', id='side-quest'))
        self.assertEqual(got['task']['id'], s)
        self.assertIn('donor chose', got['reason'])
        self.charge(got, 2)
        sh = self.shares()
        self.assertEqual((sh['total_auto'], sh['total_chosen']), (0, 2))
        self.assertEqual(sh['missions'][side]['chosen'], 2)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT chosen FROM attempts WHERE id=?', (got['attempt_id'],)).fetchone()[0], 1)
        self.assertEqual(self.claim('b')['mission_id'], flag)   # auto-routed time still goes to the flagship's shortfall

    def test_overlapping_attempts_on_one_machine_share_the_time(self):
        a, b = self.task('other', 'audit'), self.task('itp', 'audit')
        g1 = self.claim('solo')
        g2 = self.claim('solo')
        self.assertNotEqual(g1['task']['id'], g2['task']['id'])
        self.charge(g1, 1)
        self.charge(g2, 1)
        self.assertAlmostEqual(self.shares()['total_auto'], 1.0, places=3)

    def test_conflicting_allocations(self):
        a = self.mission('alpha', 'cryo', target_share=0.7)
        b = self.mission('beta', 'side', target_share=0.6)
        for _ in range(3):
            self.task('cryo', 'audit', mission_id=a)
            self.task('side', 'audit', mission_id=b)
        f = self.forecast(4)
        self.assertTrue(f['conflicts'])
        self.assertEqual([n['mission_id'] for n in f['next']], [a, b, a, b])
        got = [self.claim(f'd{i}') for i in range(4)]
        self.assertEqual([g['mission_id'] for g in got], [a, b, a, b])

    def test_pins_rank_first(self):
        with self.db() as c:
            q1 = engine.create_node(c, 'other', 'question', 'Pinned question', 'pinned', {})
            q2 = engine.create_node(c, 'other', 'question', 'Plain question', 'open', {})
        plain = self.task('other', 'audit', question_id=q2)
        pinned = self.task('other', 'audit', question_id=q1)
        self.assertEqual(self.claim('a')['task']['id'], pinned)
        self.assertEqual(self.claim('a')['task']['id'], plain)

    def test_paused_programs_and_missions_get_no_claims(self):
        m = self.mission('flagship', 'cryo', priority='P0', target_share=0.5)
        self.task('cryo', 'audit', mission_id=m)
        self.task('itp', 'audit')
        with self.db() as c:
            c.execute("UPDATE programs SET status='paused' WHERE id='itp'")
            REAL_REPLENISH(c)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE program_id='itp' AND type!='audit'").fetchone()[0], 0)
            self.assertGreater(c.execute("SELECT COUNT(*) FROM work_tasks WHERE program_id='other' AND status='open'").fetchone()[0], 0)
            c.execute("UPDATE work_tasks SET status='closed' WHERE mission_id IS NULL AND program_id!='itp'")
            c.commit()
            c.execute('BEGIN IMMEDIATE')
            missions.revise_mission(c, m, {'status': 'paused'}, 'tester', 'Hold while we check the premise')
        self.assertIsNone(self.claim('a'))
        self.assertIsNone(self.claim('a', choice=dict(kind='mission', id='flagship')))
        self.assertIsNone(self.claim('a', choice=dict(kind='program', id='itp')))
        f = self.forecast()
        self.assertEqual(f['next'], [])
        self.assertTrue(any(u['mission_id'] == m and u['reason'].startswith('paused') for u in f['unmet']))
        self.assertTrue(any('mission flagship is paused' in k for k in f['rejected']))

    def test_targets_beat_priority_until_met(self):
        p0 = self.mission('big', 'side', priority='P0')
        tgt = self.mission('small', 'cryo', priority='P2', target_share=0.25)
        for _ in range(3):
            self.task('side', 'audit', mission_id=p0)
            self.task('cryo', 'audit', mission_id=tgt)
        first = self.claim('a')
        self.assertEqual(first['mission_id'], tgt)
        self.charge(first, 1)
        nxt = self.claim('b')
        self.assertEqual(nxt['mission_id'], p0)     # above its target: back to priority order
        self.assertIn('P0', nxt['reason'])

    def test_starvation_watch_work_still_runs_when_nothing_else(self):
        w = self.mission('watching', 'side', priority='watch')
        t = self.task('side', 'audit', mission_id=w)
        self.task('other', 'audit')
        self.assertNotEqual(self.claim('a')['task']['id'], t)
        self.assertEqual(self.claim('a')['task']['id'], t)

    def test_self_evaluation_exclusions(self):
        target_task = self.task('other', 'audit')
        alice = self.account('alice')
        with self.db() as c:
            sub = c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,model,result_json,report_md,digest,status,created_at,updated_at,account_id)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''', (target_task, 'audit', 'other', 'alice', 'claude-opus-5-5', '{}', 'r', 'd1', 'unreviewed',
                                                                    engine.now(), engine.now(), alice)).lastrowid
            c.execute("UPDATE work_tasks SET status='closed' WHERE id=?", (target_task,))
        review = self.task('other', 'review', target_submission=sub)
        self.assertIsNone(self.claim('alice', model='claude-opus-5-5', types=['review']))
        self.assertEqual(self.claim('alice', model='gpt-5.2', types=['review'])['task']['id'], review)   # another model family may evaluate
        self.assertEqual(self.claim('bob', types=['review'])['task']['id'], review)

    def test_housekeeping_to_small_models_research_to_strong(self):
        house = self.task('other', 'audit', difficulty='housekeeping')
        research = self.task('other', 'audit', difficulty='research')
        self.assertEqual(self.claim('a', model='claude-opus-5-5')['task']['id'], research)
        self.assertEqual(self.claim('b', model='claude-haiku-4-5')['task']['id'], house)
        self.assertEqual(self.claim('c', model='someones-model')['task']['id'], house)   # unknown: neutral, lower id first

    def test_mission_choice_automatically_picks_up_saved_work(self):
        mission = self.mission('aging', 'itp', priority='P0')
        self.task('itp', 'audit', mission_id=mission)
        saved = self.task('itp', 'audit', mission_id=mission)
        offer = dict(id=7, task_id=saved, mission_id=mission, checkpoint_id=3)
        with mock.patch.object(handoffs, 'open_offers', return_value=[offer]), \
             mock.patch.object(handoffs, 'take_offer', return_value=dict(checkpoint_id=3)) as take:
            got = self.claim('a', choice=dict(kind='mission', id='aging'))
        self.assertEqual(got['task']['id'], saved)
        self.assertEqual(got['continuation']['checkpoint_id'], 3)
        take.assert_called_once_with(mock.ANY, 7, got['attempt_id'])

    def test_continuation_offer_is_taken_on_resume_or_when_it_ranks_best(self):
        plain = self.task('other', 'audit')
        offered = self.task('itp', 'audit')
        offer = dict(id=7, task_id=offered, checkpoint_id=3, from_attempt_id=1, mission_id=None, title='x', created_at=engine.now())
        taken = []
        with mock.patch.object(handoffs, 'open_offers', lambda c: [offer]), \
             mock.patch.object(handoffs, 'take_offer', lambda c, oid, aid: taken.append((oid, aid)) or dict(offer_id=oid, checkpoint_id=3)):
            got = self.claim('a')
            self.assertEqual(got['task']['id'], offered)
            self.assertEqual(got['continuation'], dict(offer_id=7, checkpoint_id=3))
            got = self.claim('b', resume=dict(offer_id=7))
            self.assertEqual(got['task']['id'], offered)
            with self.assertRaises(engine.Rejected):
                self.claim('b', resume=dict(offer_id=99))
            self.assertNotEqual(self.claim('old', protocol=1)['task']['id'], offered)   # old clients never get a continuation bonus
        self.assertEqual([t[0] for t in taken], [7, 7])
        with self.db() as c:
            self.assertEqual(c.execute('SELECT parent_checkpoint_id FROM attempts WHERE id=?', (got['attempt_id'],)).fetchone()[0], 3)
        self.assertTrue(plain)

    def test_forecast_is_read_only_and_matches_actual_claims(self):
        flag = self.mission('flagship', 'cryo', priority='P0', target_share=0.2, protected=[dict(what='ITP', kind='program', id='itp')])
        for i in range(3):
            self.task('cryo', 'audit', mission_id=flag, title=f'flag {i}')
            self.task('other', ['audit', 'map', 'catalogue'][i], title=f'other {i}')
        self.task('itp', 'audit', title='itp')
        self.task('side', 'audit', title='house', difficulty='housekeeping')
        c = server.db()
        before = c.total_changes
        f = dispatch.forecast(c, 8)
        self.assertEqual(c.total_changes, before)
        self.assertFalse(c.in_transaction)
        c.close()
        self.assertIn('protected', f['next'][0]['reason'])
        self.assertEqual(f['protected'][0]['what'], 'ITP')
        actual = [self.claim(f'donor{i}')['task']['id'] for i in range(8)]
        self.assertEqual([n['task_id'] for n in f['next']], actual)


class Replay(Base):
    """An equal-cost stream: the flagship targets a fifth of auto-routed agent-hours while other donors chose other missions."""

    def test_replay_targets_gpu_shortage_pause_and_reversal(self):
        flag = self.mission('cryoprotectants', 'cryo', priority='P0', target_share=0.2, milestones=[
            dict(key='audit', title='Audit the workbook', steps=[dict(key='units', title='Reconcile units', task_type='audit', instructions='Reconcile units with the atlas.')]),
            dict(key='simulate', title='Simulate the mixtures', depends_on=['audit'], steps=[
                dict(key='md', title='Run the molecular dynamics', task_type='build', instructions='Run the simulations.', needs=dict(gpu_memory_gb=24))])])
        side, other = self.mission('side-quest', 'side'), self.mission('other-quest', 'other')
        for i in range(6):
            self.task('cryo', 'audit', mission_id=flag, title=f'flag {i}')
            self.task('itp', 'audit', title=f'itp {i}', needed=None)
            self.task('side', 'audit', mission_id=side, title=f'side {i}', needed=None)
            self.task('other', 'audit', mission_id=other, title=f'other {i}', needed=None)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE mission_id=? AND generation_key IS NOT NULL", (flag,)).fetchone()[0], 1)
            c.execute("UPDATE work_tasks SET needed=NULL WHERE mission_id=?", (flag,))
        routed = []
        for i in range(40):
            got = self.claim(f'auto{i}', hardware=CPU)
            routed.append(got['mission_id'])
            self.charge(got, 1)
            if i % 2:
                chosen = self.claim(f'chooser{i}', choice=dict(kind='mission', id='side-quest' if i % 4 == 1 else 'other-quest'), hardware=CPU)
                self.assertIn(chosen['mission_id'], (side, other))
                self.charge(chosen, 1)
        sh = self.shares()
        self.assertEqual((sh['total_auto'], sh['total_chosen']), (40, 20))
        self.assertAlmostEqual(sh['missions'][flag]['actual'], 0.2, delta=0.03)
        self.assertEqual(routed.count(flag), 8)

        # GPU shortage: the flagship's remaining work needs a GPU and no machine has one
        with self.db() as c:
            c.execute("UPDATE work_tasks SET status='closed' WHERE mission_id=?", (flag,))
            c.commit()
            c.execute('BEGIN IMMEDIATE')
            missions.set_milestone_status(c, flag, 'audit', 'done', 'tester', 'Audit accepted')
            gpu_task = c.execute("SELECT id FROM work_tasks WHERE mission_id=? AND status='open'", (flag,)).fetchone()[0]
        for i in range(5):
            got = self.claim(f'cpu{i}', hardware=CPU)
            self.assertNotEqual(got['mission_id'], flag)
            self.charge(got, 1)
        f = self.forecast()
        self.assertIn(flag, f['shortfall'])
        self.assertTrue(any(u['mission_id'] == flag and 'hardware' in u['reason'] for u in f['unmet']))
        self.assertTrue(any(r['mission_id'] == flag for r in f['redistributed']))
        got = self.claim('gpu-donor', hardware=BIG)
        self.assertEqual(got['task']['id'], gpu_task)
        self.assertIn('shortfall', got['reason'])

        # Pause the flagship: no claims, even from a GPU machine or a donor who chose it
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.revise_mission(c, flag, {'status': 'paused'}, 'director', 'Check the premise first')
        self.assertNotEqual(self.claim('gpu-2', hardware=BIG)['mission_id'], flag)
        self.assertIsNone(self.claim('gpu-3', hardware=BIG, choice=dict(kind='mission', id='cryoprotectants')))
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.revise_mission(c, flag, {'status': 'active'}, 'director', 'Premise holds')

        # Reverse the prerequisite: the simulation waits again, and comes back when the audit is done again
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.set_milestone_status(c, flag, 'audit', 'open', 'director', 'Units were wrong; audit again')
            self.assertEqual(c.execute('SELECT status FROM work_tasks WHERE id=?', (gpu_task,)).fetchone()[0], 'held')
        self.assertIsNone(self.claim('gpu-4', hardware=BIG, choice=dict(kind='mission', id='cryoprotectants'), types=['build']))
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.set_milestone_status(c, flag, 'audit', 'done', 'director', 'Audit redone')
            self.assertEqual(c.execute('SELECT status FROM work_tasks WHERE id=?', (gpu_task,)).fetchone()[0], 'open')
            types = [r[0] for r in c.execute("SELECT type FROM audit_events WHERE entity_type IN ('mission','task') ORDER BY id")]
        for t in ('mission.created', 'task.generated', 'milestone.status', 'mission.steered', 'milestone.reopened', 'task.held', 'task.reopened'):
            self.assertIn(t, types)


class Routes(Base):
    def setUp(self):
        super().setUp()
        server.ratelimit.buckets = server.ratelimit.Buckets()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(lambda: (self.http.shutdown(), self.http.server_close()))
        self.keys = {}

    def key(self, who):
        if who not in self.keys:
            with self.db() as c:
                self.keys[who] = accounts.new_key(c, self.account(who))
        return self.keys[who]

    def call(self, path, data=None, who=None):
        req = urllib.request.Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                                     headers={'Content-Type': 'application/json', **({'Authorization': f'Bearer {self.key(who)}'} if who else {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_old_and_new_clients(self):
        m = self.mission('flagship', 'cryo', priority='P0', target_share=0.2, brief='Start with the workbook.', milestones=[
            dict(key='audit', title='Audit the workbook', required_evidence='A rerunnable table',
                 steps=[dict(key='units', title='Reconcile units', task_type='audit', instructions='Reconcile units with the atlas.')])])
        self.task('cryo', 'build', mission_id=m, needs=dict(gpu_memory_gb=24))
        code, old = self.call('/challenge/api/work/claim', dict(caps=CAPS, model='m'), 'old')
        self.assertEqual(code, 201, old)
        self.assertEqual(set(old), {'lease', 'note', 'release', 'task'})
        self.assertNotIn('mission', old['task'])
        code, new = self.call('/challenge/api/work/claim', dict(caps=CAPS, model='claude-opus-5-5', protocol=2, hardware=BIG), 'new')
        self.assertEqual(code, 201, new)
        self.assertEqual(new['protocol'], 2)
        self.assertEqual(new['task']['mission']['slug'], 'flagship')
        self.assertEqual(new['task']['mission']['brief'], 'Start with the workbook.')
        self.assertIn('decisions', new['task']['mission'])
        self.assertIn('attempt_id', new['attempt'])
        self.assertIn('release_info', new)
        self.assertIsNone(new['task']['continuation'])
        self.assertEqual(new['task']['needs'], dict(gpu_memory_gb=24))
        code, again = self.call('/challenge/api/work/claim', dict(caps=CAPS, types=['audit'], model='claude-opus-5-5', protocol=2, hardware=BIG), 'new2')
        self.assertEqual(code, 201)
        self.assertEqual(again['task']['milestone']['key'], 'audit')
        self.assertEqual(again['task']['milestone']['required_evidence'], 'A rerunnable table')
        self.assertEqual(again['task']['step']['key'], 'units')

    def test_chosen_scope_404_lists_alternatives(self):
        self.mission('empty', 'cryo')
        self.task('other', 'audit')
        code, res = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, choice=dict(kind='mission', id='empty')), 'a')
        self.assertEqual(code, 404)
        self.assertTrue(res['no_tasks'])
        self.assertEqual(res['alternatives'][0]['kind'], 'auto')
        code, res = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, choice=dict(kind='mission', id='nope')), 'a')
        self.assertEqual(code, 404)
        code, res = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, choice=dict(kind='planet', id='x')), 'a')
        self.assertEqual(code, 400)

    def test_chosen_scope_404_explains_skips(self):
        m = self.mission('cryo-sim', 'cryo')
        self.task('cryo', 'build', mission_id=m, needs=dict(gpu_memory_gb=80))
        self.task('cryo', 'audit', mission_id=m)
        self.task('other', 'audit')
        code, first = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, types=['audit'], hardware=BIG,
                                                                  choice=dict(kind='mission', id='cryo-sim')), 'a')
        self.assertEqual(code, 201, first)
        code, res = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, hardware=BIG,
                                                                choice=dict(kind='mission', id='cryo-sim')), 'a')
        self.assertEqual(code, 404, res)
        self.assertEqual(res['scope']['title'], 'Mission cryo-sim')
        self.assertEqual(res['skipped'], {'already worked on by you': 1, 'hardware': 1})

    def test_claim_explains_routing(self):
        m = self.mission('flagship', 'cryo', priority='P0', target_share=0.2)
        self.task('cryo', 'audit', mission_id=m)
        code, res = self.call('/challenge/api/work/claim', dict(caps=CAPS, protocol=2, hardware=BIG), 'a')
        self.assertEqual(code, 201, res)
        self.assertIn('donated agent time against a 20% target', res['task']['routing']['explanation'])
        self.assertEqual(dispatch.explain('donor chose mission x, score 1.00'), 'It is the best open task in the mission you chose.')

    def test_mission_choices(self):
        m = self.mission('flagship', 'cryo', priority='P0')
        self.task('cryo', 'build', mission_id=m, needs=dict(gpu_memory_gb=24))
        p = self.mission('paused-one', 'side', status='paused', next_decision='Is the assay valid?')
        self.task('side', 'audit', mission_id=p)
        self.mission('empty', 'other', next_decision='Pick the next dataset')
        code, res = self.call('/challenge/api/work/missions?caps=web,exec&model=claude-opus-5-5')
        self.assertEqual(code, 200)
        ch = res['choices']
        self.assertEqual(ch[0], dict(kind='auto', label='Follow Longevidence priorities', compatible=False))
        by = {c['slug']: c for c in ch[1:]}
        self.assertFalse(by['flagship']['compatible'])
        self.assertTrue(any('GPU' in i or 'gpu' in i for i in by['flagship']['impediments']), by['flagship'])
        self.assertEqual(by['flagship']['needs']['hardware'], dict(gpu_memory_gb=24))
        self.assertIn('Paused: Is the assay valid?', by['paused-one']['impediments'])
        self.assertIn('Pick the next dataset', ' '.join(by['empty']['impediments']))
        code, res = self.call('/challenge/api/work/missions?caps=web,exec&hardware=' + urllib.request.quote(json.dumps(BIG)))
        by = {c.get('slug'): c for c in res['choices']}
        self.assertTrue(by['flagship']['compatible'])
        self.assertTrue(by[None]['compatible'])


if __name__ == '__main__':
    unittest.main()
