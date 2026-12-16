"""Local quota contracts. No sign-ins, provider calls, or paid model requests."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

WORKER = Path(__file__).resolve().parents[1] / 'dist/challenge/worker.py'
spec = importlib.util.spec_from_file_location('worker', WORKER)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

RESERVES = {'5h': 20, 'weekly': 20}
CURRENT = json.loads((WORKER.parent / 'releases/current.json').read_text())
RELEASE = worker.load_release(WORKER.parent / 'releases' / CURRENT['version'], CURRENT['digest'])


def offline():
    """The worker loop against the built release, with no release fetches or mission client."""
    return [patch.object(worker, 'find_release', return_value=RELEASE), patch.object(worker, 'live_release', return_value=RELEASE),
            patch.object(worker, 'load_mission_client', return_value=None)]
NOW = 1800000000


def status(readings, reserves=RESERVES):
    with patch.object(worker, 'quota_readings', return_value=readings), patch.object(worker.time, 'time', return_value=NOW):
        return worker.quota_status('codex', None, reserves, 'paced')


class PacingTests(unittest.TestCase):
    def test_immediate_by_default_and_live_policy(self):
        with tempfile.TemporaryDirectory() as work, patch.object(worker.time, 'time', return_value=NOW), \
                patch.object(worker, 'quota_readings', return_value=[('weekly',94,NOW+600000)]):
            path = Path(work)/'settings'
            def check():
                return worker.quota_status('codex',None,{'5h':20,'weekly':50})
            self.assertTrue(check()['can_start'])
            with patch.dict(os.environ, {'LC_QUOTA_FILE':str(path)}):
                self.assertFalse(check()['can_continue'])
                path.write_text('paced 20 50\n')
                self.assertFalse(check()['can_start'])
                self.assertTrue(check()['can_continue'])
                def change(_):
                    path.write_text('immediate 20 50\n')
                with patch.object(worker.time,'sleep',side_effect=change) as sleep:
                    self.assertFalse(worker.wait(300))
                    sleep.assert_called_once_with(5)
                self.assertTrue(check()['can_start'])
                path.write_text('immediate 20 93\n')
                self.assertFalse(check()['can_continue'])
                path.write_text('immediate 20 -1\n')
                self.assertFalse(check()['can_continue'])
                path.write_text('immediate 0 0\n')
                self.assertTrue(check()['can_continue'])
                path.write_text('immediate 20 50\n')
                with patch.object(worker, 'quota_readings', return_value=[]):
                    self.assertFalse(check()['can_continue'])

    def test_accelerating_curve_counts_other_sessions(self):
        for name, duration in worker.WINDOWS.items():
            floors = [worker.window_status(name, 70, NOW + duration * fraction, 20, NOW, 'paced')['paced_floor_percent']
                      for fraction in (1, .75, .5, .25, .01)]
            self.assertEqual(floors[:4], [92, 87.5, 74, 51.5])
            self.assertAlmostEqual(floors[-1], 21.4328)
            self.assertEqual(worker.window_status(name, 70, NOW + duration / 2, 20, NOW, 'paced')['pause'], 'pacing')
            self.assertIsNone(worker.window_status(name, 70, NOW + duration / 4, 20, NOW, 'paced')['pause'])

    def test_either_window_can_pause_and_neither_spends_the_reserve(self):
        for near, other in [('weekly', '5h'), ('5h', 'weekly')]:
            readings = [(near, 50, NOW + 1), (other, 25, NOW + worker.WINDOWS[other] / 2)]
            report = status(readings)
            self.assertFalse(report['can_start'])
            self.assertTrue(report['can_continue'])
            self.assertEqual(report['windows'][other]['pause'], 'pacing')
            self.assertTrue(status([(near, 50, NOW + 1), (other, 25, NOW + 1)])['can_start'])
            for left in (0, 20, 20.5, 21):
                self.assertFalse(status([(near, left, NOW + 1), (other, 100, None)])['can_continue'])

    def test_wakes_at_pacing_boundary_or_reset(self):
        half = worker.WINDOWS['5h'] / 2
        with patch.object(worker.time, 'time', return_value=NOW):
            report = status([('5h', 74, NOW + half + 20), ('weekly', 100, None)])
            self.assertAlmostEqual(worker.quota_wait(report), 21)
            report = status([('5h', 100, None), ('weekly', 20, NOW + 30)])
            self.assertEqual(worker.quota_wait(report), 31)
            self.assertEqual(worker.quota_wait(status([])), 300)

    def test_unknown_stale_and_malformed_do_not_grant_capacity(self):
        for left, reset in [(60, None), (100, NOW), (100, NOW - 5), (90, NOW + 19000), (100, 'bad'),
                            (110, NOW + 1), (-1, NOW + 1), (float('nan'), NOW + 1), (50, float('nan'))]:
            report = status([('5h', left, reset), ('weekly', 100, None)])
            self.assertFalse(report['can_continue'])
            self.assertEqual(report['windows']['5h']['pause'], 'unavailable')
        self.assertTrue(status([('5h', 100, None), ('weekly', 100, None)])['can_start'])

    def test_zero_skips_only_that_window_and_100_blocks(self):
        readings = [('weekly', 100, NOW + 600)]
        self.assertTrue(status(readings)['can_start'])
        self.assertNotIn('5h', status(readings)['windows'])
        self.assertTrue(status(readings, {'5h': 0, 'weekly': 20})['can_start'])
        self.assertFalse(status(readings, {'5h': 0, 'weekly': 100})['can_start'])
        self.assertTrue(status([], {'5h': 0, 'weekly': 0})['can_start'])


class MissionAssignmentTests(unittest.TestCase):
    def test_ram_blocked_worker_falls_back_then_retries_mission(self):
        body = dict(choice=dict(kind='mission', id='cryo'), hardware=dict(ram_gb=7.7),
                    caps=['web', 'exec'], protocol=2, release_digest='abc')
        with patch.object(worker, 'call', side_effect=[(404, dict(no_tasks=True)), (201, dict(lease='other')),
                                                       (201, dict(lease='cryo'))]) as send:
            self.assertEqual(worker.claim_next('base', body)[1]['fallback_from'], 'cryo')
            self.assertEqual(worker.claim_next('base', body)[1]['lease'], 'cryo')
            self.assertEqual([x.args[2] for x in send.call_args_list],
                             [body, dict(body, choice=dict(kind='auto')), body])
            self.assertEqual(body['choice']['id'], 'cryo')

    def test_fallback_keeps_the_reason_in_plain_words(self):
        empty = dict(no_tasks=True, scope=dict(kind='mission', id='cryo', title='Cryoprotectant simulation'),
                     skipped={'already worked on by you': 4, 'hardware': 2})
        with patch.object(worker, 'call', side_effect=[(404, empty), (201, dict(lease='other'))]):
            reply = worker.claim_next('base', dict(choice=dict(kind='mission', id='cryo')))[1]
        self.assertEqual(reply['fallback_why']['scope']['title'], 'Cryoprotectant simulation')
        self.assertEqual(worker.skipped_line(reply['fallback_why']),
                         'It has 6 open tasks: 4 you already worked on, 2 need more hardware than this machine has.')
        self.assertEqual(worker.skipped_line({'skipped': {'hardware': 1}}),
                         'It has 1 open task: 1 needs more hardware than this machine has.')
        self.assertEqual(worker.result_line('test', dict(outcome='falsified', decisive_result='No survival gain past 80.')),
                         'falsified: No survival gain past 80.')

    def test_say_detail_reaches_the_log(self):
        with tempfile.TemporaryDirectory() as d, patch.object(worker, 'LAB_LOG', Path(d) / 'log.jsonl'):
            worker.main(['--role', 'Researcher', '--say', 'search', 'Reading the register study',
                         '--detail', 'The bypass register paper. Checking survival past 10 years. ' + 'x' * 2000])
            row = json.loads((Path(d) / 'log.jsonl').read_text())
        self.assertEqual(row['text'], 'Researcher · Reading the register study')
        self.assertEqual(len(row['detail']), 1000)

    def test_no_scope_escape_on_error_or_explicit_constraints(self):
        body = dict(choice=dict(kind='mission', id='cryo'))
        for code, request, strict in [(401, body, False), (429, body, False), (404, body, True),
                                      (404, dict(body, resume={'offer_id': 2}), False),
                                      (404, dict(choice=dict(kind='program', id='p')), False)]:
            with patch.object(worker, 'call', return_value=(code, dict(no_tasks=True))) as send:
                worker.claim_next('base', request, strict)
                send.assert_called_once()


class AdapterTests(unittest.TestCase):
    def test_codex_weekly_only_protects_weekly_and_fails_closed(self):
        weekly = dict(windowDurationMins=10080, usedPercent=90, resetsAt=NOW + 100)
        limits = dict(primary=weekly, secondary=None)
        with patch.object(worker, 'codex_limits', return_value={'rateLimits': limits}), patch.object(worker.time, 'time', return_value=NOW):
            def probe():
                return worker.quota_status('codex', 'gpt-6.3-astra', RESERVES)
            self.assertEqual(probe()['windows']['weekly']['pause'], 'reserve')
            weekly['usedPercent'] = 3
            self.assertTrue(probe()['can_start'])
            limits['secondary'] = dict(windowDurationMins=300, usedPercent=95, resetsAt=NOW + 50)
            self.assertFalse(probe()['can_continue'])
            limits['secondary'] = {}
            self.assertFalse(probe()['can_start'])
        with patch.object(worker, 'quota_readings', return_value=[('weekly', 97, NOW + 100)]):
            self.assertFalse(worker.quota_status('claude', None, RESERVES)['can_start'])

    def test_codex_model_and_effort(self):
        _, model, build = worker.PRESETS['codex']
        self.assertEqual(model, 'gpt-6.3-astra')
        self.assertIn('model_reasoning_effort=low', build(model))
        self.assertIn('model_reasoning_effort=high', build(model, 'high'))

    def test_codex_uses_durations_even_for_weekly_primary(self):
        limits = {'primary': {'windowDurationMins': 10080, 'usedPercent': 75, 'resetsAt': NOW + 70},
                  'secondary': {'windowDurationMins': 300, 'usedPercent': 15, 'resetsAt': NOW + 60}}
        with patch.object(worker, 'codex_limits', return_value={'rateLimits': limits}):
            self.assertEqual(list(worker.quota_readings('codex', None)),
                             [('weekly', 25, NOW + 70), ('5h', 85, NOW + 60)])
            limits['secondary'] = None
            self.assertEqual(list(worker.quota_readings('codex', None)), [('weekly', 25, NOW + 70)])

    def test_claude_control_protocol_and_private_fields(self):
        limits = {'five_hour': {'utilization': 5, 'resets_at': '2027-01-15T08:01:00Z'},
                  'seven_day': {'utilization': 30, 'resets_at': '2027-01-15T09:00:00+00:00'},
                  'seven_day_sonnet': {'utilization': 90, 'resets_at': '2027-01-15T09:00:00+00:00'}}
        data = {'rate_limits_available': True, 'rate_limits': limits, 'session': 'private'}
        reply = {'type': 'control_response', 'response': {'request_id': 'quota', 'response': data}}
        with patch.object(worker, 'cli_output', return_value='{}\n' + json.dumps(reply)) as cli, \
                patch.object(worker.time, 'time', return_value=NOW):
            report = worker.quota_status('claude', 'sonnet', RESERVES)
            self.assertEqual(cli.call_args.args[1]['request']['subtype'], 'get_usage')
            self.assertNotIn('private', json.dumps(report))
            self.assertEqual(report['windows']['5h']['remaining_percent'], 95)
            self.assertEqual(report['windows']['weekly']['remaining_percent'], 10)
            self.assertFalse(report['can_continue'])
            self.assertTrue(worker.quota_status('claude', 'opus', RESERVES)['can_start'])

    def test_antigravity_fractions_and_unused_buckets(self):
        def group(name, fraction):
            return {'name': name, 'buckets': [{'window': key, 'remaining_fraction': fraction,
                                                'reset_time': None if fraction == 1 else NOW + 60}
                                               for key in RESERVES]}
        data = {'groups': [group('Gemini Models', 1), group('Claude and GPT models', .17)]}
        with patch.object(worker, 'cli_output', return_value=json.dumps({'command': {'data': data}})), \
                patch.object(worker.time, 'time', return_value=NOW):
            self.assertTrue(worker.quota_status('agy', 'gemini-4-neon', RESERVES)['can_start'])
            self.assertFalse(worker.quota_status('agy', None, RESERVES)['can_continue'])
            self.assertEqual(worker.quota_status('agy', 'claude-opus', RESERVES)['windows']['5h']['remaining_percent'], 17)

    def test_opencode_go_only_for_matching_provider(self):
        meter = {'percent': 50, 'resetsAt': (NOW + 100) * 1000, 'limited': False}
        reply = {'data': {'go': {'rolling': meter, 'weekly': {**meter, 'percent': 90}}}}
        with patch.object(worker, 'cli_output', return_value=json.dumps(reply)) as cli:
            self.assertEqual(list(worker.quota_readings('opencode', 'openai/model')), [])
            cli.assert_not_called()
            self.assertEqual(list(worker.quota_readings('opencode', 'opencode-go/model')),
                             [('5h', 50, NOW + 100), ('weekly', 10, NOW + 100)])

    def test_quota_command_reads_cli_without_site_key_or_model_turn(self):
        with tempfile.TemporaryDirectory() as work:
            cli = Path(work) / 'codex'
            cli.write_text(f'''#!{sys.executable}
import json,sys,time
assert json.loads(input())['method'] == 'initialize'
print(json.dumps(dict(id=1,result={{}})), flush=True)
assert json.loads(input())['method'] == 'initialized'
assert json.loads(input())['method'] == 'account/rateLimits/read'
bucket = dict(windowDurationMins=10080, usedPercent=8, resetsAt=time.time()+180)
print(json.dumps(dict(id=2,result=dict(rateLimits=dict(primary=bucket), private="secret"))), flush=True)
''')
            cli.chmod(0o700)
            r = subprocess.run([sys.executable, str(WORKER), '--agent', 'codex', '--quota'],
                               env={'PATH': work, 'HOME': work}, text=True, capture_output=True, timeout=5, check=True)
            self.assertNotIn('secret', r.stdout)
            self.assertTrue(json.loads(r.stdout)['can_start'])

    def test_wait_holds_locally_until_a_task_can_start(self):
        paused, ok = status([('5h', 10, NOW + 200), ('weekly', 100, None)]), status([('5h', 100, None), ('weekly', 100, None)])
        out = io.StringIO()
        with patch.object(worker, 'quota_status', side_effect=[paused, paused, ok]) as check, \
                patch.object(worker, 'wait', return_value=False) as wait, redirect_stdout(out):
            worker.main(['--agent', 'codex', '--quota', '--wait'])
        self.assertEqual(check.call_count, 3)
        self.assertEqual(wait.call_count, 2)
        self.assertTrue(json.loads(out.getvalue())['can_start'])

    def test_hardware_and_quota_need_no_key_or_helper_modules(self):
        with tempfile.TemporaryDirectory() as home:
            r = subprocess.run([sys.executable, '-I', '-c', 'import runpy, sys; sys.argv = ["worker.py", "--hardware"]; '
                                f'runpy.run_path({str(WORKER)!r}, run_name="__main__"); print("mission_client" in sys.modules)'],
                               env={'PATH': '/usr/bin:/bin', 'HOME': home}, text=True, capture_output=True, timeout=10, check=True)
        hw, loaded = r.stdout.splitlines()
        hw = json.loads(hw)
        self.assertEqual(loaded, 'False')
        self.assertGreater(hw['cpu_cores'], 0)
        self.assertIn('disk_free_gb', hw)
        self.assertEqual(hw['gpus'], [])
        self.assertTrue({'os', 'arch', 'ram_gb'} <= set(hw))

    def test_probe_errors_fail_closed_without_raw_diagnostics(self):
        for exc in (FileNotFoundError(), subprocess.TimeoutExpired('secret', 1), ValueError('secret')):
            with patch.object(worker, 'codex_limits', side_effect=exc):
                report = worker.quota_status('codex', None, RESERVES)
                self.assertFalse(report['can_start'])
                self.assertNotIn('secret', json.dumps(report))


class WorkerTests(unittest.TestCase):
    def test_interrupt_running_cli_at_reserve(self):
        blocked = status([('5h', 15, NOW + 100), ('weekly', 100, None)])
        with patch.object(worker, 'POLL_SECONDS', .05), self.assertRaises(worker.QuotaPause):
            worker.run_agent([sys.executable, '-c', 'import time; time.sleep(10)'], 'task', 2, None,
                             lambda: blocked, os.environ)

    def test_long_task_can_finish_while_new_starts_are_paced(self):
        paced = status([('5h', 50, NOW + 17000), ('weekly', 100, None)])
        with patch.object(worker, 'POLL_SECONDS', .05):
            out = worker.run_agent([sys.executable, '-c', 'import time; time.sleep(.15); print(input())'],
                                   'task', 2, None, lambda: paced, os.environ)
        self.assertEqual(out, 'task\n')

    def test_cli_window_exit_and_explicit_checkpoint(self):
        for text in ('You have hit your usage limit', 'LC_CHECKPOINT', 'Rate limit exceeded'):
            with self.assertRaises(worker.QuotaPause):
                worker.run_agent([sys.executable, '-c', f'print({text!r})'], 'task', 5, None, None, os.environ)

    def test_checkpoint_survives_restart_without_new_claim(self):
        task = {'ref': 'test', 'title': 'test', 'type': 'test'}
        with tempfile.TemporaryDirectory() as work, patch.object(worker, 'STOP_FILE', Path(work) / 'stop'), \
                patch.object(worker, 'API_KEY', 'test'), patch.object(worker.signal, 'signal'), \
                offline()[0], offline()[1], offline()[2], \
                patch.object(worker, 'lab_status'), patch.object(worker, 'lab_event'), \
                patch.object(worker, 'call', side_effect=[(201, {'task': task, 'lease': 'a'}),
                             (201, {'ref': 'r', 'url': 'u'})]) as call, \
                patch.object(worker, 'wait', side_effect=SystemExit), redirect_stdout(io.StringIO()):
            cli = """
