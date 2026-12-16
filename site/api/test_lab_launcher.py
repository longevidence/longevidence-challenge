"""Viewer launch choices, separate from the always-on Docker server."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

STATIC = Path(__file__).resolve().parents[1] / 'dist/challenge'
SCRIPT = (STATIC / 'go').read_text().rsplit('main "$@"', 1)[0].replace('</dev/tty', '<"$HOME/answer"')


class PocketLabLauncher(unittest.TestCase):
    def run_setup(self, answer='', mode='ask', system='Darwin'):
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / 'answer').write_text(answer + '\n')
            stubs = r"""
uname() { echo "$SYSTEM"; }
sw_vers() { echo 15.1; }
fake_docker() { echo "$*" >>"$HOME/calls"; }
curl() { return 0; }
start_gateway() { echo gateway; }
open_lab_app() { echo native; }
open_url() { echo "browser $1"; }
DOCKER=fake_docker BASE=https://example.org STARTED=codex IMAGE=test
INTERACTIVE=1 AUTO_INSTALL=1 LAB_PORT=8788 LAB_DIR=$HOME/viewer
start_lab
"""
            r = subprocess.run(['sh', '-s'], input=SCRIPT + stubs, text=True, capture_output=True,
                               env=dict(HOME=work, PATH='/usr/bin:/bin', LAB_OPEN=mode, SYSTEM=system), check=True)
            calls = (Path(work) / 'calls').read_text()
            self.assertIn('127.0.0.1:8788:8767', calls)
            self.assertIn('longevidence-codex:/rooms/codex:ro', calls)
            self.assertNotIn('LC_API_KEY', calls)
            return r.stdout.splitlines()

    def test_skip_keeps_server_and_network(self):
        self.assertEqual(self.run_setup(), ['gateway'])
        self.assertEqual(self.run_setup('y', 'no'), ['gateway'])

    def test_opt_in_launches_correct_viewer(self):
        self.assertEqual(self.run_setup('y'), ['gateway', 'native'])
        self.assertEqual(self.run_setup(mode='yes'), ['gateway', 'native'])
        self.assertEqual(self.run_setup('yes', system='Linux'), ['gateway', 'browser http://127.0.0.1:8788/'])

    def test_assets_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as work:
            script = SCRIPT + r"""
LAB_DIR=$HOME/viewer
lab_download "$LAB_GATEWAY_SHA" pyz
lab_download "$LAB_MAC_SHA" zip
curl() { printf 'bad download' > "$LAB_DIR/bad"; return 0; }
echo invalid > "$LAB_DIR/$LAB_GATEWAY_SHA.pyz"
if lab_download "$LAB_GATEWAY_SHA" pyz; then exit 9; fi
"""
            r = subprocess.run(['sh', '-s'], input=script, text=True, capture_output=True,
                               env=dict(os.environ, HOME=work, BASE=STATIC.parent.as_uri()))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('failed verification', r.stderr)
