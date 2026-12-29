"""The worker clears submitted tasks when space runs low and never starts one without room."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from test_quota import worker, offline

GB = 2 ** 30


class DiskSpace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.top = self.home / 'work'
        self.rows = []
        for p in (patch.object(worker, 'CONTRIBUTIONS', self.home / 'contributions.jsonl'),
                  # Every task folder that exists takes 1 GB of a disk with 6 GB for tasks.
                  patch.object(worker, 'free_disk', lambda _: (6 - len(self.folders())) * GB)):
            p.start()
            self.addCleanup(p.stop)

    def folders(self):
        return sorted(str(p.relative_to(self.top)) for p in [*self.top.glob('T-*'), *self.top.glob('worker-*/T-*')])

    def task(self, slot, ref, outcome=None, active=False):
        root = self.top / f'worker-{slot}' if slot > 1 else self.top
        (root / ref).mkdir(parents=True, exist_ok=True)
        (root / ref / 'data').write_text('x')
        if outcome:
            self.rows.append(json.dumps({'slot': slot, 'task': ref, 'outcome': outcome}))
            (self.home / 'contributions.jsonl').write_text('\n'.join(self.rows) + '\n')
        if active:
            (root / '.pending-a.json').write_text(json.dumps({'task': {'ref': ref}}))

    def clean(self, want):
        with redirect_stdout(io.StringIO()):
            return worker.make_room(self.top, want * GB)

    def test_oldest_submitted_first_and_only_as_much_as_needed(self):
        self.task(2, 'T-000003', 'submitted')
        self.task(1, 'T-000001', 'submitted')
        self.task(1, 'T-000002', 'submitted')
        self.assertEqual(self.clean(3), 3 * GB)
        self.assertEqual(len(self.folders()), 3)
        self.assertEqual(self.clean(4), 4 * GB)
        self.assertEqual(self.folders(), ['T-000001', 'T-000002'])

    def test_unfinished_work_is_never_deleted(self):
        self.task(1, 'T-000001', 'handed_off')
        self.task(1, 'T-000002')
        self.task(1, 'T-000003', 'submitted', active=True)   # claimed again
        self.task(2, 'T-000004', 'submitted')
        self.task(2, 'T-000004', 'released')
        self.task(3, 'T-000001', 'submitted')                # same task, other slot
        self.clean(6)
        self.assertEqual(self.folders(), ['T-000001', 'T-000002', 'T-000003', 'worker-2/T-000004'])

    def test_unreadable_claim_protects_its_slot_and_odd_history_is_skipped(self):
        self.task(1, 'T-000001', 'submitted')
        self.task(2, 'T-000003', 'submitted')
        (self.top / '.pending-a.json').write_text('{')
        self.rows += ['{', '[]', json.dumps({'slot': 1, 'task': '../..', 'outcome': 'submitted'})]
        self.task(1, 'T-000002', 'submitted')
        self.clean(6)
        self.assertEqual(self.folders(), ['T-000001', 'T-000002'])
        self.assertTrue(self.home.exists())

    def test_empty_saved_claim_does_not_crash_the_worker(self):
        self.top.mkdir()
        with patch.object(worker, 'API_KEY', 'test'), patch.object(worker, 'STOP_FILE', self.home / 'stop'), \
                patch.object(worker.signal, 'signal'), offline()[0], offline()[1], offline()[2], \
                patch.object(worker, 'lab_status'), patch.object(worker, 'lab_event'), \
                patch.object(worker, 'call', return_value=(401, {'error': 'claimed'})) as call, redirect_stdout(io.StringIO()):
            args = ['--agent', json.dumps([sys.executable]), '--workdir', str(self.top), '--reserve-5h', '0', '--reserve-weekly', '0']
            name = worker.hashlib.sha256(json.dumps(['https://longevidence.org/challenge/api/work', 'test', args[1], None, [], None])
                                         .encode()).hexdigest()[:20]
            (self.top / f'.pending-{name}.json').write_text('')
            with self.assertRaises(SystemExit):
                worker.main(args)
        call.assert_called_once()
        self.assertTrue((self.top / f'.pending-{name}.unreadable').exists())

    def test_no_claim_until_there_is_room(self):
        with patch.object(worker, 'free_disk', return_value=worker.MIN_DISK - 1), patch.object(worker, 'API_KEY', 'test'), \
                patch.object(worker, 'STOP_FILE', self.home / 'stop'), patch.object(worker.signal, 'signal'), \
                offline()[0], offline()[1], offline()[2], patch.object(worker, 'lab_status'), \
                patch.object(worker, 'lab_event') as event, patch.object(worker, 'call') as call, \
                patch.object(worker, 'wait', side_effect=[False, SystemExit]), redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit):
                worker.main(['--agent', json.dumps([sys.executable]), '--workdir', str(self.top),
                             '--reserve-5h', '0', '--reserve-weekly', '0'])
        call.assert_not_called()
        event.assert_called_once()
        self.assertIn('Waiting for 2 GB', out.getvalue())


if __name__ == '__main__':
    unittest.main()
