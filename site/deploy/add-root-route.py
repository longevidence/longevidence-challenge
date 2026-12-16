"""Route Research Commons independently while keeping the Challenge home redirect.

The site blocks are shared with old wiki hostnames (app.longevidence.org, the.longevidence.app, www.longevipedia.net),
whose fallback still redirects to longevipedia.net. longevidence.org and www.longevidence.org never reach that fallback.
"""
from pathlib import Path
import datetime, subprocess

config = Path('/etc/caddy/Caddyfile')
text = config.read_text()
OLD_PATHS = ('\t\tpath /knowledge /knowledge/ /commons /commons/ /api/kb /api/kb/* /mcp /mcp/ /join.txt\n',)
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
    if catch_all not in block:
        fallback = block.rindex('\n\thandle {\n') + 1
        block = block[:fallback] + catch_all + block[fallback:]
    routes = Path(__file__).with_name('commons-routes.txt').read_text()
    # Earlier path lists for the same matcher are upgraded in place.
    for old in OLD_PATHS:
        block = block.replace(old, routes.split('\n')[2] + '\n')
    if address.startswith('http://'):
        routes = routes.split('\thandle @researchCommons')[0] + (
            '\thandle @researchCommons {\n\t\tredir https://longevidence.org{uri} 308\n\t}\n')
    previous = routes.replace("connect-src 'self'", "connect-src 'none'")
    if previous in block:
        block = block.replace(previous, routes, 1)
    if routes not in block:
        if '@researchCommons' in block or block.count('\t@longevidenceRoot {') != 1:
            raise SystemExit('Inspect existing Commons routes before updating')
        block = block.replace('\t@longevidenceRoot {', routes + '\t@longevidenceRoot {', 1)
    return text[:start] + block + text[end:]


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
