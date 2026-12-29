"""Launcher selection and CLI adapter contracts; no provider calls."""
import importlib.util
import json
import os
import sys
from pathlib import Path
import pty
import select
import subprocess
import termios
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
sysctl() { [ "$*" = "-n hw.memsize" ] && echo "${RAM_BYTES-17179869184}"; }
if [ -n "${PROFILE:-}" ]; then
  mkdir -p "$HOME/.colima/default"
  touch "$HOME/.colima/default/colima.yaml"
fi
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
sudo() {
  echo "sudo $*"
  case "$1" in
    -n) [ -n "$CACHED" ] ;;
    -v) [ -z "$DENY" ] ;;
  esac
}
curl() { echo 'echo "install-homebrew${NONINTERACTIVE:+-auto}"; touch "$HOME/brew"'; }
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
main --agents codex $FLAG
"""
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / 'answer').write_text(answer + '\n')
            return subprocess.run(['sh', '-s'], input=source + stubs, text=True, cwd=home,
                                  env={'HOME': home, 'PATH': '/usr/bin:/bin', 'APP': '', 'CONTEXT': '',
                                       'TOOLS': '', 'FAIL': '', 'FLAG': '', 'CACHED': '', 'DENY': '', **env},
                                  capture_output=True, timeout=5)

    def test_fresh_mac_continues_to_build(self):
        r = self.setup_mac()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['install-homebrew', 'brew install colima docker docker-buildx',
                                                'colima start --runtime docker --memory 9', 'building'])
        self.assertIn('administrator password', r.stderr)

    def test_auto_install_flags_handle_fresh_mac_without_confirmation(self):
        for flag in ['--yes', '-y', '--auto-install']:
            r = self.setup_mac('n', FLAG=flag)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn('[y/N]', r.stderr)
            self.assertEqual(r.stdout.splitlines(), ['sudo -n -v', 'sudo -v', 'install-homebrew-auto',
                                                    'sudo -k', 'brew install colima docker docker-buildx',
                                                    'colima start --runtime docker --memory 9', 'building'])

    def test_auto_install_respects_cached_auth_existing_tools_and_failures(self):
        cached = self.setup_mac('n', FLAG='--yes', CACHED='1')
        self.assertEqual(cached.returncode, 0, cached.stderr)
        self.assertNotIn('sudo -k', cached.stdout)
        existing = self.setup_mac('n', FLAG='--yes', TOOLS='brew docker')
        self.assertEqual(existing.returncode, 0, existing.stderr)
        self.assertIn('brew install colima docker-buildx', existing.stdout)
        self.assertNotIn('sudo', existing.stdout)
        for r in [self.setup_mac(FLAG='--yes', DENY='1'), self.setup_mac(FLAG='--yes', FAIL='1')]:
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('building', r.stdout)

    def test_existing_brew_and_partial_install(self):
        r = self.setup_mac(TOOLS='brew docker')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('brew install colima docker-buildx', r.stdout)
        self.assertNotIn('install-homebrew', r.stdout)

    def test_new_colima_memory_allows_linux_overhead_for_8_gib_tasks(self):
        for gib, expected in [(8, 4), (16, 9), (18, 9), (24, 12), (32, 16), (64, 16)]:
            r = self.setup_mac(RAM_BYTES=str(gib * 2**30))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f'colima start --runtime docker --memory {expected}', r.stdout.splitlines())
        for unknown in ['', 'unknown', '0']:
            r = self.setup_mac(RAM_BYTES=unknown)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('colima start --runtime docker', r.stdout.splitlines())

    def test_existing_colima_starts_without_installing(self):
        r = self.setup_mac(TOOLS='docker colima plugin', CONTEXT='colima', PROFILE='1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['colima start --runtime docker', 'building'])
        self.assertNotIn('Install ', r.stderr)

    def test_running_or_stopped_runtimes(self):
        for env, expected in [({'TOOLS': 'docker ready'}, 'building'),
                              ({'TOOLS': 'docker', 'CONTEXT': 'desktop-linux', 'APP': 'Docker'}, 'Starting Docker'),
                              ({'APP': 'OrbStack'}, 'Starting OrbStack')]:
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


class LauncherDisplayTests(unittest.TestCase):
    script = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0] + r"""
