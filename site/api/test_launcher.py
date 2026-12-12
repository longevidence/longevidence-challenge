"""Launcher selection and CLI adapter contracts; no provider calls."""
import importlib.util
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import unittest

STATIC = Path(__file__).resolve().parents[1] / 'dist/challenge'


# Exercise the real Docker launch arguments without contacting Docker or a provider.
STUBS = r"""
get_key() { KEY=test; }
find_docker() { DOCKER=fake_docker; }
build_image() { :; }
sign_in() { :; }
signed_in() { return 0; }
follow_logs() { :; }
caps() { echo web; }
fake_docker() {
  if [ "$1" = run ]; then
    case " $* " in *" -e LC_RESERVE_5H -e LC_RESERVE_WEEKLY "*) ;; *) exit 2 ;; esac
    printf "RUN:%s %s %s\n" "$LC_AGENT" "$LC_RESERVE_5H" "$LC_RESERVE_WEEKLY" >&2
  fi
}
main "$@"
"""


class LauncherTests(unittest.TestCase):
    def test_terminal_checklist_selects_multiple_clis(self):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            script = Path(work) / 'go'
            script.write_text(source + STUBS)
            pid, master = pty.fork()
            if pid == 0:
                os.environ.clear()
                os.environ.update(HOME=work, PATH='/usr/bin:/bin')
                os.execvp('sh', ['sh', str(script)])
            output = b''
            try:
                while b'Enter' not in output:
                    self.assertTrue(select.select([master], [], [], 5)[0], output)
                    chunk = os.read(master, 8192)
                    self.assertTrue(chunk, output)
                    output += chunk
                os.write(master, b'123\n')
                for prompt, answer in [(b'Five-hour reserve', b'35\n'), (b'Weekly reserve', b'\n')]:
                    while prompt not in output:
                        self.assertTrue(select.select([master], [], [], 5)[0], output)
                        chunk = os.read(master, 8192)
                        self.assertTrue(chunk, output)
                        output += chunk
                    os.write(master, answer)
                while select.select([master], [], [], 5)[0]:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 0, output)
                for cli in ['codex', 'agy', 'opencode']:
                    self.assertIn(('RUN:' + cli + ' 35 20').encode(), output)
                self.assertNotIn(b'RUN:claude', output)
                self.assertIn(b'[x]', output)
            finally:
                os.close(master)

    def launch(self, args, **env):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            return subprocess.run(['sh', '-s', '--', *args], input=source + STUBS, text=True,
                                  cwd=work, capture_output=True, env={'HOME': work, 'PATH': '/usr/bin:/bin', **env})

    def test_reserve_flags_override_environment(self):
        result = self.launch(['--agents', 'codex,agy', '--reserve-5h', '0'],
                             LC_RESERVE_5H='80', LC_RESERVE_WEEKLY='100')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('RUN:codex 0 100', result.stderr)
        self.assertIn('RUN:agy 0 100', result.stderr)

    def test_invalid_reserve_stops_before_launch(self):
        for value in ('101', '-1', 'NaN', '10.5', ''):
            result = self.launch(['--agents', 'claude', '--reserve-weekly', value])
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('RUN:', result.stderr)

    def test_runs_every_selected_cli_once(self):
        result = self.launch(['--agents', 'codex,agy,opencode,codex'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual([line for line in result.stderr.splitlines() if line.startswith('RUN:')],
                              ['RUN:codex 20 20', 'RUN:agy 20 20', 'RUN:opencode 20 20'])

    def test_single_agent_stays_supported(self):
        result = self.launch(['--agent', 'claude'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('RUN:claude 20 20', result.stderr)

    def test_rejects_unknown_selection_before_launching(self):
        result = self.launch(['--agents', 'codex,unknown'])
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('RUN:', result.stderr)

    def test_missing_selection_value_has_useful_error(self):
        result = self.launch(['--agents'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('requires', result.stderr)

    def test_opencode_uses_noninteractive_run_with_prompt_and_optional_model(self):
        spec = importlib.util.spec_from_file_location('worker', STATIC / 'worker.py')
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        name, _, build = worker.PRESETS['opencode']
        self.assertEqual(name, 'OpenCode')
        command = build(None)
        self.assertEqual(command[:2], ['opencode', 'run'])
        self.assertIn('{prompt}', command)
        self.assertIn('--auto', command)
        self.assertNotIn('--model', command)
        self.assertEqual(build('provider/model')[-2:], ['--model', 'provider/model'])


if __name__ == '__main__':
    unittest.main()
