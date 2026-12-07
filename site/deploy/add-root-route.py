"""Send every longevidence.org path outside /challenge to /challenge/ (idempotent; run by deploy-api.sh).

The site blocks are shared with old wiki hostnames (app.longevidence.org, the.longevidence.app, www.longevipedia.net),
whose fallback still redirects to longevipedia.net. longevidence.org and www.longevidence.org never reach that fallback.
"""
from pathlib import Path
import datetime, subprocess

config = Path('/etc/caddy/Caddyfile')
text = config.read_text()
catch_all = '''\t@longevidenceOther host longevidence.org www.longevidence.org
\thandle @longevidenceOther {
\t\theader Cache-Control "no-store"
\t\tredir https://longevidence.org/challenge/ 302
\t}
'''


def update_site(text, address):
    start = text.index('\n' + address)
    end = text.index('\n}', start)
    block = text[start:end]
    if catch_all in block:
        return text
    fallback = block.rindex('\n\thandle {\n') + 1   # the unmatched-host fallback is the last block in the site
    return text[:start] + block[:fallback] + catch_all + block[fallback:] + text[end:]


new = update_site(text, 'longevidence.org:443, www.longevidence.org:443')
new = update_site(new, 'http://longevidence.org, http://www.longevidence.org')
if new == text:
    print('longevidence.org catch-all already present.')
    raise SystemExit(0)

backup = config.with_name('Caddyfile.backup-root-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
backup.write_text(text); backup.chmod(0o600)
config.write_text(new)
check = subprocess.run(['caddy', 'validate', '--config', str(config), '--adapter', 'caddyfile'], capture_output=True, text=True)
if check.returncode:
    config.write_text(text); print(check.stderr[-2000:]); raise SystemExit('Validation failed; original config restored.')
action = 'restart' if '\tadmin off' in text else 'reload'
run = subprocess.run(['systemctl', action, 'caddy'], capture_output=True, text=True)
if run.returncode:
    config.write_text(text); subprocess.run(['systemctl', action, 'caddy'], check=True)
    raise SystemExit('Activation failed; original config restored and reactivated.')
print('Caddy validated and activated using', action, 'Backup:', backup)