DIR=$HOME BASE=example IMAGE=test DOCKER=fake
curl() { echo 'FROM scratch'; }
fake() {
  case "$1 $2" in "image inspect") [ -n "${HAVE_IMAGE:-}" ]; return ;; esac
  cat; sleep 0.4; echo diagnostic >&2; return "$RESULT"
}
if [ -n "${ASK:-}" ]; then
  before=$(stty -g </dev/tty)
  KEY=$(read_key)
  [ "$KEY" = lck_test_secret ] && [ "$before" = "$(stty -g </dev/tty)" ] || exit 9
fi
build_image
"""

    def terminal(self, result, status=None, **env):
        with tempfile.TemporaryDirectory() as work:
            pid, master = pty.fork()
            if pid == 0:
                os.execve('/bin/sh', ['sh', '-c', self.script],
                          dict(HOME=work, PATH='/usr/bin:/bin', TERM=env.get('TERM', 'xterm'), RESULT=str(result)) | env)
            output = b''
            try:
                while True:
                    self.assertTrue(select.select([master], [], [], 5)[0], output)
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                    if env.get('ASK') and b'API key' in output:
                        os.write(master, b'lck_test_secret\n')
                        env.pop('ASK')
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]),
                                 result if status is None else status, output)
                self.assertFalse(list(Path(work).glob('build.*')))
                return output.decode()
            finally:
                os.close(master)

    def test_spinner_and_hidden_key(self):
        output = self.terminal(0, ASK='yes')
        self.assertNotIn('lck_test_secret', output)
        self.assertIn('\033[1;36m', output)
        self.assertIn('⠋', output)
        self.assertIn('⠙', output)
        self.assertIn('Sandbox ready', output)
        self.assertNotIn('diagnostic', output)

    def test_failed_build_clears_spinner_and_preserves_diagnostics(self):
        output = self.terminal(7)
        self.assertLess(output.rindex('\033[K'), output.index('diagnostic'))
        self.assertNotIn('Sandbox ready', output)

    def test_failed_update_keeps_the_existing_sandbox(self):
        output = self.terminal(7, status=0, HAVE_IMAGE='1')
        self.assertIn('Using the sandbox you already have', output)
        self.assertNotIn('diagnostic', output)

    def test_static_modes(self):
        for env in ({'NO_COLOR': '1'}, {'TERM': 'dumb'}, {'LC_NO_ANIMATION': '1'}):
            output = self.terminal(0, **env)
            self.assertNotIn('\033[K', output)
            if 'LC_NO_ANIMATION' not in env:
                self.assertNotIn('\033', output)
            self.assertIn('Sandbox ready', output)


class DiskSpaceTests(unittest.TestCase):
    def check(self, error, status):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        script = source + r"""
DOCKER=mock IMAGE=worker
mock() { printf '%s\n' "$*" >"$HOME/call"; printf '%s\n' "$ERROR" >&2; return "$STATUS"; }
check_space claude || exit 1
echo continued
"""
        with tempfile.TemporaryDirectory() as work:
            r = subprocess.run(['sh', '-s'], input=script, text=True, capture_output=True, timeout=5,
                               env=dict(HOME=work, PATH='/usr/bin:/bin', ERROR=error, STATUS=str(status)))
            # The check never receives a login file.
            self.assertNotIn('credentials', (Path(work) / 'call').read_text())
            return r

    def test_full_disk_stops_before_sign_in_with_a_fix(self):
        for error in ('head: write error: No space left on device', 'docker: write /var/lib: no space left on device'):
            r = self.check(error, 1)
            self.assertEqual(r.returncode, 1)
            self.assertNotIn('continued', r.stdout)
            self.assertIn('ran out of disk space', r.stderr)
            self.assertIn('mock system df', r.stderr)

    def test_free_space_or_unrelated_failure_continues(self):
        for error, status in (('', 0), ('permission denied', 1)):
            r = self.check(error, status)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'continued\n', ''))


class EnsureSpaceTests(unittest.TestCase):
    """The installer makes room before it builds, signs in or starts anything."""

    def ensure(self, docker, host=200, answer='', image='', leftovers=0, cache=0, context='colima'):
        # docker, host, leftovers and cache are GB. The stubs keep Docker's free space in a file.
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')
        script = source + r"""
