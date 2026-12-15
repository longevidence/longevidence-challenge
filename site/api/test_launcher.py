"""Launcher selection and CLI adapter contracts; no provider calls."""
import importlib.util
import json
import os
import sys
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
docker() { [ "$1" = buildx ]; }
find_docker() { DOCKER=fake_docker; }
build_image() { :; }
sign_in() { :; }
signed_in() { return 0; }
start_lab() { :; }  # The viewer runs separately and has no worker quota flags.
follow_logs() { :; }
caps() { echo web; }
fetch_missions() { [ -z "${MENU:-}" ] || printf '%b' "$MENU"; }
fake_docker() {
  if [ "$1" = run ]; then
    case " $* " in *" -e LC_RESERVE_5H -e LC_RESERVE_WEEKLY "*) ;; *) exit 2 ;; esac
    case " $* " in *" -e LC_WORKERS "*) ;; *) exit 3 ;; esac
    printf "COUNT:%s\n" "$LC_WORKERS" >&2
    printf "RUN:%s %s %s\n" "$LC_AGENT" "$LC_RESERVE_5H" "$LC_RESERVE_WEEKLY" >&2
    case " $* " in *" -e LC_CHOICE -e LC_RESUME -e LC_HARDWARE "*) printf "CHOICE:%s %s %s\n" "$LC_CHOICE" "$LC_RESUME" "$LC_HARDWARE" >&2 ;; esac
  fi
}
main "$@"
"""


class MacSetupTests(unittest.TestCase):
    def setup_mac(self, answer='y', **env):
        # Keep stdin as the launcher pipe. Simulate a separate terminal and host commands.
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        source = source.replace('</dev/tty', '<"$HOME/answer"')
        stubs = r"""
