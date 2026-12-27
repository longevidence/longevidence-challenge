"""Data release watcher. Standard library only.

Once a day the server asks each source below for its current release. A release not seen before is recorded with
engine.data_release, which queues a rerun of every accepted result that used an earlier one. Sources without an
endpoint are recorded by hand: python3 server.py data-release <source> <version> [--url <release notes>].
"""
import json
import sys
import threading
import time
import urllib.request

import engine

EVERY_SECONDS = 24 * 3600
UA = {'User-Agent': 'longevidence-challenge release watcher (+https://longevidence.org/challenge/)'}


def _get(url, body=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                 headers={**UA, 'Content-Type': 'application/json'} if body else UA)
    return urllib.request.urlopen(req, timeout=30)


def open_targets():
    v = json.load(_get('https://api.platform.opentargets.org/api/v4/graphql',
                       {'query': '{ meta { dataVersion { year month } } }'}))['data']['meta']['dataVersion']
    return f'{v["year"]}.{v["month"]}', 'https://platform-docs.opentargets.org/release-notes'


def chembl():
    return json.load(_get('https://www.ebi.ac.uk/chembl/api/data/status.json'))['chembl_db_version'], 'https://chembl.gitbook.io/chembl-interface-documentation/downloads'


def uniprot():
    with _get('https://rest.uniprot.org/uniprotkb/search?query=accession:P04637&size=1&fields=accession') as r:
        return r.headers['X-UniProt-Release'], 'https://www.uniprot.org/release-notes'


def ensembl():
    return str(json.load(_get('https://rest.ensembl.org/info/data?content-type=application/json'))['releases'][0]), 'https://www.ensembl.org/info/website/news.html'


def reactome():
    return _get('https://reactome.org/ContentService/data/database/version').read().decode().strip(), 'https://reactome.org/about/news'


SOURCES = {'Open Targets': open_targets, 'ChEMBL': chembl, 'UniProt': uniprot, 'Ensembl': ensembl, 'Reactome': reactome}


def check(db):
    """Fetch every source once and record new releases. Returns {source: version or error}."""
    seen = {}
    for name, fetch in SOURCES.items():
        try:
            version, notes = fetch()
        except Exception as e:   # one source being down must not stop the others
            seen[name] = f'error: {e!r}'
            continue
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            made = engine.data_release(c, name, version, notes, 'release-watcher')
        seen[name] = version + (f' (new; {len(made)} reruns queued)' if made else '')
    return seen


def start(db):
    def loop():
        while True:
            try:
                for name, v in check(db).items():
                    if 'new' in v or v.startswith('error'):
                        sys.stderr.write(f'release watcher: {name} {v}\n')
            except Exception as e:
                sys.stderr.write(f'release watcher failed: {e!r}\n')
            try:
                import atlas_sources
                atlas_sources.refresh(db)
            except Exception as e:
                sys.stderr.write(f'Citation refresh failed: {e!r}\n')
            time.sleep(EVERY_SECONDS)
    threading.Thread(target=loop, name='release-watcher', daemon=True).start()