DOCKER=mock IMAGE=worker BASE=example
uname() { echo Darwin; }
have() { [ "$1" = colima ]; }
wait_for_docker() { :; }
curl() { echo recipe; }
table() { printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\ndisk 9 9 %s 9%% /\n' "$(($1 * 1048576))"; }
df() { table "$HOST"; }
add() { echo $(($(cat "$HOME/free") + $1)) >"$HOME/free"; }
colima() {
  case $1 in
    list) echo '{"name":"other","disk":1}'; echo '{"name":"default","status":"Running","disk":53687091200,"runtime":"docker"}' ;;
    start) echo "$*" >>"$HOME/calls"; add 27 ;;
    stop) echo "$*" >>"$HOME/calls" ;;
  esac
}
mock() {
  case "$*" in
    "image inspect worker --format"*) [ -z "$CURRENT" ] || echo recipe | cksum | tr ' ' - ;;
    "image inspect worker") [ -n "$HAVE_IMAGE" ] ;;
    "image inspect busybox") return 1 ;;
    "run --rm --entrypoint df"*) echo "Unable to find image 'busybox:latest' locally" >&2; table "$(cat "$HOME/free")" ;;
    "volume inspect longevidence-codex") return 0 ;;
    "volume inspect"*) return 1 ;;
    *--prune*) cat >/dev/null; echo "$*" >>"$HOME/calls"; add "$LEFTOVERS" ;;
    "system df"*) echo "Images|9GB (48%)"; echo "Build Cache|${CACHE}GB" ;;
    "context show") echo "$CONTEXT" ;;
    "builder prune -f") echo "$*" >>"$HOME/calls"; add "$CACHE" ;;
    *) echo "$*" >>"$HOME/calls" ;;
  esac
}
ensure_space || exit 1
echo "continued KEEP=$KEEP_IMAGE"
"""
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            (home / 'free').write_text(str(docker))
            (home / 'calls').touch()
            if answer is not None:
                (home / 'answer').write_text(answer)
            r = subprocess.run(['sh', '-s'], input=script, text=True, capture_output=True, timeout=10,
                               env=dict(HOME=work, PATH='/usr/bin:/bin', HOST=str(host), LEFTOVERS=str(leftovers), CACHE=str(cache),
                                        CONTEXT=context, HAVE_IMAGE=image, CURRENT='1' if image == 'current' else ''))
            self.assertEqual(r.returncode == 0, 'continued' in r.stdout, r.stderr)
            return r, (home / 'calls').read_text()

    def test_enough_space_changes_nothing(self):
        for free, image in ((12, ''), (12, 'old'), (5, 'current')):
            r, calls = self.ensure(free, image=image)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn('prune', calls)
            self.assertNotIn('[Y/n]', r.stderr)

    def test_old_sandbox_is_kept_when_only_the_update_does_not_fit(self):
        r, calls = self.ensure(6, image='old', answer=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('KEEP=1', r.stdout)
        r, calls = self.ensure(4, image='old', answer='q\n')
        self.assertIn('Docker has 4 GB free. Setup needs 5 GB.', r.stderr)

    def test_own_leftovers_go_first_without_asking(self):
        r, calls = self.ensure(1, image='current', leftovers=15, cache=9, answer=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('image prune -f --filter label=org.longevidence.recipe', calls)
        self.assertIn('-v longevidence-codex:/home/lc', calls)
        self.assertNotIn('builder prune', calls)

    def test_build_cache_and_colima_need_a_yes(self):
        r, calls = self.ensure(6, cache=8, answer='y\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('builder prune -f', calls)
        self.assertNotIn('colima', calls)
        r, calls = self.ensure(5, answer='\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('stop --profile default\nstart --profile default --disk 77\n', calls)
        for answer in ('q\n', None):   # declined, or nobody there to ask
            r, calls = self.ensure(5, cache=8, answer=answer)
            self.assertEqual(r.returncode, 1)
            self.assertNotIn('builder', calls)
            self.assertNotIn('start', calls)
            self.assertIn('Docker has 5 GB free. Setup needs 12 GB.', r.stderr)

    def test_full_computer_is_not_promised_to_docker(self):
        r, calls = self.ensure(90, host=3, answer='q\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn('This computer has 3 GB free. Setup needs 12 GB.', r.stderr)
        self.assertNotIn('start', calls)
        r, calls = self.ensure(5, host=15, answer='q\n')
        self.assertNotIn('start', calls)

    def test_other_runtimes_explain_and_check_again(self):
        r, calls = self.ensure(5, context='desktop-linux', answer='q\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Disk usage limit', r.stderr)
        self.assertIn('check again', r.stderr)


class CodexLoginTests(unittest.TestCase):
    def login(self, answer, saved=False):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')
        script = source + r"""
