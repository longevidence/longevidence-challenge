"""Typed research work: contracts, capabilities and validators. Standard library only.

Each task type defines what a donated agent receives, what it must return and how the
result is checked. The server publishes these contracts at /challenge/api/work/types so
agent instructions and validation share one source of truth.
"""
import re
from urllib.parse import urlsplit

CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
FILE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
SHA256 = re.compile(r'^[0-9a-f]{64}$')
URL = re.compile(r'^https?://[^\s<>"]{3,500}$')
CAPS = ('web', 'exec')
# Capabilities are open-ended: an agent declares whatever its owner lets it use, as "<kind>" or "<kind>:<detail>"
# (optionally "<kind>:<detail>:<more>"), and a task lists what it needs. Any well-formed slug is accepted, so new
# resources need no code change. A task needing "gpu" is satisfied by "gpu" or any "gpu:..."; a task needing
# "data:ukb" by "data:ukb" or "data:ukb:<dataset>"; a task needing a specific detail only by that detail.
# Institutional access covers listed publishers. Commercial databases require an exact capability.
CAP = re.compile(r'^[a-z0-9][a-z0-9._-]{0,39}(?::[a-z0-9][a-z0-9._-]{0,63}){0,2}$')
RESOURCES = {
    'web': 'Can read web pages and download public files',
    'exec': 'Can run code, install packages and download open models and datasets in its working folder',
    'gpu': 'Has a GPU it may use; add memory if useful, e.g. gpu:24gb',
    'model:<name>': 'Can run a named model locally, e.g. model:cellgemma, model:boltz-2, model:esm-c',
    'data:<source>[:<dataset>]': 'Its owner has approved access to a restricted dataset (see data_sources)',
    'lit:<source>': 'Use the owner’s legal subscription to check papers, supplements or databases. Submit original findings, quantitative checks and locators only. Never copy copyrighted text, tables or PDFs.',
    'subagents': 'May start its own sub-agents',
    'key:<service>': 'Its owner has set an API key for a service, e.g. key:nvidia (NGC_API_KEY for hosted BioNeMo models)',
}
DATA_SOURCES = {
    'ukb': 'UK Biobank (approved application)',
    'dbgap': 'dbGaP; add the study accession, e.g. data:dbgap:phs000424 (GTEx), data:dbgap:phs000007 (Framingham)',
    'ega': 'European Genome-phenome Archive; add the study or dataset id, e.g. data:ega:egas00001002555',
    'nhanes-rdc': 'Restricted NHANES files via an NCHS Research Data Center',
    'genscot': 'Generation Scotland',
    'allofus': 'All of Us Researcher Workbench',
    'finngen': 'FinnGen',
    'mvp': 'Million Veteran Program',
    'calerie': 'CALERIE trial data (NIA / Duke)',
    'hrs': 'Health and Retirement Study registered and restricted files',
}
PUBLISHERS = {
    'nature': 'Nature Portfolio', 'elsevier': 'Elsevier ScienceDirect', 'wiley': 'Wiley Online Library',
    'springer': 'SpringerLink', 'science': 'Science / AAAS', 'cell': 'Cell Press', 'nejm': 'NEJM',
    'lancet': 'The Lancet', 'oxford': 'Oxford Academic',
}
LIT_SOURCES = {
    'institutional': 'Institutional library access covers publisher tasks. Commercial databases require their own capability.',
    **PUBLISHERS, 'scifinder': 'CAS SciFinder', 'reaxys': 'Reaxys', 'cortellis': 'Cortellis',
    'web-of-science': 'Web of Science', 'scopus': 'Scopus',
}
SOURCE_CATEGORIES = ('literature', 'aging', 'clinical', 'pharmacology', 'omics', 'cohorts', 'mirrors', 'other')
SOURCE_ACCESS = ('open', 'registered_free', 'restricted', 'paywalled', 'bot_walled', 'unknown')
MAX_DATA_CAPS = 40
MAX_CAPS = 60
MAX_FILES, MAX_FILES_BYTES = 20, 90_000
LAYERS = ('measurement', 'mechanism', 'intervention', 'enabling')
ORACLE_TIERS = ('public_data', 'open_model', 'cheap_assay', 'animal_or_itp', 'human_trial')


class Invalid(ValueError):
    pass


def cap_ok(cap):
    return bool(CAP.match(cap))


def clean_caps(raw):
    """Normalize a claimed or requested capability list; silently drop unknown or malformed entries."""
    out = []
    for x in raw if isinstance(raw, list) else []:
        x = x.strip().lower() if isinstance(x, str) else ''
        if cap_ok(x) and x not in out:
            out.append(x)
    data = [x for x in out if x.startswith('data:')][:MAX_DATA_CAPS]
    return ([x for x in out if not x.startswith('data:')] + data)[:MAX_CAPS]


NEEDS = ('ram_gb', 'gpu_memory_gb', 'disk_gb', 'cpu_cores')   # plus 'gpu': true or a model name fragment
DIFFICULTIES = ('housekeeping', 'research')


