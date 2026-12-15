"""Durable research directions: migration of a populated pre-mission database, repeat startup, rollback, concurrent
writers, bad parents, cycles, missing references, revisions rebuilt from events, and work generation (reconcile)."""
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import engine
import mission_events
import missions
import server
import work_types as wt
from test_dispatch import REAL_REPLENISH, Base

STEPS = [dict(key='units', title='Reconcile units', task_type='audit', instructions='Reconcile units with the atlas.'),
         dict(key='baseline', title='Reproduce the baseline', task_type='build', instructions='Reproduce the mixture model.', depends_on=['units'],
              needs=dict(ram_gb=8), difficulty='research')]


class Migration(unittest.TestCase):
    def test_populated_pre_mission_database_migrates_and_restarts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / 'old.db')
        saved = (server.DB_PATH, server.TASKS_DIR, server.SEED_INVESTIGATIONS)
        self.addCleanup(lambda: setattr(server, 'DB_PATH', saved[0]) or setattr(server, 'TASKS_DIR', saved[1]) or setattr(server, 'SEED_INVESTIGATIONS', saved[2]))
        server.DB_PATH = path
        server.TASKS_DIR = Path(tmp.name)
        server.SEED_INVESTIGATIONS = Path(tmp.name) / 'none.json'
        with mock.patch.object(server.mission_routes, 'migrate', lambda c: None):   # the service as it was before missions
            server.init_db()
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        c.execute("INSERT OR IGNORE INTO problems(id,number,title,summary,weight,created_at) VALUES('mp-02',2,'Cryopreservation','Organ banking.',1,?)", (engine.now(),))
        q = engine.create_node(c, 'mp-02-frontier', 'question', 'Does simulation add predictive value?', 'pinned', {})
        asset = engine.create_node(c, 'mp-02-frontier', 'asset', 'Cryoprotectant atlas', 'current', {})
        t = engine.create_task(c, 'audit', 'mp-02-frontier', 'Audit the workbook', 'Audit it.', question_id=q)
        token = 'old-ticket-token'
        c.execute("INSERT INTO leases(token_hash,task_id,handle,created_at,expires_at) VALUES(?,?,?,?,'')", (engine.token_hash(token), t, 'alice', engine.now()))
        sub = c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,result_json,report_md,digest,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?)''', (t, 'audit', 'mp-02-frontier', 'alice', '{}', 'report', 'digest-1', engine.now(), engine.now())).lastrowid
        c.commit()
        cols = {r[1] for r in c.execute('PRAGMA table_info(work_tasks)')}
        self.assertNotIn('mission_id', cols)
        c.close()
        for _ in range(2):   # repeat startup is a no-op
            server.init_db()
            with server.db() as c:
                cols = {r[1] for r in c.execute('PRAGMA table_info(work_tasks)')}
                self.assertTrue({'mission_id', 'milestone_id', 'step_id', 'generation_key', 'needs_json', 'difficulty'} <= cols)
                row = c.execute('SELECT * FROM work_tasks WHERE id=?', (t,)).fetchone()
                self.assertEqual((row['title'], row['question_id'], row['needs_json'], row['difficulty'], row['mission_id']),
                                 ('Audit the workbook', q, '{}', 'research', None))
                self.assertEqual(engine.lease(c, token)['task_id'], t)
                self.assertEqual(engine.submission(c, sub)['task_id'], t)
                self.assertEqual(engine.node(c, asset)['title'], 'Cryoprotectant atlas')
                for table in ('missions', 'milestones', 'milestone_steps', 'mission_links', 'areas', 'audit_events', 'attempts', 'attempt_intervals'):
                    c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            m = missions.create_mission(c, dict(slug='cryo-sim', program_id='mp-02-frontier', title='Does simulation help?', objective='Find out.',
                                                links=[dict(target_type='question', target_id=q, relation='context'),
                                                       dict(target_type='node', target_id=asset, relation='evidence'),
                                                       dict(target_type='submission', target_id=sub, relation='ancestry'),
                                                       dict(target_type='task', target_id=t, relation='context')]), 'tester')
        server.init_db()
        with server.db() as c:
            self.assertEqual(len(missions.links(c, m['id'])), 4)
            self.assertEqual(engine.lease(c, token)['task_id'], t)


class Missions(Base):
    def create(self, slug='flagship', program='cryo', **spec):
        spec.setdefault('milestones', [dict(key='audit', title='Audit the workbook', required_evidence='A rerunnable table', steps=STEPS),
                                       dict(key='simulate', title='Simulate', depends_on=['audit'],
                                            steps=[dict(key='md', title='Run MD', task_type='build', instructions='Simulate.', needs=dict(gpu_memory_gb=24))])])
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return missions.create_mission(c, dict(slug=slug, program_id=program, title=f'Mission {slug}', objective='Find out.', **spec), 'tester')

    def tasks(self, mid):
        with self.db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM work_tasks WHERE mission_id=? ORDER BY id', (mid,))]

    def write(self, fn):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return fn(c)

    def accept(self, task_id):
        with self.db() as c:
            engine.bump_task(c, task_id)

    def test_rollback_leaves_nothing_and_rejections_are_stored(self):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            with self.assertRaises(wt.Invalid):
                missions.create_mission(c, dict(slug='broken', program_id='cryo', title='Broken one', objective='x',
                                                milestones=[dict(key='a', title='A', depends_on=['ghost'])]), 'tester')
            c.rollback()
            mission_events.reject(c, dict(op='create_mission', slug='broken'), 'Milestone a depends on unknown milestone ghost', actor='tester')
            c.commit()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM missions").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit_events WHERE type='mission.created'").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE generation_key IS NOT NULL").fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT error FROM rejected_actions').fetchone()[0], 'Milestone a depends on unknown milestone ghost')

    def test_bad_parents_cycles_and_missing_references(self):
        def bad(fn, exc=wt.Invalid):
            with self.db() as c:
                c.execute('BEGIN IMMEDIATE')
                with self.assertRaises(exc):
                    fn(c)
                c.rollback()
        self.write(lambda c: missions.create_area(c, 'enabling', 'Enabling biotechnology', 'tester'))
        self.write(lambda c: missions.create_area(c, 'cryobiology', 'Cryobiology', 'tester', parent_id='enabling'))
        bad(lambda c: missions.create_area(c, 'orphan', 'Orphan', 'tester', parent_id='nowhere'))
        bad(lambda c: missions.move_area(c, 'enabling', 'cryobiology', 'tester'))
        bad(lambda c: missions.link_area(c, 'cryobiology', 'area', 'enabling', 'tester'))
        bad(lambda c: missions.link_area(c, 'cryobiology', 'program', 'no-program', 'tester'))
        bad(lambda c: missions.create_area(c, 'enabling', 'Again', 'tester'), engine.Rejected)
        bad(lambda c: missions.create_mission(c, dict(slug='x-one', program_id='no-program', title='Nowhere', objective='x'), 'tester'))
        bad(lambda c: missions.create_mission(c, dict(slug='loop', program_id='cryo', title='Loops', objective='x',
                                                      milestones=[dict(key='a', title='A', depends_on=['b']), dict(key='b', title='B', depends_on=['a'])]), 'tester'))
        bad(lambda c: missions.create_mission(c, dict(slug='bad-step', program_id='cryo', title='Bad step', objective='x',
                                                      milestones=[dict(key='a', title='A', steps=[dict(key='s', title='S', task_type='teleport', instructions='x')])]), 'tester'))
        bad(lambda c: missions.create_mission(c, dict(slug='bad-needs', program_id='cryo', title='Bad needs', objective='x',
                                                      milestones=[dict(key='a', title='A', steps=[dict(key='s', title='S', task_type='audit', instructions='x',
                                                                                                         needs=dict(ram_gb='lots'))])]), 'tester'))
        a, b = self.create('alpha', milestones=[]), self.create('beta', 'side', milestones=[])
        self.write(lambda c: missions.add_link(c, b['id'], 'mission', a['id'], 'prerequisite', 'tester'))
        bad(lambda c: missions.add_link(c, a['id'], 'mission', b['id'], 'prerequisite', 'tester'))
        bad(lambda c: missions.add_link(c, a['id'], 'mission', a['id'], 'context', 'tester'))
        bad(lambda c: missions.add_link(c, a['id'], 'question', 99999, 'context', 'tester'))
        with self.db() as c:
            n = engine.create_node(c, 'cryo', 'asset', 'Atlas', 'current', {})
        bad(lambda c: missions.add_link(c, a['id'], 'question', n, 'context', 'tester'))
        bad(lambda c: missions.add_link(c, a['id'], 'node', n, 'sideways', 'tester'))
        bad(lambda c: missions.revise_mission(c, 'no-such', {'priority': 'P0'}, 'tester', 'x'), engine.Rejected)
        bad(lambda c: missions.revise_mission(c, a['id'], {'slug': 'renamed'}, 'tester', 'x'))
        bad(lambda c: missions.revise_mission(c, a['id'], {'target_share': 1.5}, 'tester', 'x'))
        with self.db() as c:
            self.assertEqual([x['id'] for x in missions.area_ancestors(c, 'cryobiology')], ['enabling', 'cryobiology'])
            self.assertEqual(c.execute('SELECT COUNT(*) FROM missions').fetchone()[0], 2)

    def test_revisions_rebuild_from_events(self):
        m = self.create(milestones=[])
        steps = [({'priority': 'P0', 'target_share': 0.2}, 'Make it the flagship'),
                 ({'protected': [dict(what='ITP', kind='program', id='itp', min_share=0.1)]}, 'Protect ITP'),
                 ({'brief': 'Audit first, then simulate.', 'status': 'paused'}, 'Hold for the audit')]
        for changes, reason in steps:
            self.write(lambda c: missions.revise_mission(c, m['id'], changes, 'director', reason))
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            with self.assertRaises(engine.Rejected) as e:
                missions.revise_mission(c, m['id'], {'priority': 'P2'}, 'director', 'stale', base_revision=1)
            self.assertEqual(e.exception.code, 409)
            self.assertIn('priority', e.exception.extra['diff'])
            c.rollback()
            for rev in range(1, 5):
                rebuilt, stored = missions.reconstruct(c, m['id'], rev), missions.revision_snapshot(c, m['id'], rev)
                stored.pop('milestones')
                self.assertEqual({k: rebuilt.get(k) for k in stored if k != 'rationale'}, {k: v for k, v in stored.items() if k != 'rationale'}, rev)
            self.assertEqual(missions.mission(c, m['id'])['revision'], 4)
            self.assertIn('Protect ITP', missions.mission(c, m['id'])['rationale'])

    def test_concurrent_writers(self):
        m = self.create(milestones=[])
        self.write(lambda c: missions.add_milestone(c, m['id'], dict(key='extra', title='Extra', steps=[STEPS[0]]), 'tester', log=False))
        errors, results = [], []

        def worker(i):
            try:
                with server.db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    results.append(missions.reconcile(c, m['id']))
                    try:
                        missions.create_mission(c, dict(slug='same-slug', program_id='side', title='Same slug', objective='x'), f'w{i}')
                    except engine.Rejected as e:
                        errors.append(e.code)
            except sqlite3.OperationalError as e:
                errors.append(str(e))
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(errors), [409] * 5)
        self.assertEqual(sum(len(r['generated']) for r in results), 1)
        self.assertEqual(len(self.tasks(m['id'])), 1)

    def test_reconcile_generates_once_and_follows_results(self):
        m = self.create()
        ts = self.tasks(m['id'])
        self.assertEqual([t['title'] for t in ts], ['Reconcile units'])   # baseline waits for units; simulate waits for audit
        t = ts[0]
        self.assertTrue(t['generation_key'].startswith(f'mission:{m["id"]}:milestone:'))
        self.assertIn('Evidence needed: A rerunnable table', t['instructions'])
        for _ in range(2):
            self.write(lambda c: missions.reconcile(c))
        self.write(lambda c: missions.revise_mission(c, m['id'], {'priority': 'P0'}, 'director', 'Flagship'))
        self.assertEqual(len(self.tasks(m['id'])), 1)                      # steering does not duplicate open work
        self.accept(t['id'])
        self.write(lambda c: missions.reconcile(c, m['id']))
        ts = self.tasks(m['id'])
        self.assertEqual([x['title'] for x in ts], ['Reconcile units', 'Reproduce the baseline'])
        self.assertEqual((json.loads(ts[1]['needs_json']), ts[1]['difficulty'], ts[1]['step_id'] is not None), ({'ram_gb': 8}, 'research', True))
        self.accept(ts[1]['id'])
        self.write(lambda c: missions.reconcile(c, m['id']))
        ts = self.tasks(m['id'])
        self.assertEqual(ts[-1]['type'], 'scout')                          # steps done, milestone not met: one targeted scout
        self.assertIn('A rerunnable table', ts[-1]['instructions'])
        self.write(lambda c: missions.reconcile(c, m['id']))
        self.assertEqual(len(self.tasks(m['id'])), 3)
        with self.db() as c:                                               # the scout comes back with nothing new
            c.execute("UPDATE work_tasks SET status='closed' WHERE id=?", (ts[-1]['id'],))
        self.write(lambda c: missions.reconcile(c, m['id']))
        with self.db() as c:
            mm = missions.mission(c, m['id'])
            self.assertIn('Audit the workbook', mm['next_decision'])
            rev = mm['revision']
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit_events WHERE type='decision.needed'").fetchone()[0], 1)
        for _ in range(2):
            self.write(lambda c: missions.reconcile(c))
        with self.db() as c:
            self.assertEqual(missions.mission(c, m['id'])['revision'], rev)  # no endless regeneration or re-asking
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE mission_id=? AND type='scout'", (m['id'],)).fetchone()[0], 1)
        self.write(lambda c: missions.set_milestone_status(c, m['id'], 'audit', 'done', 'director', 'The table reruns'))
        md = [x for x in self.tasks(m['id']) if x['title'] == 'Run MD'][0]
        self.assertEqual(json.loads(md['needs_json']), dict(gpu_memory_gb=24, gpu=True))
        self.write(lambda c: missions.set_milestone_status(c, m['id'], 'audit', 'open', 'director', 'Units were wrong'))
        self.assertEqual([x['status'] for x in self.tasks(m['id']) if x['id'] == md['id']], ['held'])
        self.write(lambda c: missions.set_milestone_status(c, m['id'], 'audit', 'done', 'director', 'Fixed'))
        self.assertEqual([x['status'] for x in self.tasks(m['id']) if x['id'] == md['id']], ['open'])

    def test_lineage_prerequisites_and_paused_programs(self):
        a = self.create('first', milestones=[dict(key='one', title='One', steps=[STEPS[0]])])
        b = self.create('second', 'side', milestones=[dict(key='two', title='Two', steps=[dict(STEPS[0], title='Second units')])],
                        links=[dict(target_type='mission', target_id=a['id'], relation='prerequisite')])
        self.assertEqual(self.tasks(b['id']), [])                          # waits for its prerequisite mission
        t = self.tasks(a['id'])[0]
        with self.db() as c:
            sub = c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,result_json,report_md,digest,created_at,updated_at)
                               VALUES(?,?,?,?,?,?,?,?,?)''', (t['id'], 'audit', 'cryo', 'alice', '{}', 'r', 'dg', engine.now(), engine.now())).lastrowid
            review = engine.create_task(c, 'review', 'cryo', 'Review it', 'Check it.', target_submission=sub, origin=sub)
        self.write(lambda c: missions.reconcile(c))
        self.assertIn(review, [x['id'] for x in self.tasks(a['id'])])     # reviews of mission work belong to the mission
        self.write(lambda c: missions.revise_mission(c, a['id'], {'status': 'done'}, 'director', 'Answered'))
        self.assertEqual([x['title'] for x in self.tasks(b['id'])], ['Second units'])
        with self.db() as c:
            c.execute("UPDATE programs SET status='paused' WHERE id='cryo'")
            c.commit()
            c.execute('BEGIN IMMEDIATE')
            c3 = missions.create_mission(c, dict(slug='third', program_id='cryo', title='Third one', objective='x',
                                                 milestones=[dict(key='mm', title='M', steps=[STEPS[0]])]), 'tester')
        self.assertEqual(self.tasks(c3['id']), [])
        with self.db() as c:
            REAL_REPLENISH(c)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE program_id='cryo' AND mission_id IS NULL AND type IN ('hypothesize','map','scout')").fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