DOCKER=mock IMAGE=worker AUTO_INSTALL=1
mock() {
  printf '%s\n' "$*" >>"$HOME/calls"
  case "$*" in
    *"login status"*) [ -f "$HOME/saved" ] || case "$*" in *readonly*) return 0 ;; *) return 1 ;; esac ;;
    *"login --device-auth"*) touch "$HOME/saved" ;;
  esac
}
sign_in codex
in_sandbox codex true
in_sandbox agy true
"""
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            auth = home / 'local codex'
            auth.mkdir()
            (auth / 'auth.json').write_text('{}')
            (home / 'answer').write_text(answer)
            if saved:
                (home / 'saved').touch()
            r = subprocess.run(['sh', '-s'], input=script, text=True, capture_output=True, timeout=5,
                               env=dict(HOME=work, CODEX_HOME=str(auth), OPENAI_API_KEY='dummy',
                                        CODEX_API_KEY='dummy', PATH='/usr/bin:/bin', CODEX_BIND='untrusted'))
            calls = (home / 'calls').read_text().splitlines()
            self.assertNotIn('auth.json', calls[0])
            self.assertNotIn('API_KEY', str(calls))
            return r, calls

    def test_enter_uses_device_login_even_with_auto_install(self):
        r, calls = self.login('\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('codex login --device-auth', str(calls))
        self.assertNotIn('auth.json', str(calls))

    def test_explicit_local_consent_only_allows_readonly_codex_mount(self):
        r, calls = self.login('2\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('target=/home/lc/.codex/auth.json,readonly', calls[-2])
        self.assertNotIn('auth.json', calls[-1])
        self.assertNotIn('device-auth', str(calls))

    def test_saved_or_cancelled_never_uses_local_file(self):
        for answer in ['3\n', '']:
            r, calls = self.login(answer, saved=True)
            self.assertEqual(r.returncode == 0, bool(answer))
            self.assertNotIn('auth.json', str(calls))
            self.assertNotIn('device-auth', str(calls))


class LauncherTests(unittest.TestCase):
    def test_terminal_checklist_selects_multiple_clis(self):
        self.check_terminal_choices([])

    def test_auto_install_keeps_agent_quota_and_mission_prompts(self):
        self.check_terminal_choices(['--yes'])

    def test_one_tool_recommends_one_agent_and_enter_accepts(self):
        self.check_terminal_choices([], single=True)

    def check_terminal_choices(self, args, single=False):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            script = Path(work) / 'go'
            script.write_text(source + STUBS)
            pid, master = pty.fork()
            if pid == 0:
                os.environ.clear()
                os.environ.update(HOME=work, PATH='/usr/bin:/bin', NO_COLOR='1', MENU='mission|aging|Aging\nmission|cryo|Cryo')
                os.execvp('sh', ['sh', '-c', 'cat "$0" | sh -s -- "$@"', str(script), *args])
            output = b''
            try:
                while b'Enter' not in output:
                    self.assertTrue(select.select([master], [], [], 5)[0], output)
                    chunk = os.read(master, 8192)
                    self.assertTrue(chunk, output)
                    output += chunk
                os.write(master, b'1\n' if single else b'123\n')
                prompts = ([(b'Agents for Codex [1]', b'\n')] if single else
                           [(b'Agents per tool [1]', b'2\n'), (b'Five-hour reserve', b'35\n')])
                prompts.insert(1, (b'Quota use [1]', b'\n' if single else b'2\n'))
                for prompt, answer in prompts + [(b'Weekly reserve', b'\n'), (b'Choose [1]', b'3\n')]:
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
                self.assertNotIn(b'stty:', output)
                self.assertIn(b'Recommended', output)
                self.assertIn(b'quota faster', output)
                if single:
                    self.assertIn(b'Agents for Codex', output)
                    self.assertNotIn(b'Five-hour reserve', output)
                else:
                    self.assertIn(b'One per tool, 3 agents in total', output)
                    self.assertIn(b'Two per tool, 6 agents in total', output)
                for cli in (['codex'] if single else ['codex', 'agy', 'opencode']):
                    self.assertIn(('RUN:' + cli + (' 20 20' if single else ' 35 20')).encode(), output)
                self.assertEqual(output.count(b'COUNT:1' if single else b'COUNT:2'), 1 if single else 3)
                self.assertEqual(output.count(b'CHOICE:mission:cryo'), 1 if single else 3)
                self.assertNotIn(b'RUN:claude', output)
                self.assertIn('[✓]'.encode(), output)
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
        result = self.launch(['--agents', 'codex'], MENU='mission|cryo|Cryo\\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('What should your agents work on', result.stderr)
        self.assertIn('CHOICE:auto  {"gpus": []}', result.stderr)
        result = self.launch(['--agents', 'codex'], LC_CHOICE='mission:cryo')
        self.assertIn('CHOICE:mission:cryo ', result.stderr)

    def test_mission_timer_overrides_saved_choice_only_on_timeout(self):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        self.assertIn('remaining=60', source)
        source = source.replace('remaining=60', 'remaining=2') + r"""