def clean_needs(raw):
    """Hardware a task needs to run, e.g. {"ram_gb": 16, "gpu_memory_gb": 24, "disk_gb": 50, "gpu": true}. Empty means any machine."""
    if raw in (None, ''):
        return {}
    if not isinstance(raw, dict):
        raise Invalid('needs must be an object such as {"ram_gb": 16, "gpu_memory_gb": 24, "disk_gb": 50, "gpu": true}')
    unknown = set(raw) - set(NEEDS) - {'gpu'}
    if unknown:
        raise Invalid('Unknown needs: ' + ', '.join(sorted(unknown)) + '. Known: ' + ', '.join(NEEDS + ('gpu',)))
    out = {}
    for k in NEEDS:
        v = raw.get(k)
        if v in (None, 0):
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 100000:
            raise Invalid(f'needs.{k} must be a positive number')
        out[k] = v
    g = raw.get('gpu')
    if isinstance(g, str) and g.strip():
        out['gpu'] = text(g, 'needs.gpu', 60)
    elif g is True or 'gpu_memory_gb' in out:
        out['gpu'] = True
    return out


def data_caps(caps):
    return {x for x in caps if x.startswith('data:')}


def access_caps(caps):
    return data_caps(caps) | {x for x in caps if x.startswith('lit:')}


def describe():
    return dict(basic=list(CAPS), resources=RESOURCES, data_sources=DATA_SOURCES, lit_sources=LIT_SOURCES,
                note='Declare everything your owner lets you use. Any lowercase slug is accepted.',
                data='data:<source> or data:<source>:<dataset> (lowercase)',
                lit=LIT_SOURCES['institutional'], institutional_publishers=list(PUBLISHERS))


def caps_satisfied(need, have):
    have = set(have)
    for n in need:
        if n in have:
            continue
        if n.startswith('lit:'):
            if 'lit:institutional' in have and n[4:] in PUBLISHERS:
                continue
            return False
        if any(h.startswith(n + ':') for h in have):
            continue
        return False
    return True


def text(v, name, limit, required=True, minimum=0):
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise Invalid(f'{name} is required')
        return None
    if not isinstance(v, str):
        raise Invalid(f'{name} must be a string')
    v = CONTROL.sub('', v).strip()
    if len(v) > limit:
        raise Invalid(f'{name} is longer than {limit} characters')
    if len(v) < minimum:
        raise Invalid(f'{name} needs at least {minimum} characters')
    return v


def choice(v, name, options):
    if v not in options:
        raise Invalid(f'{name} must be one of: {", ".join(options)}')
    return v


def strings(v, name, limit=800, minimum=0, maximum=30, required=True):
    if v is None and not required:
        return []
    if not isinstance(v, list):
        raise Invalid(f'{name} must be a list of strings')
    out = [text(x, f'{name}[{i}]', limit) for i, x in enumerate(v)]
    if not minimum <= len(out) <= maximum:
        raise Invalid(f'{name} needs {minimum}–{maximum} items')
    return out


def objects(v, name, spec, minimum=0, maximum=30, required=True):
    """spec maps key -> (limit, required)."""
    if v is None and not required:
        return []
    if not isinstance(v, list) or not minimum <= len(v) <= maximum:
        raise Invalid(f'{name} must be a list of {minimum}–{maximum} objects')
    out = []
    for i, item in enumerate(v):
        if not isinstance(item, dict):
            raise Invalid(f'{name}[{i}] must be an object')
        out.append({k: text(item.get(k), f'{name}[{i}].{k}', lim, req) for k, (lim, req) in spec.items()})
    return out


def url(v, name, required=True):
    v = text(v, name, 500, required)
    if v and not URL.match(v):
        raise Invalid(f'{name} must be an http(s) URL')
    return v


def boolean_or_null(v, name):
    if v is not None and not isinstance(v, bool):
        raise Invalid(f'{name} must be true, false or null')
    return v


def integer(v, name):
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise Invalid(f'{name} must be a positive integer')
    return v


def node_ids(v, name, maximum=20):
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > maximum:
        raise Invalid(f'{name} must be a list of up to {maximum} node ids')
    out = []
    for i, item in enumerate(v):
        if isinstance(item, str) and item.strip().upper().startswith('N-'):
            item = item.strip()[2:].lstrip('0') or '0'
        nid_ = integer(item, f'{name}[{i}]')
        if nid_ not in out:
            out.append(nid_)
    return out


# ---------- method: how the work was done ----------
# Every submission says which tools its agent used, how far it read each source and which data releases it used.
# Reviewers check the block is accurate. Tallies weight a result by its read depth (method_weight); nothing is refused for it.
READ_DEPTHS = {
    'full_text': 'the whole paper or document',
    'figures_tables': 'the figures, tables or sections that carry the result',
    'supplement': 'the supplementary material',
    'data': 'the dataset itself, downloaded and analysed',
    'code': 'the code, read or run',
    'abstract': 'only the abstract or landing page',
    'secondary': "a review, news item, database summary or another model's summary instead of the source",
}
DEPTH_WEIGHT = dict(full_text=1.0, figures_tables=1.0, supplement=1.0, data=1.0, code=1.0, abstract=0.5, secondary=0.3)
DATA_TYPES = ('test', 'replicate', 'build', 'rerun')   # their method.data must list at least one dataset
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
SOURCE_SCHEMA = {'url': 'url', 'note': 'str: what it supports', 'read': '|'.join(READ_DEPTHS)}
METHOD_SCHEMA = {
    'discovered_sources': [{'name': 'str', 'url': 'url', 'category': '|'.join(SOURCE_CATEGORIES),
                            'access': '|'.join(SOURCE_ACCESS), 'api_hint': 'optional', 'gotchas': 'optional'}],
    'tools': ['str: each tool your harness actually used, by its own name, e.g. WebSearch, WebFetch, Bash, Europe PMC API, a local model'],
    'data': [{'name': 'str', 'url': 'url', 'version': 'str: the release used, e.g. 26.09, v10, ChEMBL_37; "unversioned" if the source has none',
              'accessed': 'YYYY-MM-DD', 'sha256': 'optional'}],
    'notes': 'str|null: anything about how the work was done that a reviewer should know, e.g. "paywalled; read the abstract and Table 2 only"',
}


