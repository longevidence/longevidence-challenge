import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from test_quota import worker, WORKER
import test_handoffs
import test_dispatch
import handoffs
import missions
import server
import dispatch

spec = importlib.util.spec_from_file_location('sandbox', WORKER.parent / 'lab/sandbox.py')
sandbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sandbox)


class Memory(unittest.TestCase):
    def test_share_and_rotate(self):
        fixture = test_handoffs.Handoffs()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with server.db() as c:
            m = missions.create_mission(c, dict(slug='memory-test', program_id=fixture.task['program_id'],
                        title='Memory test', objective='Check data provenance'), 'test')
            c.execute('UPDATE work_tasks SET mission_id=? WHERE id=?', (m['id'], fixture.task['id']))
        token, aid = fixture.ticket('alice', mission_revision=1)
        token2, aid2 = fixture.ticket('bob', mission_revision=1)
        client = fixture.client('alice')
        other = fixture.client('bob')
        self.assertTrue(client.heartbeat(token,aid)['science']['coordinator'])
        record = dict(version=1, share=True, revision=1, attempt=aid, decision='hold', evidence='source #4',
                      uncertainty='wide interval', objection='different cohorts', next_test='audit', next_task=fixture.task['id'])
        d = fixture.workdir('alice', {'MISSION.json':json.dumps(record), 'NOTES.md':'unshared notes'})
        client.checkpoint(token, aid, d, mission_revision=1)
        board = other.heartbeat(token2,aid2)['science']
        self.assertFalse(board['coordinator'])
        self.assertEqual(board['provisional'][0]['decision'], 'hold')
        self.assertNotIn('unshared notes', json.dumps(board))
        with server.db() as c:
            self.assertEqual(dispatch.context(c)['suggestions'][m['id']],fixture.task['id'])
            c.execute("UPDATE attempts SET state='stalled' WHERE id=?", (aid,))
        self.assertTrue(other.heartbeat(token2,aid2)['science']['coordinator'])
        with server.db() as c:
            missions.revise_mission(c, m['id'], {'objective':'new goal'}, 'tester', 'updated', run_reconcile=False)
            self.assertNotIn(m['id'], dispatch.context(c)['suggestions'])
        self.assertTrue(other.heartbeat(token2,aid2)['science']['provisional'][0]['stale'])


class Routing(test_dispatch.Base):
    def test_prefers_distinct_work_and_keeps_fallback(self):
        mid = self.mission('team', 'cryo')
        ids = {self.task('cryo', mission_id=mid) for _ in range(2)}
        got = [self.claim(who)['task']['id'] for who in ('one','two','three')]
        self.assertEqual(set(got[:2]),ids)
        self.assertIn(got[2],ids)