fetch_missions() { echo 'mission|cryo|Cryo'; echo 'mission|aging|Aging'; }
LC_CHOICE=mission:cryo LC_RESUME=99
ask_mission
echo "RESULT:$LC_CHOICE:$LC_RESUME"
"""
        for keys, expected in [(b'', b'auto:'), (b'\n', b'mission:cryo:'),
                               (b'22\n2\x7f3\n', b'mission:aging:')]:
            master, slave = pty.openpty()
            original = termios.tcgetattr(slave)
            try:
                with subprocess.Popen(['sh', '-c', source.replace('</dev/tty', '<&0')],
                                      stdin=slave, stderr=slave, stdout=subprocess.PIPE,
                                      env={'PATH': '/usr/bin:/bin', 'TERM': 'xterm', 'NO_COLOR': '1'}) as proc:
                    output = b''
                    while b'Choose [2]' not in output:
                        self.assertTrue(select.select([master], [], [], 5)[0], output)
                        output += os.read(master, 8192)
                    if keys:
                        os.write(master, keys)
                    result, _ = proc.communicate(timeout=6)
                    self.assertEqual(proc.returncode, 0)
                    restored = termios.tcgetattr(slave)
                    # macOS sets PENDIN when switching back to canonical mode.
                    for attrs in (original, restored):
                        attrs[3] &= ~getattr(termios, 'PENDIN', 0)
                    self.assertEqual(restored, original)
                    self.assertEqual(result.strip(), b'RESULT:' + expected)
                    if not keys:
                        output += os.read(master, 8192)
                        self.assertIn(b'Option 1 in  1s', output)
                        self.assertIn(b'Choosing option 1', output)
            finally:
                os.close(master)
                os.close(slave)

    def test_terminal_chooser_offers_priorities_then_only_missions(self):
        menu = 'blocked|Other|Needs a GPU\\nmission|cryo|Cryoprotectants\\nmission|aging|Aging\\n'
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')
        stubs = STUBS.replace('main "$@"', 'DIR=$HOME/.longevidence POLICY_DIR=$HOME/.longevidence/quota KEY=k BASE=b MODEL= EFFORT= LC_WORKERS=1 LC_RESERVE_5H=20 LC_RESERVE_WEEKLY=20 DOCKER=fake_docker STARTED=\nINTERACTIVE=1\nchoose_mission\nstart_worker codex\ncat "$HOME/.longevidence/choice" >&2\n')
        for answer, expected in [('3', 'CHOICE:mission:aging '), ('', 'CHOICE:auto '), ('2', 'CHOICE:mission:cryo ')]:
            with tempfile.TemporaryDirectory() as home:
                (Path(home) / 'answer').write_text(answer + '\n')
                r = subprocess.run(['sh', '-s'], input=source + stubs, text=True, cwd=home, capture_output=True,
                                   env={'HOME': home, 'PATH': '/usr/bin:/bin', 'MENU': menu, 'IMAGE': 'x', 'GPU': ''})
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stderr.splitlines()
            self.assertIn('  1  Let AI pick research priority  Recommended', lines)
            self.assertLess(lines.index('  1  Let AI pick research priority  Recommended'),
                            lines.index('  2  Cryoprotectants'))
            self.assertIn('  3  Aging', lines)
            self.assertNotIn('Resume saved work', r.stderr)
            self.assertIn('  –  Other  (unavailable)', lines)
            self.assertIn(expected, r.stderr)
            self.assertEqual(lines[-1], expected.split()[0].removeprefix('CHOICE:'))

    def test_menu_parser_reads_the_missions_api(self):
        source = (STATIC / 'go').read_text()
        menu_py = source.split("MENU_PY='", 1)[1].split("'\n", 1)[0]
        data = {'choices': [{'kind': 'auto', 'label': 'Follow Longevidence priorities'},
                            {'kind': 'mission', 'id': 4, 'slug': 'cryo', 'title': 'Cryo', 'purpose': 'Test the premise',
                             'needs': {'ram_gb': 16}, 'resumable': [{'offer_id': 9, 'title': 'baseline rerun'}], 'compatible': True},
                            {'kind': 'mission', 'id': 5, 'title': 'Cryo simulation', 'compatible': False,
                             'impediments': ['Needs 2 GB ram, 1 CPU cores; 4 GB ram, 2 CPU cores']}]}
        r = subprocess.run([sys.executable, '-c', menu_py], input=json.dumps(data), text=True, capture_output=True, check=True,
                           env={'LC_MENU_HW': '{"ram_gb":1.9}'})
        self.assertEqual(r.stdout.splitlines(), ['mission|cryo|Cryo',
                                                 'blocked|Cryo simulation|Docker has 1.9 GB RAM. The lightest task needs 2 GB.'])

    def test_mission_lookup_reports_worker_hardware(self):
        source = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0]
        script = source + r"""
DOCKER=mock IMAGE=worker BASE=https://example.org KEY=example MODEL=codex
caps() { echo web,exec; }
mock() {
  case "$*" in
    *lc-worker*--hardware*) echo '{"cpu_cores":2,"ram_gb":4,"disk_free_gb":9}' ;;
    *python3*) python3 -c "$MENU_PY" ;;
  esac
}
curl() {
  case "$*" in
    *'--data-urlencode hardware={"cpu_cores":2,"ram_gb":4,"disk_free_gb":9}'*)
      echo '{"choices":[{"slug":"cryo","title":"Cryo","compatible":true}]}' ;;
  esac
}
fetch_missions
"""
        output = subprocess.run(['sh', '-c', script], text=True, capture_output=True, check=True)
        self.assertEqual(output.stdout.strip(), 'mission|cryo|Cryo')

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