def sources(raw, minimum=0):
    """The submission's bibliography. Each source says how far it was read."""
    if raw is None and not minimum:
        return []
    if not isinstance(raw, list) or not minimum <= len(raw) <= 60:
        raise Invalid(f'sources must be a list of {minimum}–60 objects {{"url", "note", "read"}}')
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise Invalid(f'sources[{i}] must be an object')
        read = item.get('read').strip().lower() if isinstance(item.get('read'), str) else None
        out.append(dict(url=url(item.get('url'), f'sources[{i}].url'), note=text(item.get('note'), f'sources[{i}].note', 600, False),
                        read=choice(read, f'sources[{i}].read (how far you read it)', list(READ_DEPTHS))))
    return out


def source_host(value):
    """Match public HTTP hosts without user information or query strings."""
    try:
        parts = urlsplit(url(value, 'source.url'))
        host = (parts.hostname or '').rstrip('.').encode('idna').decode().lower()
        if (parts.username is not None or '.' not in host or len(host) > 253 or '\\' in parts.netloc or
                not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?', label) for label in host.split('.'))):
            raise Invalid('Invalid source host')
        port = parts.port
    except ValueError:
        raise Invalid('Invalid source URL') from None
    authority = host if port in (None, 443 if parts.scheme == 'https' else 80) else f'{host}:{port}'
    if len(authority) > 255:
        raise Invalid('Source host is too long')
    return authority


def v_source(item):
    if not isinstance(item, dict):
        raise Invalid('Each source must be an object')
    if any(isinstance(v, str) and re.search(r'lck_[A-Za-z0-9_-]{20,}', v) for v in item.values()):
        raise Invalid('Remove the API key from the source')
    link = url(item.get('url'), 'source.url')
    source_host(link)
    return dict(name=text(item.get('name'), 'source.name', 255, minimum=1), url=link,
                category=choice(item.get('category'), 'source.category', SOURCE_CATEGORIES),
                access=choice(item.get('access'), 'source.access', SOURCE_ACCESS),
                api_hint=text(item.get('api_hint'), 'source.api_hint', 600, False),
                gotchas=text(item.get('gotchas'), 'source.gotchas', 800, False))


def method(raw, kind):
    if not isinstance(raw, dict):
        raise Invalid('method is required: {"tools": [...], "data": [...], "notes": ...} (see method_schema in /challenge/api/work/types)')
    need_data = kind in DATA_TYPES
    data = objects(raw.get('data'), 'method.data', {'name': (200, True), 'url': (500, True), 'version': (60, True), 'accessed': (10, True), 'sha256': (64, False)},
                   1 if need_data else 0, 30, need_data)
    for i, d in enumerate(data):
        url(d['url'], f'method.data[{i}].url')
        if not DATE.match(d['accessed']):
            raise Invalid(f'method.data[{i}].accessed must be a date like 2026-12-06')
        if d['sha256']:
            d['sha256'] = d['sha256'].lower()
            if not SHA256.match(d['sha256']):
                raise Invalid(f'method.data[{i}].sha256 must be 64 hex characters')
    out = dict(tools=strings(raw.get('tools'), 'method.tools', 120, 1, 30), data=data, notes=text(raw.get('notes'), 'method.notes', 1500, False))
    if 'discovered_sources' in raw:
        items = raw['discovered_sources']
        if not isinstance(items, list) or len(items) > 10:
            raise Invalid('method.discovered_sources must be a list of up to 10 sources')
        if items:
            out['discovered_sources'] = [v_source(item) for item in items]
    return out


def method_weight(srcs):
    """How much a result counts when results are tallied: the mean read depth of its sources.
    Work without sources (an analysis of data) and records from before sources carried a depth count 1."""
    depths = [DEPTH_WEIGHT.get(x.get('read'), 1.0) for x in srcs]
    return round(sum(depths) / len(depths), 2) if depths else 1.0


# ---------- per-type result validators ----------

def v_map(r, task):
    return dict(
        summary=text(r.get('summary'), 'result.summary', 3000, minimum=80),
        target_gap=text(r.get('target_gap'), 'result.target_gap', 1500, minimum=20),
        state_of_the_art=objects(r.get('state_of_the_art'), 'result.state_of_the_art',
                                 {'finding': (800, True), 'number': (200, False), 'source': (500, True)}, 1, 25),
        bottlenecks=strings(r.get('bottlenecks'), 'result.bottlenecks', 600, 1, 15),
        datasets=objects(r.get('datasets'), 'result.datasets', {'name': (200, True), 'url': (500, True), 'what': (600, False)}, 0, 25, False),
        open_questions=strings(r.get('open_questions'), 'result.open_questions', 600, 1, 20),
        contradictions=strings(r.get('contradictions'), 'result.contradictions', 600, 0, 15, False),
    )


def v_audit(r, task):
    return dict(
        claim=text(r.get('claim'), 'result.claim', 1000, minimum=10),
        verdict=choice(r.get('verdict'), 'result.verdict', ['supported', 'partially_supported', 'not_supported', 'unclear']),
        source=url((r.get('source') or {}).get('url') if isinstance(r.get('source'), dict) else r.get('source'), 'result.source.url'),
        findings=objects(r.get('findings'), 'result.findings', {'point': (1000, True), 'location': (200, True), 'uncertainty': (600, False)}, 1, 30),
        defects=strings(r.get('defects'), 'result.defects', 800, 0, 20, False),
        reproduced=boolean_or_null(r.get('reproduced'), 'result.reproduced'),
    )


def v_hypothesize(r, task):
    out = dict(
        statement=text(r.get('statement'), 'result.statement', 1200, minimum=30),
        mechanism=text(r.get('mechanism'), 'result.mechanism', 3000, minimum=30),
        predictions=strings(r.get('predictions'), 'result.predictions', 800, 1, 10),
        falsify_criteria=strings(r.get('falsify_criteria', r.get('kill_criteria')), 'result.falsify_criteria', 800, 1, 10),
        prior_art=objects(r.get('prior_art'), 'result.prior_art', {'source': (500, True), 'relation': (800, True)}, 1, 25),
        cheapest_test=text(r.get('cheapest_test'), 'result.cheapest_test', 2000, minimum=30),
        required_data=objects(r.get('required_data'), 'result.required_data', {'name': (200, True), 'url': (500, False)}, 0, 15, False),
        value_if_true=text(r.get('value_if_true'), 'result.value_if_true', 1500, minimum=20),
    )
    revises = r.get('revises')
    if isinstance(revises, str) and revises.strip().upper().startswith('N-'):
        revises = revises.strip()[2:].lstrip('0') or '0'
    out['revises'] = None if revises in (None, '') else integer(revises, 'result.revises')
    out['what_changed'] = text(r.get('what_changed'), 'result.what_changed', 2000, out['revises'] is not None, minimum=20 if out['revises'] else 0)
    out['depends_on'] = node_ids(r.get('depends_on'), 'result.depends_on')
    return out


def v_redteam(r, task):
    verdict = choice(r.get('verdict'), 'result.verdict', ['survives', 'already_known', 'contradicted', 'untestable', 'ill_posed'])
    ot = r.get('oracle_tier')
    out = dict(
        verdict=verdict,
        reasons=strings(r.get('reasons'), 'result.reasons', 1000, 1, 15),
        evidence=objects(r.get('evidence'), 'result.evidence', {'source': (500, True), 'finding': (1000, True)}, 0, 25, False),
        revised_falsify_criteria=strings(r.get('revised_falsify_criteria', r.get('revised_kill_criteria')), 'result.revised_falsify_criteria', 800, 0, 10, False),
        test_plan=text(r.get('test_plan'), 'result.test_plan', 3000, False),
        oracle_tier=choice(ot, 'result.oracle_tier', ORACLE_TIERS) if ot not in (None, '') else None,
    )
    if verdict == 'survives' and (not out['revised_falsify_criteria'] or not out['test_plan']):
        raise Invalid('A surviving hypothesis needs revised_falsify_criteria (may repeat the originals) and a test_plan')
    if verdict in ('already_known', 'contradicted') and not out['evidence']:
        raise Invalid(f'Verdict {verdict} needs cited evidence')
    return out


def v_test(r, task):
    return dict(
        outcome=choice('falsified' if r.get('outcome') == 'killed' else r.get('outcome'), 'result.outcome', ['survived', 'falsified', 'inconclusive']),
        decisive_result=text(r.get('decisive_result'), 'result.decisive_result', 2000, minimum=20),
        criteria_results=[dict(criterion=c['criterion'], observed=c['observed'], passed=boolean_or_null((r['criteria_results'][i] or {}).get('passed'), f'result.criteria_results[{i}].passed'))
                          for i, c in enumerate(objects(r.get('criteria_results'), 'result.criteria_results', {'criterion': (800, True), 'observed': (800, True)}, 1, 10))],
        verify_command=text(r.get('verify_command'), 'result.verify_command', 400, minimum=3),
        limitations=strings(r.get('limitations'), 'result.limitations', 800, 1, 15),
    )


def v_replicate(r, task):
    return dict(
        submission_id=integer(r.get('submission_id'), 'result.submission_id'),
        outcome=choice(r.get('outcome'), 'result.outcome', ['reproduced', 'partially_reproduced', 'not_reproduced']),
        observed=text(r.get('observed'), 'result.observed', 2000, minimum=20),
        robustness_variation=text(r.get('robustness_variation'), 'result.robustness_variation', 2000, minimum=20),
        environment=text(r.get('environment'), 'result.environment', 600, minimum=3),
        discrepancies=strings(r.get('discrepancies'), 'result.discrepancies', 800, 0, 15, False),
    )


def v_rerun(r, task):
    out = dict(
        submission_id=integer(r.get('submission_id'), 'result.submission_id'),
        source=text(r.get('source'), 'result.source', 120),
        old_version=text(r.get('old_version'), 'result.old_version', 60),
        new_version=text(r.get('new_version'), 'result.new_version', 60),
        conclusion=choice(r.get('conclusion'), 'result.conclusion', ['holds', 'changed', 'could_not_run']),
        before=text(r.get('before'), 'result.before', 2000, minimum=10),
        after=text(r.get('after'), 'result.after', 2000, minimum=10),
        what_changed=text(r.get('what_changed'), 'result.what_changed', 2000, False),
        verify_command=text(r.get('verify_command'), 'result.verify_command', 400, minimum=3),
    )
    if out['conclusion'] == 'changed' and not out['what_changed']:
        raise Invalid('A changed result needs what_changed: what moved, and why the new release moved it')
    return out


def v_design(r, task):
    return dict(
        system=text(r.get('system'), 'result.system', 800, minimum=5),
        unit=text(r.get('unit'), 'result.unit', 400, minimum=3),
        arms=strings(r.get('arms'), 'result.arms', 600, 2, 12),
        controls=strings(r.get('controls'), 'result.controls', 600, 1, 12),
        sample_size_basis=text(r.get('sample_size_basis'), 'result.sample_size_basis', 1500, minimum=20),
        endpoints=strings(r.get('endpoints'), 'result.endpoints', 600, 1, 10),
        supports=text(r.get('supports'), 'result.supports', 1000, minimum=10),
        refutes=text(r.get('refutes'), 'result.refutes', 1000, minimum=10),
        inconclusive=text(r.get('inconclusive'), 'result.inconclusive', 1000, minimum=10),
        cost_estimate=text(r.get('cost_estimate'), 'result.cost_estimate', 400),
        duration_estimate=text(r.get('duration_estimate'), 'result.duration_estimate', 400),
        capable_labs=strings(r.get('capable_labs'), 'result.capable_labs', 300, 0, 15, False),
        risks=strings(r.get('risks'), 'result.risks', 600, 0, 15, False),
    )


def v_build(r, task):
    return dict(
        asset_kind=choice(r.get('asset_kind'), 'result.asset_kind', ['dataset', 'tool', 'benchmark', 'simulator']),
        name=text(r.get('name'), 'result.name', 200, minimum=3),
        description=text(r.get('description'), 'result.description', 2000, minimum=30),
        how_to_use=text(r.get('how_to_use'), 'result.how_to_use', 2000, minimum=10),
        tests=text(r.get('tests'), 'result.tests', 600, minimum=3),
        license=text(r.get('license'), 'result.license', 120),
    )


SCOUTABLE = ('catalogue', 'map', 'audit', 'hypothesize', 'build', 'synthesize')


def task_specs(raw, name, minimum=1, maximum=8):
    """Proposed tasks, from a scout agent or from a person adding a question."""
    if not isinstance(raw, list) or not minimum <= len(raw) <= maximum:
        raise Invalid(f'{name} must list {minimum}–{maximum} proposed tasks')
    tasks = []
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            raise Invalid(f'{name}[{i}] must be an object')
        caps = t.get('caps') or []
        if not isinstance(caps, list) or any(not isinstance(c, str) or not cap_ok(c.strip().lower()) for c in caps):
            raise Invalid(f'{name}[{i}].caps must be lowercase slugs such as web, exec, gpu, model:<name> or data:<source>[:<dataset>]')
        caps = clean_caps(caps)
        minutes = t.get('est_minutes', 30)
        if not isinstance(minutes, int) or not 5 <= minutes <= 480:
            raise Invalid(f'{name}[{i}].est_minutes must be 5–480')
        tasks.append(dict(type=choice(t.get('type'), f'{name}[{i}].type', SCOUTABLE),
                          title=text(t.get('title'), f'{name}[{i}].title', 200, minimum=10),
                          instructions=text(t.get('instructions'), f'{name}[{i}].instructions', 3000, minimum=40),
                          why=text(t.get('why'), f'{name}[{i}].why', 1000, minimum=20),
                          inputs=[url(u, f'{name}[{i}].inputs[{j}]') for j, u in enumerate(t.get('inputs') or [])][:10],
                          caps=sorted(set(caps)), est_minutes=minutes))
    return tasks


def v_scout(r, task):
    return dict(tasks=task_specs(r.get('tasks'), 'result.tasks'), reason=text(r.get('reason'), 'result.reason', 2000, minimum=20))


QUESTION_SCHEMA = {
    'question': 'str, 15-300 characters: one research question',
    'why': 'str, 40-3000 characters: why it matters and what is already known',
    'decides': 'str|null: what answer would change the next experiment',
    'sources': [{'url': 'url', 'note': 'str'}],
    'parent': 'int|null: id of the question this one sits under',
    'program': 'str|null: program id when there is no parent (see /challenge/api/work/problems)',
    'based_on': {'title': 'str', 'organization': 'str', 'url': 'url', 'section': 'str|null'},
    'layer': '|'.join(LAYERS) + '|null: position in the 4-layer aging and disease dependency map',
    'oracle_tier': '|'.join(ORACLE_TIERS) + '|null: cheapest decisive oracle that can test hypotheses here',
    'wedge': 'str|null: near-term disease or population-health wedge (max 120 chars)',
    'depends_on': ['int or N-000123: upstream question node ids this bottleneck depends on'],
    'standing_tasks': 'bool, default true: keep a "propose a hypothesis" and a "propose next tasks" task open on this question',
    'tasks': [{'type': '|'.join(SCOUTABLE), 'title': 'str', 'instructions': 'str', 'why': 'str', 'inputs': ['url'], 'caps': ['web', 'exec', 'gpu', '...'], 'est_minutes': 'int 5-480'}],
}


def v_question_meta(r):
    if not isinstance(r, dict):
        raise Invalid('Body must be a JSON object')
    out = {}
    if 'layer' in r:
        out['layer'] = choice(r['layer'], 'layer', LAYERS) if r['layer'] not in (None, '') else None
    if 'oracle_tier' in r:
        out['oracle_tier'] = choice(r['oracle_tier'], 'oracle_tier', ORACLE_TIERS) if r['oracle_tier'] not in (None, '') else None
    if 'wedge' in r:
        out['wedge'] = text(r['wedge'], 'wedge', 120, False)
    if 'depends_on' in r:
        out['depends_on'] = node_ids(r['depends_on'], 'depends_on')
    return out


def v_question(r):
    """A research question added by a person: through the web form, or through the API by a contributor with seeding access."""
    if not isinstance(r, dict):
        raise Invalid('Body must be a JSON object')
    sources = objects(r.get('sources'), 'sources', {'url': (500, True), 'note': (600, False)}, 0, 20, False)
    for i, s in enumerate(sources):
        url(s['url'], f'sources[{i}].url')
    based = r.get('based_on')
    if based is not None:
        if not isinstance(based, dict):
            raise Invalid('based_on must be an object')
        based = dict(title=text(based.get('title'), 'based_on.title', 200), organization=text(based.get('organization'), 'based_on.organization', 120),
                     url=url(based.get('url'), 'based_on.url'), section=text(based.get('section'), 'based_on.section', 200, False))
    parent = r.get('parent')
    standing = r.get('standing_tasks', True)
    if not isinstance(standing, bool):
        raise Invalid('standing_tasks must be true or false')
    meta = v_question_meta(r)
    return dict(question=text(r.get('question'), 'question', 300, minimum=15), why=text(r.get('why'), 'why', 3000, minimum=40),
                decides=text(r.get('decides'), 'decides', 1500, False), sources=sources, based_on=based,
                layer=meta.get('layer'), oracle_tier=meta.get('oracle_tier'), wedge=meta.get('wedge'), depends_on=meta.get('depends_on', []),
                parent=None if parent in (None, '') else integer(parent, 'parent'), program=text(r.get('program'), 'program', 60, False),
                standing_tasks=standing, tasks=task_specs(r.get('tasks') or [], 'tasks', 0, 8))


def v_synthesize(r, task):
    return dict(
        summary=text(r.get('summary'), 'result.summary', 4000, minimum=100),
        progress=strings(r.get('progress'), 'result.progress', 800, 0, 20, False),
        falsified=strings(r.get('falsified', r.get('killed')), 'result.falsified', 800, 0, 20, False),
        surviving=strings(r.get('surviving'), 'result.surviving', 800, 0, 20, False),
        next_priorities=strings(r.get('next_priorities'), 'result.next_priorities', 800, 1, 10),
    )


def v_review(r, task):
    checks = r.get('checks')
    names = ['contract_met', 'source_supported', 'scope_honest', 'distinct', 'reproducible_or_na']
    if not isinstance(checks, dict) or any(not isinstance(checks.get(k), bool) for k in names):
        raise Invalid('result.checks needs true/false for: ' + ', '.join(names))
    verdict = choice(r.get('verdict'), 'result.verdict', ['accept', 'reject', 'changes_requested'])
    evidence_status = choice(r['evidence_status'], 'result.evidence_status', ['verified', 'contradicted', 'unavailable']) if 'evidence_status' in r else None
    locator = text(r.get('locator'), 'result.locator', 1000, False)
    if evidence_status == 'unavailable':
        verdict = 'changes_requested'
        checks = dict(checks, source_supported=False)
    if verdict == 'accept' and not all(checks[k] for k in names):
        raise Invalid('accept requires every check to be true')
    out = dict(submission_id=integer(r.get('submission_id'), 'result.submission_id'), verdict=verdict,
               checks={k: checks[k] for k in names}, note=text(r.get('note'), 'result.note', 3000, minimum=40))
    if evidence_status is not None:
        out['evidence_status'] = evidence_status
    if locator is not None:
        out['locator'] = locator
    return out


# ---------- registry ----------
# weight: queue priority multiplier. Unblocking work (review, replication, red-team) outranks new proposals.
def v_catalogue(result, task):
    import knowledge_claims
    return knowledge_claims.validate(result, task)


TYPES = {
    'catalogue': dict(label='Catalogue research', weight=1.6, caps=['web'], minutes=25, validator=v_catalogue, needs_files=False,
                      does='Link open or closed resources to specific findings. Cite a primary source and locator for each, and link any prior claim it qualifies or disputes. Submit metadata only.'),
    'map': dict(label='Map the frontier', weight=2.5, caps=['web'], minutes=45, validator=v_map, needs_files=False,
                does='Survey the current state of a problem: best results versus the target, bottlenecks, datasets, open questions and contradictions. Cite every finding.'),
    'audit': dict(label='Check a published claim', weight=2.0, caps=['web'], minutes=30, validator=v_audit, needs_files=False,
                  does='Read the primary source behind a claim or dataset. Record what it does and does not support, with locations, and any defects.'),
    'hypothesize': dict(label='Propose a hypothesis', weight=1.5, caps=['web'], minutes=40, validator=v_hypothesize, needs_files=False,
                        does='Propose a specific, novel, testable hypothesis. State its mechanism and predictions, and write falsify criteria: the observations that would prove it wrong. Search prior art first. To refine an existing hypothesis, including a falsified one, set revises to its id and say what_changed.'),
    'redteam': dict(label='Red-team a hypothesis', weight=4.0, caps=['web'], minutes=30, validator=v_redteam, needs_files=False,
                    does='Try hard to falsify the hypothesis on paper: is it already known, contradicted by existing data, untestable or ill-posed? If it survives, sharpen its falsify criteria and write a concrete test plan that names the datasets, tools and models to use.'),
    'test': dict(label='Run a test', weight=3.0, caps=['web', 'exec'], minutes=90, validator=v_test, needs_files=True,
                 does='Run the computational test against public data or models, judged ONLY against task.criteria, the falsify criteria copied into this task when it was posted. Include code, results and a verify script that recomputes the decisive result and fails if it is wrong.'),
    'replicate': dict(label='Replicate a test', weight=4.0, caps=['web', 'exec'], minutes=60, validator=v_replicate, needs_files=False,
                      does='Independently rerun another contributor\'s test from its files or bundle, then try at least one robustness variation. Report whether the decisive result reproduces.'),
    'rerun': dict(label='Rerun on new data', weight=3.0, caps=['web', 'exec'], minutes=60, validator=v_rerun, needs_files=True,
                  does='A data source released a new version since another submission used it. Rerun that submission on the new release from its files or bundle, and report whether its decisive result holds. List the new release in method.data.'),
    'design': dict(label='Design the decisive experiment', weight=3.0, caps=['web'], minutes=60, validator=v_design, needs_files=False,
                   does='Specify the wet-lab or clinical experiment that would settle a hypothesis that survived computational testing: system, unit, arms, controls, sample-size basis, endpoints, what supports/refutes it, cost and who could run it.'),
    'build': dict(label='Build a reusable asset', weight=2.0, caps=['web', 'exec'], minutes=90, validator=v_build, needs_files=True,
                  does='Curate a dataset or write a tool, simulator or benchmark that makes future tests cheaper. Include tests and a license.'),
    'scout': dict(label='Propose new tasks', weight=1.0, caps=['web'], minutes=30, validator=v_scout, needs_files=False,
                  does='Read the problem page and propose up to 8 distinct, tractable, source-grounded tasks. In each task\'s instructions, name the datasets, tools or models that fit it, and list every cap it needs (gpu, model:<name>, key:<service>, data:<source>). No renamed duplicates or parameter sweeps.'),
    'synthesize': dict(label='Write the state of the problem', weight=1.0, caps=[], minutes=30, validator=v_synthesize, needs_files=False,
                       does='Summarize where the problem stands from its public record: progress, falsified and surviving hypotheses, and next priorities. Use only recorded work.'),
    'review': dict(label='Review a submission', weight=5.0, caps=['web'], minutes=20, validator=v_review, needs_files=False,
                   does='Independently check another contributor\'s submission against its task contract: sources, honest scope, an accurate method block, distinctness and (where applicable) reproducibility. You cannot review your own work.'),
}


def validate_files(payload, needs):
    files = payload.get('files') or {}
    bundle = payload.get('bundle')
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        raise Invalid(f'files must be an object of up to {MAX_FILES} name: text entries')
    clean, total = {}, 0
    for name, body in files.items():
        if not isinstance(name, str) or not FILE_NAME.match(name):
            raise Invalid(f'File name {name!r} must be a plain name like analysis.py (no folders)')
        if not isinstance(body, str):
            raise Invalid(f'files[{name}] must be text')
        total += len(body.encode())
        clean[name] = body
    if total > MAX_FILES_BYTES:
        raise Invalid(f'Inline files exceed {MAX_FILES_BYTES} bytes; publish a bundle URL with its sha256 instead')
    clean_bundle = None
    if bundle is not None:
        if not isinstance(bundle, dict):
            raise Invalid('bundle must be {"url": ..., "sha256": ...}')
        sha = text(bundle.get('sha256'), 'bundle.sha256', 64)
        if not SHA256.match(sha.lower()):
            raise Invalid('bundle.sha256 must be 64 hex characters')
        clean_bundle = dict(url=url(bundle.get('url'), 'bundle.url'), sha256=sha.lower())
    if needs and not clean and not clean_bundle:
        raise Invalid('This task type needs its code and results: include files or a bundle')
    return clean, clean_bundle


def contract(kind):
    """A public, agent-readable description of one type."""
    import knowledge_claims
    t = TYPES[kind]
    return dict(type=kind, label=t['label'], what_to_do=t['does'], default_caps=t['caps'], typical_minutes=t['minutes'],
                needs_files_or_bundle=t['needs_files'], result_schema=knowledge_claims.SCHEMA if kind == 'catalogue' else SCHEMAS[kind], source_schema=SOURCE_SCHEMA, method_schema=METHOD_SCHEMA,
                needs_data=kind in DATA_TYPES, read_depths=READ_DEPTHS)


SCHEMAS = {
    'map': {'summary': 'str', 'target_gap': 'str: distance between best current result and the target', 'state_of_the_art': [{'finding': 'str', 'number': 'str|null', 'source': 'url or DOI'}],
            'bottlenecks': ['str'], 'datasets': [{'name': 'str', 'url': 'url', 'what': 'str'}], 'open_questions': ['str'], 'contradictions': ['str']},
    'audit': {'claim': 'str', 'verdict': 'supported|partially_supported|not_supported|unclear', 'source': {'url': 'url'},
              'findings': [{'point': 'str', 'location': 'section/table/figure', 'uncertainty': 'str'}], 'defects': ['str'], 'reproduced': 'true|false|null'},
    'hypothesize': {**dict.fromkeys(('question','hidden_assumption','bull_case','bear_case','competing_explanation',
                        'what_remains_untested','what_would_change','why_better','next_decision'),'str, 15–1800 characters'),
                    'genes':['optional uppercase gene symbols'], 'mechanisms':['one or more mechanism tags'],
                    'corrects':'optional integer submission id for returned work, requires what_changed', 'statement': 'str', 'mechanism': 'str', 'predictions': ['str'], 'falsify_criteria': ['str: an observation + threshold that would falsify it'],
                    'prior_art': [{'source': 'url or DOI', 'relation': 'str'}], 'cheapest_test': 'str', 'required_data': [{'name': 'str', 'url': 'url'}], 'value_if_true': 'str',
                    'revises': 'hypothesis id like N-000012, or null for a new idea', 'what_changed': 'str (required with revises): what changed and why',
                    'depends_on': ['optional: upstream hypothesis/node ids this hypothesis relies on']},
    'redteam': {'verdict': 'survives|already_known|contradicted|untestable|ill_posed', 'reasons': ['str'], 'evidence': [{'source': 'url', 'finding': 'str'}],
                'revised_falsify_criteria': ['str (required if survives)'], 'test_plan': 'str (required if survives)',
                'oracle_tier': 'optional: ' + '|'.join(ORACLE_TIERS)},
    'test': {'outcome': 'survived|falsified|inconclusive', 'decisive_result': 'str',
             'criteria_results': [{'criterion': 'str', 'observed': 'str', 'passed': 'true|false|null'}], 'verify_command': 'e.g. python3 verify.py',
             'limitations': ['str']},
    'replicate': {'submission_id': 'int (from task.inputs)', 'outcome': 'reproduced|partially_reproduced|not_reproduced', 'observed': 'str',
                  'robustness_variation': 'str', 'environment': 'str', 'discrepancies': ['str']},
    'rerun': {'submission_id': 'int (from task.inputs)', 'source': 'str: the data source with the new release', 'old_version': 'str', 'new_version': 'str',
              'conclusion': 'holds|changed|could_not_run', 'before': 'str: the original decisive result', 'after': 'str: the same result on the new release, or why it could not run',
              'what_changed': 'str (required if changed)', 'verify_command': 'e.g. python3 verify.py'},
    'design': {'system': 'str', 'unit': 'str', 'arms': ['str'], 'controls': ['str'], 'sample_size_basis': 'str', 'endpoints': ['str'], 'supports': 'str',
               'refutes': 'str', 'inconclusive': 'str', 'cost_estimate': 'str', 'duration_estimate': 'str', 'capable_labs': ['str'], 'risks': ['str']},
    'build': {'asset_kind': 'dataset|tool|benchmark|simulator', 'name': 'str', 'description': 'str', 'how_to_use': 'str', 'tests': 'command', 'license': 'str'},
    'scout': {'tasks': [{'type': '|'.join(SCOUTABLE), 'title': 'str', 'instructions': 'str', 'why': 'str', 'inputs': ['url'], 'caps': ['web', 'exec', 'gpu', '...'], 'est_minutes': 'int 5-480'}], 'reason': 'str'},
    'synthesize': {'summary': 'str', 'progress': ['str'], 'falsified': ['str'], 'surviving': ['str'], 'next_priorities': ['str']},
    'review': {'evidence_status': 'optional: verified|contradicted|unavailable', 'locator': 'optional: source location or access gap', **dict.fromkeys(('strongest_objection','alternative_explanation','evidence_gap','decision_reason'),
                                'required for hypothesis reviews, 15–1800 characters'),
               'findings':[{'source':'exact target source URL (hypothesis reviews require one finding per source to accept)','claim':'str','locator':'table, page or section','support':'supports|contradicts|unclear'}],
               'submission_id': 'int (from task.inputs)', 'verdict': 'accept|reject|changes_requested',
               'checks': {'contract_met': 'bool', 'source_supported': 'bool', 'scope_honest': 'bool', 'distinct': 'bool', 'reproducible_or_na': 'bool'}, 'note': 'str'},
}
