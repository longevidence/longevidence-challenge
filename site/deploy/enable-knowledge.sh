#!/bin/bash
# Apply from a site checkout on the host. Existing Challenge installation and PostgreSQL are required.
set -euo pipefail
cd "$(dirname "$0")/.."
root=/opt/longevidence-challenge
test -x "$root/kb/env/bin/python"
test -f /var/lib/longevidence-challenge/challenge.db
"$root/kb/env/bin/python" -B -c 'import sys; sys.path.insert(0,"api"); import server, knowledge_views, onnxruntime, psycopg'
install -m 644 deploy/knowledge-env.txt /etc/longevidence-challenge/knowledge
install -m 644 deploy/longevidence-index.service /etc/systemd/system/
install -m 755 deploy/run-index.sh "$root/kb/"
for f in commons_index knowledge knowledge_api knowledge_views knowledge_mcp knowledge_claims aging_catalog catalog_links work_types work_views engine seed server; do
    install -m 644 "api/$f.py" "$root/api/$f.py"
done
install -m 644 dist/challenge/{knowledge.css,knowledge.js,join.txt,index.html,worker.py} "$root/challenge/"
mkdir -p /etc/systemd/system/longevidence-challenge-api.service.d
cat >/etc/systemd/system/longevidence-challenge-api.service.d/knowledge.conf <<'UNIT'
[Service]
EnvironmentFile=/etc/longevidence-challenge/knowledge
ExecStart=
ExecStart=/opt/longevidence-challenge/kb/env/bin/python /opt/longevidence-challenge/api/server.py
MemoryMax=768M
UNIT
cat >/etc/systemd/system/longevidence-index.timer <<'UNIT'
[Unit]
Description=Refresh the public research graph on this host
[Timer]
OnBootSec=2min
OnUnitInactiveSec=2min
Unit=longevidence-index.service
[Install]
WantedBy=timers.target
UNIT
sed 's/knowledge.py$/knowledge.py --catalog/' deploy/longevidence-index.service > /etc/systemd/system/longevidence-catalog.service
cat >/etc/systemd/system/longevidence-catalog.timer <<'UNIT'
[Unit]
Description=Check annotate.bio metadata daily
[Timer]
OnCalendar=*-*-* 04:23:00 UTC
Persistent=true
Unit=longevidence-catalog.service
[Install]
WantedBy=timers.target
UNIT
sed 's/knowledge.py$/knowledge.py --feeds/' deploy/longevidence-index.service > /etc/systemd/system/longevidence-feeds.service
cat >/etc/systemd/system/longevidence-feeds.timer <<'UNIT'
[Unit]
Description=Refresh medical and aging catalogues
[Timer]
OnCalendar=Sun *-*-* 05:15:00 UTC
Persistent=true
Unit=longevidence-feeds.service
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl start longevidence-index.service
systemctl enable --now longevidence-index.timer longevidence-catalog.timer longevidence-feeds.timer
systemctl restart longevidence-challenge-api
curl --retry 5 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8790/challenge/api/kb/stats
python3 deploy/add-api-route.py
python3 deploy/add-root-route.py
