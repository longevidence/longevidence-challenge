"""Run on the host. Adds the submission-service proxy inside the existing /challenge handle.
Backs up the Caddyfile, validates, and restarts (admin API is off); restores on any failure.
"""
from pathlib import Path
import datetime, subprocess
config = Path('/etc/caddy/Caddyfile')
text = config.read_text()
old = '''\t\theader Content-Security-Policy "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'none'; base-uri 'none'; frame-ancestors 'none'"
\t\tfile_server
\t}'''
new = '''\t\theader Content-Security-Policy "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'none'; base-uri 'none'; frame-ancestors 'none'"
\t\t@challengeDynamic path /challenge/api/* /challenge/c/* /challenge/contributions /challenge/contributions/ /challenge/submit /challenge/submit/
\t\trequest_body @challengeDynamic {
\t\t\tmax_size 128KB
\t\t}
\t\treverse_proxy @challengeDynamic 127.0.0.1:8790
\t\tfile_server
\t}'''
dynamic = '/challenge/review /challenge/review/ /challenge/activity /challenge/activity/ /challenge/credits /challenge/credits/'
engine = ('/challenge/problems /challenge/problems/ /challenge/queue /challenge/queue/ /challenge/p/* /challenge/n/* /challenge/t/* /challenge/w/* '
          '/challenge/admin /challenge/admin/*')
auth = '/challenge/auth/* /challenge/account /challenge/account/*'
legacy_new = new
review_new = new.replace('/challenge/submit/\n', '/challenge/submit/ '+dynamic+'\n')
engine_new = new.replace('/challenge/submit/\n', '/challenge/submit/ '+dynamic+' '+engine+'\n')
people = '/challenge/questions/* /challenge/researchers /challenge/researchers/* /challenge/invite/*'
auth_new = new.replace('/challenge/submit/\n', '/challenge/submit/ '+dynamic+' '+engine+' '+auth+'\n')
people_new = new.replace('/challenge/submit/\n', '/challenge/submit/ '+dynamic+' '+engine+' '+auth+' '+people+'\n')
board = '/challenge/leaderboard /challenge/leaderboard/'
new = new.replace('/challenge/submit/\n', '/challenge/submit/ '+dynamic+' '+engine+' '+auth+' '+people+' '+board+'\n')
# The landing page can post to the first-party API. Other pages keep connect-src 'none'.
board_new = new
policy = new.splitlines()[0].strip().removeprefix('header ')
paths = 'path /challenge /challenge/ /challenge/index.html'
csp_new = new.replace('header ' + policy,
                      '@lcLanding ' + paths + '\n\t\t@lcOther not ' + paths +
                      '\n\t\theader @lcLanding ' + policy.replace("connect-src 'none'", "connect-src 'self'") +
                      '\n\t\theader @lcOther ' + policy)
new = csp_new.replace(board + '\n', board + ' /challenge/map /challenge/map/\n')
map_new = new
new = map_new.replace('/challenge/map/\n', '/challenge/map/ /challenge/knowledge /challenge/knowledge/\n')
knowledge_new = new
new = knowledge_new.replace('/challenge/knowledge/\n', '/challenge/knowledge/ /challenge/sources /challenge/sources/\n')
# Route just HTML documents through the page counter. Keep static files
# available during an API restart, without changing unrelated host fallbacks.
sources_new = new
documents = ' '.join('/challenge/' + folder + suffix
                     for folder in ('', 'about/', 'how/', 'process/', 'research/')
                     for suffix in ('', 'index.html'))
new = new.replace('\t\tfile_server', f"""\t\t@lcPages {{
\t\t\tmethod GET
\t\t\tpath {documents}
\t\t}}
\t\treverse_proxy @lcPages 127.0.0.1:8790 {{
\t\t\ttransport http {{
\t\t\t\tresponse_header_timeout 2s
\t\t\t}}
\t\t\t@unavailable status 429 5xx
\t\t\thandle_response @unavailable {{
\t\t\t\tfile_server
\t\t\t}}
\t\t}}
\t\tfile_server""")
new += f"""
\thandle_errors 502 503 504 {{
\t\t@lcFallback {{
\t\t\thost longevidence.org www.longevidence.org
\t\t\tpath {documents}
\t\t}}
\t\thandle @lcFallback {{
\t\t\troot * /opt/longevidence-challenge
\t\t\theader X-Content-Type-Options nosniff
\t\t\theader Referrer-Policy same-origin
\t\t\theader {policy.replace("connect-src 'none'", "connect-src 'self'")}
\t\t\tfile_server {{
\t\t\t\tstatus 200
\t\t\t}}
\t\t}}
\t\trespond "{{err.status_text}}" {{err.status_code}}
\t}}"""
# Mission pages are server-rendered.
documents_new = new
new = documents_new.replace('/challenge/sources/\n', '/challenge/sources/ /challenge/missions /challenge/missions/*\n', 1)
# The scoped Lab service worker fetches public UI assets for offline use.
missions_new = new
new = missions_new.replace(paths + '\n', paths + ' /challenge/lab/sw.js\n')
new = new.replace('\t\t@lcLanding path', '\t\theader /challenge/lab/manifest.webmanifest Content-Type application/manifest+json\n\t\t@lcLanding path')
# The Muse page is a counted document too.
before_muse = new
new = before_muse.replace(documents, documents + ' /challenge/muse/ /challenge/muse/index.html')
if new in text:
    print('API route already present; no config change.'); raise SystemExit(0)
if before_muse in text:
    old = before_muse
elif missions_new in text:
    old = missions_new
elif documents_new in text:
    old = documents_new
elif sources_new in text:
    old = sources_new
elif knowledge_new in text:
    old = knowledge_new
elif map_new in text:
    old = map_new
elif csp_new in text:
    old = csp_new
elif board_new in text:
    old = board_new
elif people_new in text:
    old = people_new
elif auth_new in text:
    old = auth_new
elif engine_new in text:
    old = engine_new
elif review_new in text:
    old = review_new
elif legacy_new in text:
    old = legacy_new

if text.count(old) != 1:
    raise SystemExit('Expected challenge handle changed; inspect config before proceeding.')
backup = config.with_name('Caddyfile.backup-challenge-api-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
backup.write_text(text); backup.chmod(0o600)
config.write_text(text.replace(old, new, 1))
check = subprocess.run(['caddy', 'validate', '--config', str(config), '--adapter', 'caddyfile'], capture_output=True, text=True)
if check.returncode:
    config.write_text(text); print(check.stderr[-2000:]); raise SystemExit('Validation failed; original config restored.')
action = 'restart' if '\tadmin off' in text else 'reload'
run = subprocess.run(['systemctl', action, 'caddy'], capture_output=True, text=True)
if run.returncode:
    config.write_text(text); subprocess.run(['systemctl', action, 'caddy'], check=True)
    raise SystemExit('Activation failed; original config restored and reactivated.')
print('Caddy validated and activated using', action, 'Backup:', backup)