uname() { echo Darwin; }
mac_paths() { :; }
have() { [ -f "$HOME/$1" ]; }
open() { [ "$2" = "$APP" ] || return 1; echo "open $2"; touch docker starting; }
sleep() { [ -f starting ] && touch ready; }
docker() {
  case "$1" in
    context) echo "$CONTEXT" ;;
    info) [ -f ready ] ;;
    buildx) [ -f plugin ] || [ -f ready ] || [ -L "$HOME/.docker/cli-plugins/docker-buildx" ] ;;
  esac
}
curl() { echo 'echo install-homebrew; touch "$HOME/brew"'; }
brew() {
  [ -f brew ] || return 1
  if [ "$1" = --prefix ]; then echo "$HOME"; return; fi
  echo "brew $*"
  [ -z "$FAIL" ] || return 1
  shift; touch "$@"
}
colima() { echo "colima $*"; touch ready; }
get_key() { :; }
build_image() { echo building; exit 0; }
for tool in $TOOLS; do touch "$tool"; done
main --agents codex
"""
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / 'answer').write_text(answer + '\n')
            return subprocess.run(['sh', '-s'], input=source + stubs, text=True, cwd=home,
                                  env={'HOME': home, 'PATH': '/usr/bin:/bin', 'APP': '', 'CONTEXT': '',
                                       'TOOLS': '', 'FAIL': '', **env},
                                  capture_output=True, timeout=5)

    def test_fresh_mac_continues_to_build(self):
        r = self.setup_mac()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['install-homebrew', 'brew install colima docker docker-buildx',
                                                'colima start --runtime docker', 'building'])
        self.assertIn('administrator password', r.stderr)

    def test_existing_brew_and_partial_install(self):
        r = self.setup_mac(TOOLS='brew docker')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('brew install colima docker-buildx', r.stdout)
        self.assertNotIn('install-homebrew', r.stdout)

    def test_existing_colima_starts_without_installing(self):
        r = self.setup_mac(TOOLS='docker colima plugin', CONTEXT='colima')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['colima start --runtime docker', 'building'])
        self.assertNotIn('Install ', r.stderr)

    def test_running_or_stopped_runtimes(self):
        for env, expected in [({'TOOLS': 'docker ready'}, 'building'),
                              ({'TOOLS': 'docker', 'CONTEXT': 'desktop-linux', 'APP': 'Docker'}, 'Starting Docker.'),
                              ({'APP': 'OrbStack'}, 'Starting OrbStack.')]:
            r = self.setup_mac(**env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(expected, r.stderr + r.stdout)
            self.assertIn('building', r.stdout)
            self.assertNotIn('Install ', r.stderr)

    def test_decline_and_failed_install_stop_before_build(self):
        for r in [self.setup_mac('n'), self.setup_mac(FAIL='1')]:
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('building', r.stdout)
            self.assertNotIn('colima start', r.stdout)
        self.assertEqual(self.setup_mac('n').stdout, '')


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
                for prompt, answer in [(b'Parallel agents', b'2\n'), (b'Five-hour reserve', b'35\n'), (b'Weekly reserve', b'\n')]:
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
                self.assertEqual(output.count(b'COUNT:2'), 3)
                self.assertNotIn(b'RUN:claude', output)
                self.assertIn(b'[x]', output)
            finally:
                os.close(master)

    def launch(self, args, **env):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            return subprocess.run(['sh', '-s', '--', *args], input=source + STUBS, text=True,
                                  cwd=work, capture_output=True, env={'HOME': work, 'PATH': '/usr/bin:/bin', **env})

    def test_workers_default_override_and_invalid_values(self):
        self.assertIn('COUNT:1', self.launch(['--agents', 'codex']).stderr)
        self.assertIn('COUNT:3', self.launch(['--agents', 'codex'], LC_WORKERS='3').stderr)
        result = self.launch(['--agents', 'codex,agy', '--workers', '2'], LC_WORKERS='3')
        self.assertEqual(result.stderr.count('COUNT:2'), 2)
        for value in ('0', '-1', '3.2', '', 'x'):
            result = self.launch(['--agents', 'codex', '--workers', value])
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('RUN:', result.stderr)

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

    def test_unattended_run_never_asks_and_keeps_saved_choice(self):
        result = self.launch(['--agents', 'codex'], MENU='mission|cryo||Cryo\\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('What should your agents work on', result.stderr)
        self.assertIn('CHOICE:auto  {"gpus": []}', result.stderr)
        result = self.launch(['--agents', 'codex'], LC_CHOICE='mission:cryo')
        self.assertIn('CHOICE:mission:cryo ', result.stderr)

    def test_terminal_chooser_offers_priorities_first_then_missions_and_continuations(self):
        menu = 'mission|cryo||Cryoprotectants - does simulation help (needs ram_gb 16)\\nmission|cryo|7|   Continue from the workbook audit\\n'
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')
        stubs = STUBS.replace('main "$@"', 'DIR=$HOME/.longevidence KEY=k BASE=b MODEL= EFFORT= LC_WORKERS=1 LC_RESERVE_5H=20 LC_RESERVE_WEEKLY=20 DOCKER=fake_docker STARTED=\nINTERACTIVE=1\nchoose_mission\nstart_worker codex\ncat "$HOME/.longevidence/choice" >&2\n')
        for answer, expected in [('3', 'CHOICE:mission:cryo 7'), ('', 'CHOICE:auto '), ('2', 'CHOICE:mission:cryo ')]:
            with tempfile.TemporaryDirectory() as home:
                (Path(home) / 'answer').write_text(answer + '\n')
                r = subprocess.run(['sh', '-s'], input=source + stubs, text=True, cwd=home, capture_output=True,
                                   env={'HOME': home, 'PATH': '/usr/bin:/bin', 'MENU': menu, 'IMAGE': 'x', 'GPU': ''})
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stderr.splitlines()
            self.assertIn('  1  Follow Longevidence priorities (the most useful work for this machine)', lines)
            self.assertLess(lines.index('  1  Follow Longevidence priorities (the most useful work for this machine)'),
                            lines.index('  2  Cryoprotectants - does simulation help (needs ram_gb 16)'))
            self.assertIn('  3     Continue from the workbook audit', lines)
            self.assertIn(expected, r.stderr)
            self.assertEqual(lines[-1], expected.split()[0].removeprefix('CHOICE:'))

    def test_menu_parser_reads_the_missions_api(self):
        source = (STATIC / 'go').read_text()
        menu_py = source.split("MENU_PY='", 1)[1].split("'\n", 1)[0]
        data = {'choices': [{'kind': 'auto', 'label': 'Follow Longevidence priorities'},
                            {'kind': 'mission', 'id': 4, 'slug': 'cryo', 'title': 'Cryo', 'purpose': 'Test the premise',
                             'needs': {'ram_gb': 16}, 'resumable': [{'offer_id': 9, 'title': 'baseline rerun'}], 'compatible': True},
                            {'kind': 'mission', 'id': 5, 'title': 'GPU only', 'compatible': False}]}
        r = subprocess.run([sys.executable, '-c', menu_py], input=json.dumps(data), text=True, capture_output=True, check=True)
        self.assertEqual(r.stdout.splitlines(), ['mission|cryo||Cryo - Test the premise (needs ram_gb 16)',
                                                 'mission|cryo|9|   Continue from baseline rerun'])

    def test_container_runs_the_release_worker_by_digest(self):
        docker = (STATIC / 'worker.Dockerfile').read_text()
        self.assertIn('/challenge/releases/current.json', docker)
        self.assertIn('sha256sum -c', docker)
        self.assertNotIn('/challenge/worker.py" -o', docker)
        self.assertIn('/opt/research', docker)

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
