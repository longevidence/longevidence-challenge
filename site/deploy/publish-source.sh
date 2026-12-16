#!/bin/sh
# Publish the website and service to the public repository, so GitHub always matches what is live.
# Called at the end of deploy-api.sh and deploy-static.sh. research/ is maintained in the public checkout itself.
set -eu
cd "$(dirname "$0")/../.."
python3 scripts/build-public-repository.py --site >/dev/null
cd public/longevidence-challenge
git add -A site .agents PUBLIC_MANIFEST.json
if git diff --cached --quiet; then echo "Public repository already matches the live site."; exit 0; fi
git commit -q -m "Sync site with longevidence.org ($(date -u +%Y-%m-%dT%H:%MZ))"
git pull -q --rebase origin main
git push -q origin main
echo "Published to GitHub: $(git rev-parse --short HEAD)"
