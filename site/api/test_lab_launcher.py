"""Viewer launch choices, separate from the always-on Docker server."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

STATIC = Path(__file__).resolve().parents[1] / 'dist/challenge'
SCRIPT = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')
GATEWAY_SHA = re.search(r'^LAB_GATEWAY_SHA=([a-f0-9]{64})$', SCRIPT, re.M)[1]
GATEWAY = STATIC / 'lab/downloads' / f'{GATEWAY_SHA}.pyz'


class PocketLabLauncher(unittest.TestCase):
    def run_setup(self, answer='', mode='ask', system='Darwin', slow=''):
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / 'answer').write_text(answer + '\n')
            stubs = r"""
uname() { echo "$SYSTEM"; }
sw_vers() { echo 15.1; }
fake_docker() { echo "$*" >>"$HOME/calls"; }
sleep() { :; }
curl() { [ -z "$SLOW" ]; }
start_gateway() { echo gateway; }
open_url() { echo "browser $1"; }
DOCKER=fake_docker BASE=https://example.org STARTED=codex IMAGE=test
INTERACTIVE=1 AUTO_INSTALL=1 LAB_PORT=8788 LAB_DIR=$HOME/viewer
start_lab
"""
            r = subprocess.run(['sh', '-s'], input=SCRIPT + stubs, text=True, capture_output=True,
                               env=dict(HOME=work, PATH='/usr/bin:/bin', LAB_OPEN=mode, SYSTEM=system, SLOW=slow), check=True)
            calls = (Path(work) / 'calls').read_text()
            self.assertIn('127.0.0.1:8788:8767', calls)
            self.assertIn('longevidence-codex:/rooms/codex:ro', calls)
            self.assertNotIn('LC_API_KEY', calls)
            # The link is there from the start and again in the banner, however setup goes.
            before, banner = r.stderr.split('WATCH AND CONTROL YOUR AGENTS', 1)
            self.assertIn('http://localhost:8788/', before)
            self.assertIn('http://localhost:8788/', banner)
            return r.stdout.splitlines()

    def test_skip_keeps_server_and_network(self):
        self.assertEqual(self.run_setup('n'), ['gateway'])
        self.assertEqual(self.run_setup('y', 'no'), ['gateway'])

    def test_opt_in_launches_correct_viewer(self):
        browser = ['gateway', 'browser http://localhost:8788/']
        self.assertEqual(self.run_setup('y'), browser)
        self.assertEqual(self.run_setup(), browser)
        self.assertEqual(self.run_setup(mode='yes'), browser)
        self.assertEqual(self.run_setup('yes', system='Linux'), browser)

    def test_slow_viewer_still_shows_the_link(self):
        self.assertEqual(self.run_setup(slow='1'), [])

    def test_activity_repeats_the_link_and_still_ends_with_the_workers(self):
        script = SCRIPT + r"""
docker() { case $1 in inspect) [ "$2" = longevidence-codex ] ;; logs) sleep 1.5; echo working ;; esac; }
DOCKER=docker LAB_PORT=8788 LAB_REPEAT=0.3
follow_logs
"""
        r = subprocess.run(['sh', '-c', script], text=True, capture_output=True,
                           env=dict(HOME='/nonexistent', PATH='/usr/bin:/bin'), timeout=10)
        self.assertIn('[codex] working', r.stdout)
        self.assertEqual(r.stderr.count('http://localhost:8788/'), 2)

    @unittest.skipUnless(GATEWAY.is_file(), f'Missing {GATEWAY}')
    def test_assets_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as work:
            script = SCRIPT + r"""
LAB_DIR=$HOME/viewer
lab_download "$LAB_GATEWAY_SHA" pyz
curl() { printf 'bad download' > "$LAB_DIR/bad"; return 0; }
echo invalid > "$LAB_DIR/$LAB_GATEWAY_SHA.pyz"
if lab_download "$LAB_GATEWAY_SHA" pyz; then exit 9; fi
"""
            r = subprocess.run(['sh', '-s'], input=script, text=True, capture_output=True,
                               env=dict(os.environ, HOME=work, BASE=STATIC.parent.as_uri()))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('failed verification', r.stderr)
