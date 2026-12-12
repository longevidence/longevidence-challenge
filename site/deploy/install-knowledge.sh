#!/bin/bash
# Run as root on the Ubuntu 24.04 Challenge host after installing the API and lcapi user.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get install -y --no-install-recommends postgresql-16 postgresql-16-pgvector python3-psycopg python3-yaml
port=5546
if ! test -f /etc/postgresql/16/longevidence/postgresql.conf; then
    pg_createcluster 16 longevidence --port "$port" -- --auth-local=peer --auth-host=scram-sha-256
fi
pg_conftool 16 longevidence set listen_addresses ""
pg_conftool 16 longevidence set max_connections 40
systemctl enable --now postgresql@16-longevidence
pg=(runuser -u postgres -- psql -X -p "$port" -v ON_ERROR_STOP=1)
"${pg[@]}" <<'SQL'
SELECT 'CREATE ROLE lcapi LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='lcapi') \gexec
SELECT 'CREATE DATABASE longevidence OWNER lcapi' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='longevidence') \gexec
REVOKE ALL ON DATABASE longevidence FROM public;
\connect longevidence
CREATE EXTENSION IF NOT EXISTS vector;
SHOW listen_addresses;
SQL

cd /opt/longevidence-challenge
mkdir -p kb
# Only inference is needed. No model repository Python code runs.
if ! test -x kb/env/bin/python; then
    uv venv --no-config --python /usr/bin/python3 --system-site-packages kb/env
fi
uv pip install --no-config --python kb/env/bin/python --no-deps numpy==2.2.6 tokenizers==0.21.4 onnxruntime==1.22.1
cd kb
model=https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9
for file in tokenizer.json onnx/model_quantized.onnx; do
    test -f "${file##*/}" || curl -fsSL --retry 2 "$model/$file" -o "${file##*/}"
done
sha256sum -c <<'HASH'
afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1  model_quantized.onnx
da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0  tokenizer.json
HASH