class Local(unittest.TestCase):
    def test_run(self):
        with tempfile.TemporaryDirectory() as d, patch.object(worker,'free_memory',return_value=8*2**30), \
             patch.object(worker,'LAB_STATUS',Path(d)/'status'), patch.object(worker,'LAB_LOG',Path(d)/'events'):
            env = dict(os.environ, LC_AGENT='codex', LC_TASK_DIR=d)
            fake = [sys.executable,'-c','import os; assert "LC_TEAM_SOCKET" not in os.environ; print(input())']
            for allowed in (False, True):
                with worker.Team(fake,env,lambda:dict(can_start=allowed)) as director:
                    out = subprocess.check_output([sys.executable,str(WORKER),'--specialist','Assistant','Check input'],env=director,text=True)
                    self.assertIn('Your role is Assistant' if allowed else 'Continue solo',out)
            self.assertEqual(len(list(Path(d).rglob('report.txt'))),1)
            self.assertFalse(worker.LAB_TEAM.get('members'))

    def test_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'handoff'
            root.mkdir()
            path = root/'MEMORY.json'
            path.write_text('broken')
            self.assertIn('memory_warning', worker.restore_memory(d,{}))
            path.write_text(json.dumps(dict(version=1, revision=3, inputs=[
                dict(path='file',sha256=worker.sha256(b'input')),dict(path='../secret')])))
            (root/'file').write_bytes(b'input')
            task = dict(mission=dict(revision=4))
            loaded = worker.restore_memory(d,task)
            self.assertTrue(loaded['memory_stale'])
            self.assertEqual(loaded['input_checks'], {'file':'match','../secret':'unverified'})
            (root/'file').write_bytes(b'changed')
            self.assertEqual(worker.restore_memory(d,task)['input_checks']['file'],'mismatch')

    def test_feed(self):
        with tempfile.TemporaryDirectory() as d:
            for i, provider in enumerate(('codex','claude')):
                root = Path(d)/provider/'.longevidence'
                root.mkdir(parents=True)
                info = dict(phase='running',mission=1, title='Evidence', task='T-1',attempt=i,
                            members={'a'*12:'Analyst' if i == 0 else 'Assistant'}, heartbeat=datetime.now(timezone.utc).isoformat())
                status = root/'pocket-lab-status.json'
                status.write_text(json.dumps(info))
            feed = sandbox.Feed(Path(d))
            result = json.loads(feed.read(None)[1])
            self.assertEqual(result['sandbox'],[['mission-1','Evidence']])
            self.assertEqual([x['name'] for x in result['rooms']['mission-1']['roster']],
                             ['Researcher 1','Assistant 1','Researcher 2','Assistant 2'])
            for _ in range(10):
                feed.next_read = 0
                self.assertEqual(json.loads(feed.read(None)[1]), result)
            status.write_text(json.dumps(dict(info,heartbeat='2020-01-01T00:00:00+00:00')))
            feed.next_read = 0
            remaining = json.loads(feed.read(None)[1])['rooms']['mission-1']['roster']
            self.assertEqual([x['name'] for x in remaining], ['Researcher','Assistant 1'])

    def test_replay_preserves_the_team_and_return_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'.longevidence'
            root.mkdir()
            rows = [('goal','Question'),('think','Analyst started a separate check.'),
                    ('think','Researcher started a separate check.'),('test','Rechecking inputs'),
                    ('write','Researcher returned a report for the Director to check.'),
                    ('test','Rerun'),('write','Analyst returned a report for the Director to check.'),
                    ('finding','The Analyst checked the figures.'),('done','Submitted W-000125.')]
            (root/'pocket-lab.jsonl').write_text('\n'.join(json.dumps(dict(action=a,text=t)) for a,t in rows))
            log = [json.loads(line) for line in sandbox.room(Path(d))['log'].splitlines()]
            self.assertEqual([e['team'] for e in log], [[],[1],[1,2],[1,2],[1,2],[1],[1],[],[1,2]])
            self.assertEqual([e['assistant'] for e in log if 'assistant' in e], [1,2,2,1])

    def test_same_role_ids_stop_and_fast_turnover(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(worker.LAB_TEAM, dict(task='T-1', mission=7, title='Review')):
            root = Path(d)/'.longevidence'
            with patch.object(worker,'LAB_LOG',root/'pocket-lab.jsonl'):
                worker.lab_event('goal','First task')
                for helper in 'abc':
                    worker.lab_event('think','Started',helper=helper*12,transition='start')
                worker.lab_event('write','Second returned',helper='b'*12,transition='report')
                worker.lab_event('think','Interrupted',helper='c'*12,transition='stop')
                worker.lab_event('write','First returned',helper='a'*12,transition='report')
                worker.lab_event('done','Submitted')
                worker.lab_event('goal','Next task')
                current = sandbox.room(Path(d))
                self.assertEqual(current['task'],'T-1')
                log = [json.loads(line) for line in current['log'].splitlines()]
                self.assertEqual(log[4]['assistant'],2)
                self.assertEqual(log[5]['team'],[1,3])
                self.assertEqual(log[-1]['team'],[1,2])
                os.utime(root/'pocket-lab.submitted',(1,1))
                self.assertEqual(json.loads(sandbox.room(Path(d))['log'])['text'],'Next task')

    def test_role_compatibility(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'.longevidence'
            root.mkdir()
            rows = [dict(role='Director',text='Director · Checking the Director field.'),
                    dict(role='Researcher 1',text='Researcher 1 · Checking sources.'),
                    dict(text='Reviewer returned a report for the Director to check.'),
                    dict(roles_version=2,role='Researcher',text='Researcher · Reading.')]
            (root/'pocket-lab.jsonl').write_text('\n'.join(json.dumps(dict(r,action='think')) for r in rows))
            log = sandbox.room(Path(d))['log'].splitlines()
            self.assertEqual([json.loads(line)['text'] for line in log],
                ['Researcher · Checking the Director field.', 'Assistant · Checking sources.',
                 'Assistant returned a report for the Researcher to check.', 'Researcher · Reading.'])
