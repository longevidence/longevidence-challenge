"""Apply after installing task-pages.nginx.conf. Run as root on the Caddy host."""
import pathlib, subprocess, time
config = pathlib.Path('/etc/caddy/Caddyfile')
old = config.read_text()
if '127.0.0.1:8791' in old:
    raise SystemExit('Task proxy already configured')
subprocess.run(['systemctl','is-active','nginx'],check=True)
lines = old.splitlines(keepends=True)
for i,line in enumerate(lines):
    if '@challengeDynamic path ' in line:
        lines[i] = line.replace(' /challenge/t/* ', ' ')
    if 'header @lcOther Content-Security-Policy' in line:
        lines[i] = line.replace("connect-src 'none'", "connect-src 'self'")
    if 'reverse_proxy @challengeDynamic 127.0.0.1:8790' in line:
        lines[i] = '\t\treverse_proxy /challenge/t/* 127.0.0.1:8791\n' + line
new = ''.join(lines)
assert new.count('127.0.0.1:8791') == 1 and ' /challenge/t/* ' in new
backup = config.with_name('Caddyfile.before-tasks-' + str(time.time_ns()))
backup.write_text(old)
backup.chmod(0o600)
print(backup)
subprocess.run(['caddy','validate','--config','-','--adapter','caddyfile'],input=new.encode(),check=True)
config.write_text(new)
if subprocess.call(['systemctl','restart','caddy']):
    config.write_text(old)
    subprocess.run(['systemctl','restart','caddy'],check=True)
    raise SystemExit('Rolled back')
