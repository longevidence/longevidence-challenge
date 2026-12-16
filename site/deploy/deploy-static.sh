#!/bin/sh
# Publish dist/challenge to the Longevidence host (kami2).
# Backs up the live directory on the server first, then updates files in place.
# Usage: SSH_KEY=/path/to/key ./deploy/deploy-static.sh
set -eu
cd "$(dirname "$0")/.."
HOST=${HOST:?Set HOST to the deployment SSH destination}
SSH_KEY=${SSH_KEY:?Set SSH_KEY to your deployment key path}
SSH="ssh -o BatchMode=yes -o ConnectTimeout=10 -i $SSH_KEY"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)

# join.txt, the worker release and the copy lines are generated from instructions/.
python3 scripts/build-instructions.py
python3 scripts/build-instructions.py --check
# The research director skill installs with curl .../challenge/director/install.sh | sh.
mkdir -p dist/challenge/director/scripts
for f in SKILL.md INSTALL.md SHA256SUMS install.sh scripts/director.py; do cp "../.agents/skills/research-director/$f" "dist/challenge/director/$f"; done

$SSH "$HOST" "cp -a /opt/longevidence-challenge/challenge /opt/longevidence-challenge/challenge.backup-$STAMP"
rsync -rlpt -e "$SSH" dist/challenge/ "$HOST:/opt/longevidence-challenge/challenge/"
echo "Backup on server: /opt/longevidence-challenge/challenge.backup-$STAMP"

for path in /challenge/ /challenge/style.css /challenge/app.js /challenge/join.txt /challenge/releases/current.json /challenge/tasks/lc-001.json /challenge/assets/archivo-expanded.woff2; do
  printf '%s %s\n' "$(curl -s -o /dev/null -w '%{http_code}' "https://longevidence.org$path")" "$path"
done
# The server fills the landing leaderboard (<!--board-->), so compare with that list emptied.
board='import re,sys; sys.stdout.write(re.sub(r"<ol class=\"board-top\">.*?</ol>", "<ol class=\"board-top\"></ol>", sys.stdin.read(), count=1, flags=re.S))'
local_sha=$(python3 -c "$board" < dist/challenge/index.html | shasum -a 256 | cut -d' ' -f1)
live_sha=$(curl -s https://longevidence.org/challenge/ | python3 -c "$board" | shasum -a 256 | cut -d' ' -f1)
[ "$local_sha" = "$live_sha" ] && echo "Live index.html matches local ($local_sha)" || { echo "MISMATCH: live $live_sha local $local_sha"; exit 1; }

# GitHub carries exactly what is live.
sh deploy/publish-source.sh
