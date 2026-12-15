"""worker.py and mission_client.py against a real local service: release download, protocol-2 claims with hardware,
checkpoints from the agent's signal, a quota pause that hands the attempt off without releasing the ticket, and a
second account continuing from the saved checkpoint."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import server
import test_accounts

STATIC = test_accounts.HERE.parent / 'dist/challenge'
spec = importlib.util.spec_from_file_location('worker_e2e', STATIC / 'worker.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

PACKET = """
import json, os, subprocess, sys, time
sys.path.insert(0, {api!r})
import fake_agent
prompt = sys.stdin.read()
packet = json.loads(prompt.split('=== TASK PACKET (JSON) ===\\n', 1)[1].split('\\n=== END TASK PACKET ===', 1)[0])
assert 'LC_API_KEY' not in os.environ and os.environ['LC_WORKER_CHILD'] == '1'
def checkpoint():
    subprocess.run([sys.executable, os.environ['LC_QUOTA_WORKER'], '--checkpoint'], check=True, capture_output=True)
    time.sleep(1.5)
"""
FIRST = PACKET + """
os.makedirs('handoff', exist_ok=True)
open('handoff/NOTES.md', 'w').write('Done: checked the workbook units. Next: rerun the baseline.')
open('handoff/units.csv', 'w').write('compound,unit\\nDMSO,% w/v\\n')
open('handoff/.env', 'w').write('LC_API_KEY=lck_' + 'x' * 30)
checkpoint()
print('LC_CHECKPOINT')
"""
SECOND = PACKET + """
notes = open('handoff/NOTES.md').read()
assert 'checked the workbook units' in notes, notes
assert open('handoff/units.csv').read().startswith('compound,unit')
assert not os.path.exists('handoff/.env')
open('handoff/NOTES.md', 'a').write('\\nVerified: units reproduce.')
checkpoint()
print(json.dumps(fake_agent.envelope(packet, 'pass', 1)))
"""


class Continuation(test_accounts.Fixture):
    def setUp(self):
        super().setUp()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        home = Path(self.home.name)
        for change in [patch.object(worker, 'RELEASES', home / 'releases'), patch.object(worker.Supervisor, 'TICK', .2),
                       patch.object(worker, 'STOP_FILE', home / 'stop'), patch.object(worker.signal, 'signal'),
                       patch.object(worker, 'lab_status'), patch.object(worker, 'lab_event'),
                       patch.dict(os.environ, {'LONGEVIDENCE_HOME': str(home / 'state')})]:
            change.start()
            self.addCleanup(change.stop)

    def run_worker(self, key, script, work, **env):
        agent = Path(self.home.name) / f'{work}.py'
        agent.write_text(script.format(api=str(test_accounts.HERE)))
        args = ['--base', self.base, '--key', key, '--agent', json.dumps([sys.executable, str(agent)]), '--types', 'hypothesize',
                '--workdir', str(Path(self.home.name) / work), '--max-tasks', '1', '--reserve-5h', '0', '--reserve-weekly', '0',
                '--model', 'm', '--idle-wait', '1']
        out = io.StringIO()
        with patch.dict(os.environ, env), patch.object(worker, 'wait', side_effect=SystemExit('paused')), redirect_stdout(out):
            try:
                worker.main(args)
            except SystemExit as stop:
                self.assertEqual(str(stop), 'paused', out.getvalue())
        return out.getvalue()

    def test_pause_hands_off_and_another_donor_continues(self):
        key_a = self.key_from(self.github_signin())[0]
        log = self.run_worker(key_a, FIRST, 'a')
        self.assertIn('checkpoint', log)
        current = json.loads((STATIC / 'releases/current.json').read_text())
        self.assertTrue((Path(self.home.name) / 'releases' / current['version'] / 'manifest.json').is_file())
        with server.db() as c:
            attempt = c.execute('SELECT * FROM attempts ORDER BY id').fetchone()
            self.assertEqual(attempt['release_digest'], current['digest'])
            self.assertGreater(json.loads(attempt['hardware_json'])['cpu_cores'], 0)
            files = {r['path'] for r in c.execute('SELECT path FROM checkpoint_files cf JOIN checkpoints cp ON cp.id = cf.checkpoint_id '
                                                  'WHERE cp.attempt_id=?', (attempt['id'],))}
            self.assertIn('units.csv', {Path(p).name for p in files})
            self.assertNotIn('.env', {Path(p).name for p in files})
            offer = c.execute('SELECT * FROM offers WHERE task_id=?', (attempt['task_id'],)).fetchone()
            self.assertIsNotNone(offer, 'a quota pause offers the attempt for continuation')
        pending, = (Path(self.home.name) / 'a').glob('.pending-*.json')
        self.assertTrue(json.loads(pending.read_text())['lease'], 'the ticket stays with the first donor')

        self.req('/challenge/account/logout')
        key_b = self.key_from(self.github_signin('admin-code'))[0]
        log = self.run_worker(key_b, SECOND, 'b', LC_RESUME=str(offer['id']))
        self.assertIn('continuing from an earlier checkpoint', log)
        self.assertIn('submitted', log)
        with server.db() as c:
            second = c.execute('SELECT * FROM attempts WHERE account_id != ? ORDER BY id DESC', (attempt['account_id'],)).fetchone()
            self.assertEqual(second['task_id'], attempt['task_id'])
            self.assertTrue(c.execute('SELECT 1 FROM checkpoints WHERE attempt_id=?', (second['id'],)).fetchone())