import sys
from pathlib import Path
progress = Path('PROGRESS.md')
prompt = sys.stdin.read()
if not progress.exists():
    progress.write_text('Source verified. Next step: calculate.')
    sys.exit('Usage limit reached')
assert 'This task was interrupted' in prompt
assert progress.read_text() == 'Source verified. Next step: calculate.'
print('{"result":{}}')
"""
            args = ['--agent', json.dumps([sys.executable, '-c', cli]), '--workdir', work, '--max-tasks', '1',
                    '--reserve-5h', '0', '--reserve-weekly', '0']
            with self.assertRaises(SystemExit):
                worker.main(args)
            ticket, = Path(work).glob('.pending-*.json')
            self.assertEqual(ticket.stat().st_mode & 0o777, 0o600)
            worker.main(args)
            self.assertFalse(ticket.exists())
            self.assertEqual([c.args[1] for c in call.call_args_list], ['/claim', '/submit'])

    def test_pause_before_claim_and_resume_same_ticket_on_reset(self):
        ok = [('5h', 100, None), ('weekly', 100, None)]
        paused = [('5h', 10, time.time() + 200), ('weekly', 100, None)]
        task = {'ref': 'test', 'title': 'test', 'type': 'test'}
        with tempfile.TemporaryDirectory() as work, patch.object(worker, 'STOP_FILE', Path(work) / 'stop'), \
                patch.object(worker, 'API_KEY', 'test'), patch.object(worker.signal, 'signal'), \
                offline()[0], offline()[1], offline()[2], \
                patch.object(worker, 'quota_readings', side_effect=[paused, ok, paused, ok]), \
                patch.object(worker, 'wait', return_value=False) as wait, \
                patch.object(worker, 'call', side_effect=[(201, {'task': task, 'lease': 'a'}), (201, {'ref': 'r', 'url': 'u'})]) as call, \
                patch.object(worker, 'run_agent', side_effect=['bad', '{"result":{}}']) as run, redirect_stdout(io.StringIO()):
            worker.main(['--agent', 'codex', '--workdir', work, '--max-tasks', '1',
                         '--reserve-5h', '25', '--reserve-weekly', '30'])
            self.assertEqual(wait.call_count, 2)
            self.assertEqual([c.args[1] for c in call.call_args_list], ['/claim', '/submit'])
            self.assertEqual(call.call_args.args[2]['lease'], 'a')
            self.assertIn('handoff/NOTES.md', run.call_args.args[1])
            self.assertEqual(call.call_args_list[0].args[2]['release_digest'], RELEASE['digest'])
            self.assertEqual(run.call_args_list[0].args[3], run.call_args_list[1].args[3])
            self.assertEqual(run.call_count, 2)
            env = run.call_args.args[-1]
            self.assertEqual(env['LC_RESERVE_WEEKLY'], '30')
            self.assertEqual(env['LC_QUOTA_WORKER'], str((RELEASE['dir'] / 'worker.py').resolve()))
            self.assertEqual(env['LC_WORKER_CHILD'], '1')
            self.assertNotIn('LC_API_KEY', env)
            self.assertNotIn('remaining_percent', json.dumps(call.call_args.args))


if __name__ == '__main__':
    unittest.main()
