"""Worker switches and the contributions history shared by the workers and Longevidence Lab."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from test_team import sandbox, worker


class Child:
    def __init__(self, slot):
        self.slot, self.code, self.stopped = slot, None, False

    def poll(self):
        return self.code

    def terminate(self):
        self.stopped = True
        self.code = 130 if self.code is None else self.code

    def wait(self):
        return self.code


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.policy = Path(self.dir.name) / 'settings'
        self.policy.write_text('immediate 20 20\n')
        self.env = patch.dict(os.environ, LC_QUOTA_FILE=str(self.policy))
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def test_plan_defaults_to_launch_count(self):
        self.assertEqual(worker.slot_plan('codex', 2), [True, True])
        (self.policy.parent / 'workers.json').write_text('{"codex": [true, false, true]}')
        self.assertEqual(worker.slot_plan('codex', 1), [True, False, True])
        self.assertEqual(worker.slot_plan('claude', 1), [True])
        (self.policy.parent / 'workers.json').write_text('{"codex": [1, 0]}')
        self.assertEqual(worker.slot_plan('codex', 1), [True])

    def test_pool_starts_and_stops_slots_without_failing(self):
        plans = [[True], [True, True], [True, False], [True, False], [True, True]]
        children = []

        def launch(args, env):
            child = Child(int(env['LC_WORKER_SLOT']))
            children.append(child)
            return child

        def plan(*_):
            return plans[min(ticks[0], len(plans) - 1)]

        ticks = [0]

        def sleep(_):
            ticks[0] += 1
            if ticks[0] == 6:
                for child in children:
                    if child.code is None:
                        child.code = 0
                stop.touch()

        stop = Path(self.dir.name) / 'stop'
        with patch.object(worker, 'slot_plan', side_effect=plan), patch.object(worker, 'STOP_FILE', stop), \
                patch.object(worker.subprocess, 'Popen', side_effect=launch), patch.object(worker.time, 'sleep', side_effect=sleep), \
                patch.object(worker.signal, 'signal'):
            worker.run_pool(1, ['--agent', 'codex'], 'codex', poll=0)
        self.assertEqual([c.slot for c in children], [1, 2, 2])
        self.assertTrue(children[1].stopped)
        self.assertFalse(children[0].stopped)

    def test_crash_still_fails_the_pool(self):
        child = Child(1)
        child.code = 3
        with patch.object(worker.subprocess, 'Popen', return_value=child), patch.object(worker.time, 'sleep'), \
                patch.object(worker.signal, 'signal'), self.assertRaises(SystemExit) as stop:
            worker.run_pool(1, [], 'codex', poll=0)
        self.assertEqual(stop.exception.code, 3)


class Handler(sandbox.QuotaControls, BaseHTTPRequestHandler):
    def do_GET(self):
        return {'/workers': self.workers, '/contributions': self.contributions}[self.path]()

    def log_message(self, *args):
        pass


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.rooms = root / 'rooms'
        (self.rooms / 'codex/.longevidence').mkdir(parents=True)
        (root / 'quota').mkdir()
        (root / 'quota/settings').write_text('immediate 20 20\n')
        self.env = patch.dict(os.environ, LC_QUOTA_FILE=str(root / 'quota/settings'), LC_WORKERS='1')
        self.env.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.feed = sandbox.Feed(self.rooms)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.env.stop()
        self.dir.cleanup()

    def call(self, path, body=None, host=None, origin=True):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        host = host or f'127.0.0.1:{self.port}'
        headers = {'Host': host}
        if body is not None:
            headers.update({'Content-Type': 'application/json', 'X-Lab-Settings': '1'})
            if origin:
                headers['Origin'] = 'http://' + host
        conn.request('POST' if body is not None else 'GET', path, json.dumps(body) if body is not None else None, headers)
        reply = conn.getresponse()
        data = reply.read()
        conn.close()
        return reply.status, json.loads(data) if reply.status == 200 else None

    def test_switch_slots(self):
        status, data = self.call('/workers')
        self.assertEqual(status, 200)
        self.assertEqual([c['id'] for c in data['clis']], ['codex'])
        self.assertEqual([s['on'] for s in data['clis'][0]['slots']], [True])
        self.assertIn('claude', [c['id'] for c in data['available']])
        status, data = self.call('/workers', dict(cli='codex', slots=[True, False, True], revision=data['revision']))
        self.assertEqual(status, 200)
        slots = data['clis'][0]['slots']
        self.assertEqual([(s['slot'], s['on'], s['phase']) for s in slots], [(1, True, 'starting'), (2, False, 'stopped'), (3, True, 'starting')])
        # Workers read the same file.
        self.assertEqual(worker.slot_plan('codex', 1), [True, False, True])
        self.assertEqual(sandbox.slot_count('codex'), 3)
        self.assertEqual(self.call('/workers', dict(cli='codex', slots=[True], revision='0' * 64))[0], 409)
        self.assertEqual(self.call('/workers', dict(cli='claude', slots=[True], revision=data['revision']))[0], 400)
        self.assertEqual(self.call('/workers', dict(cli='codex', slots=[True], revision=data['revision']), origin=False)[0], 403)
        self.assertEqual(self.call('/workers', host='evil.example')[0], 403)

    def test_contributions_join_history_and_usage(self):
        lab = self.rooms / 'codex/.longevidence'
        now = time.time()
        with patch.object(worker, 'CONTRIBUTIONS', lab / 'contributions.jsonl'), patch.object(worker, 'SLOT', 1):
            task = dict(ref='T-000007', type='hypothesize', title='Does taurine slow aging in mice?',
                        mission=dict(id=4, title='Taurine replication'))
            worker.record_contribution(task, now - 600, 'submitted', dict(url='https://longevidence.org/science/W-000042'))
            worker.record_contribution(dict(task, ref='T-000008'), now - 300, 'handed_off')
        runs = [dict(task='T-000007', title='Does taurine slow aging in mice?', start=now - 590, parent=now - 590, assistant=0, end=now - 20, tokens=900),
                dict(task='T-000007', title='', start=now - 500, parent=now - 590, assistant=1, end=now - 100, tokens=100),
                dict(task='T-000003', title='Older task', start=now - 9000, parent=now - 9000, assistant=0, end=now - 8000, tokens=50)]
        (lab / 'pocket-lab.usage').write_text(json.dumps(dict(latest=dict(at=now, windows={}), runs=runs)))
        status, data = self.call('/contributions')
        self.assertEqual(status, 200)
        self.assertEqual(data['totals']['sessions'], 3)
        self.assertEqual(data['totals']['submitted'], 1)
        self.assertEqual(data['totals']['handed_off'], 1)
        self.assertEqual(data['totals']['tokens'], 1050)
        sessions = data['clis'][0]['workers'][0]['sessions']
        self.assertEqual([s['task'] for s in sessions], ['T-000008', 'T-000007', 'T-000003'])
        self.assertEqual(sessions[1]['result'], 'W-000042')
        self.assertEqual(sessions[1]['tokens'], 1000)
        self.assertEqual(sessions[1]['agents'], 2)
        self.assertEqual(sessions[1]['mission_title'], 'Taurine replication')
        self.assertIsNone(sessions[2]['outcome'])


if __name__ == '__main__':
    unittest.main()
