#!/bin/bash
set -euo pipefail
cd /opt/longevidence-challenge
set -a
source /etc/longevidence-challenge/knowledge
set +a
exec runuser -u lcapi -- kb/env/bin/python api/knowledge.py "$@"
