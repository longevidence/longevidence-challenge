"""Page and campaign totals with short-lived anonymous visit IDs."""
import collections
import datetime
import hmac
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

ORIGINS = ('https://longevidence.org', 'https://www.longevidence.org')
TOKEN = os.environ.get('LC_POSTHOG_PROJECT_TOKEN')
ENDPOINT = 'https://us.i.posthog.com/i/v0/e/'
TAGS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id')
LABEL = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
EVENTS = {
    'commons_view': ('tree', 'questions', 'graph', 'network', 'library', 'search', 'record'),
    'join_clicked': ('header', 'hero', 'steps'),
    'github_signup_clicked': (None,),
    'prompt_copied': ('run', 'any', 'muse', 'keep'),  # 'keep' only from pages loaded before the single agent line
}
pending = queue.Queue(maxsize=512)


def enabled(base, headers):
    return (TOKEN and base in ORIGINS and headers.get('DNT') != '1'
            and headers.get('Sec-GPC') != '1')


def campaign(data):
    """Only public link labels. Ignore click IDs, raw URLs and arbitrary properties."""
    tags = {}
    for key in TAGS:
        value = data.get(key)
        if isinstance(value, str) and LABEL.fullmatch(value) and not value.lower().startswith(('lck_', 'phx_', 'ghp_', 'phc_')):
            tags[key] = value
    return tags


def from_query(query):
    return campaign({key: values[0] for key, values in query.items() if values})


# The OAuth state already exists for CSRF protection. Keep labels on the server
# for this one redirect only. They never enter the cookie, GitHub or the account.
_signins = collections.OrderedDict()
_lock = threading.Lock()


def remember(state, tags):
    if not tags:
        return
    with _lock:
        now = time.monotonic()
        while _signins and (len(_signins) >= 4096 or next(iter(_signins.values()))[0] <= now):
            _signins.popitem(last=False)
        _signins[state] = (now + 600, tags)


def finish(state):
    with _lock:
        expires, tags = _signins.pop(state, (0, None))
        return tags if expires > time.monotonic() else None


# Only these directories are static documents. Never resolve a free-form URL as a file.
STATIC_PAGES = {f'/challenge/{folder}{suffix}': folder + 'index.html'
                for folder in ('', 'about/', 'how/', 'muse/', 'process/', 'research/')
                for suffix in ('', 'index.html')}


def page_path(path, args):
    if path in STATIC_PAGES:
        return path.removesuffix('index.html')
    path = path.rstrip('/')
    if path == '/science' or path.startswith('/science/'):
        if path.startswith('/science/missions/'):
            return '/science/missions'
        if path != '/science':
            return '/science/record'
        view = args.get('view')
        if args.get('q'):
            return '/science/search'
        if view == 'list' or args.get('kind'):
            return '/science/library'
        if view == 'questions':
            return '/science/questions'
        if view == 'tree':
            return '/science/tree'
        return '/science/graph'
    if path.startswith('/challenge/invite/'):
        return '/challenge/invite'
    if path.startswith(('/challenge/admin', '/challenge/auth/','/challenge/api/')):
        return None
    return path if path.startswith('/challenge/') else None


def source_tags(args, headers):
    tags = campaign({k: v.strip().lower().replace(' ', '-') for k, v in args.items() if k in TAGS})
    code = args.get('s', '').lower()
    if 'utm_source' not in tags and re.fullmatch(r'[xit][0-9]{0,4}', code):
        tags['utm_source'] = {'x': 'x', 'i': 'instagram', 't': 'telegram'}[code[0]]
        if len(code) > 1:
            tags.setdefault('utm_content', code)
    try:
        ref = urllib.parse.urlsplit(headers.get('Referer', ''))
        host = ref.hostname or ''
        if (ref.scheme in ('http', 'https') and len(host) <= 253
                and re.fullmatch(r'(?:[a-z0-9-]+[.])+[a-z]{2,63}', host)
                and host != 'longevidence.org' and not host.endswith('.longevidence.org')):
            tags.update({'$referrer': f'{ref.scheme}://{host}/', '$referring_domain': host})
    except ValueError:
        pass
    return tags


try:
    import maxminddb
    _geo = maxminddb.open_database('/var/lib/lc-city.mmdb' if os.path.isfile('/var/lib/lc-city.mmdb') else '/var/lib/lc-country.mmdb')
except (ImportError, OSError, ValueError):
    _geo = None


def geography(ip):
    try:
        if _geo:
            row = _geo.get(ip) or {}
            country = row.get('country', {})
            region = (row.get('subdivisions') or [{}])[0]
            fields = {
                '$geoip_country_code': country.get('iso_code'),
                '$geoip_country_name': country.get('names', {}).get('en'),
                '$geoip_subdivision_1_name': region.get('names', {}).get('en'),
                '$geoip_city_name': row.get('city', {}).get('names', {}).get('en'),
            }
            return {key: value for key, value in fields.items() if value}
    except (ValueError, KeyError, TypeError):
        pass
    return {}


def document(base, target, headers, ip):
    if not enabled(base, headers):
        return
    dest = headers.get('Sec-Fetch-Dest')
    if dest != 'document' or headers.get('Sec-Fetch-Mode') != 'navigate':
        print('analytics.skipped non_navigation', file=sys.stderr)
        return
    if any('prefetch' in headers.get(k, '').lower() or 'prerender' in headers.get(k, '').lower()
           for k in ('Purpose', 'Sec-Purpose', 'X-Purpose')):
        return
    if re.search(r'headless|lighthouse|phantomjs|bot|spider|crawler|facebookexternalhit|whatsapp|preview|embedly|slurp|curl/|wget/',
                 headers.get('User-Agent', ''), re.I):
        print('analytics.skipped automation', file=sys.stderr)
        return
    url = urllib.parse.urlsplit(target)
    args = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
    path = page_path(url.path, args)
    if path:
        print('analytics.pending browser', file=sys.stderr)
        return capture('$pageview', source_tags(args, headers), path, ip, headers, confirm=True)



def properties(data):
    """Build fresh properties from a small allowlist, never forward a browser payload."""
    if not isinstance(data, dict):
        return None
    event, choice = data.get('event'), data.get('choice')
    if not isinstance(event, str) or event not in EVENTS or choice not in EVENTS[event]:
        return None
    if event == 'commons_view':
        return {'view': choice}
    props = campaign(data)
    props.setdefault('utm_source', 'direct')
    if event == 'join_clicked':
        props['placement'] = choice
    if event == 'prompt_copied':
        props['mode'] = choice
    return props


# Only the keyed digest lives in memory. Never export IP, UA or digest.
_visits = collections.OrderedDict()
_key = os.urandom(32)
_visit_lock = threading.Lock()


def visit(ip, headers, now, tags=None):
    ua = headers.get('User-Agent', '')
    key = hmac.digest(_key, f'{ip}\0{ua}'.encode(), 'sha256')
    with _visit_lock:
        tick = time.monotonic()
        while _visits and next(iter(_visits.values()))[0] <= tick:
            _visits.popitem(last=False)
        previous = _visits.pop(key, None)
        if previous and previous[1] == now.date():
            visitor, session, first = previous[2:]
        else:
            first = dict(tags or {})
            visitor = str(uuid.uuid4())
            # UUIDv7 for Python versions before 3.14.
            raw = bytearray(uuid.uuid4().bytes)
            raw[:6] = int(now.timestamp() * 1000).to_bytes(6, 'big')
            raw[6] = 0x70 | (raw[6] & 15)
            session = str(uuid.UUID(bytes=bytes(raw)))
        if len(_visits) >= 8192:
            _visits.popitem(last=False)
        _visits[key] = (tick + 1800, now.date(), visitor, session, first)
        return visitor, session, first


# Tokens are per document, expire with the idle window and never go to PostHog.
_views = collections.OrderedDict()
_view_lock = threading.Lock()


def followup(data):
    token = data.get('view')
    if not isinstance(token, str):
        return False
    event = data['event']
    props = {}
    if event == '$pageleave':
        seconds = data.get('duration')
        if type(seconds) in (int, float) and 0 <= seconds <= 1800:
            props['$prev_pageview_duration'] = seconds
        depth = data.get('depth')
        if (isinstance(depth, list) and len(depth) == 4 and
                all(type(n) is int and 0 <= n <= 100_000_000 for n in depth)):
            last, peak, viewport, height = depth
            if 0 < viewport <= height and last <= peak <= height - viewport:
                for name, offset in (('last', last), ('max', peak)):
                    for kind, pixels, total in (('scroll', offset, height - viewport),
                                                ('content', offset + viewport, height)):
                        key = f'$prev_pageview_{name}_{kind}'
                        props[key] = pixels
                        props[key + '_percentage'] = pixels / total if total > 1 else 1
    elif event == '$web_vitals' and isinstance(data.get('metrics'), dict):
        for name in ('LCP', 'CLS', 'INP', 'FCP', 'TTFB'):
            value = data['metrics'].get(name)
            if type(value) in (int, float) and 0 <= value <= 1800000:
                props[f'$web_vitals_{name}_value'] = value
    if not props and event != "$pageview":
        return False
    with _view_lock:
        row = _views.get(token)
        if not row or row[0] <= time.monotonic() or event in row[3]:
            return False
        _, visitor, original, sent, started = row
        if event == '$pageleave':
            props['$prev_pageview_pathname'] = original['$pathname']
        if '$pageview' not in sent:
            print('analytics.confirmed browser', file=sys.stderr)
            if not enqueue('$pageview', visitor, original, started):
                return False
            sent.add('$pageview')
            if event == '$pageview':
                return True
        sent.add(event)
        if len(sent) == 3:
            del _views[token]
    return enqueue(event, visitor, {**original, **props})


def muse_copy(data, props):
    """A copy on the Muse page keeps the source and visit of the page view it came from, when that is known."""
    token = data.get('view')
    with _view_lock:
        row = _views.get(token) if isinstance(token, str) else None
        row = row if row and row[0] > time.monotonic() else None
    if row:
        return enqueue('prompt_copied', row[1], {**row[2], 'mode': 'muse'})
    return capture('prompt_copied', props, '/challenge/muse/')


def capture(event, props, path='/challenge/', ip=None, headers=None, confirm=False):
    now = datetime.datetime.now(datetime.timezone.utc)
    if event == '$pageview':
        visitor, session, first = visit(ip, headers, now, {**props, 'lc_landing_page': path})
        props = {**geography(ip), **first, **props, 'lc_browser_confirmed': True}
        for key, value in first.items():
            if key != 'lc_landing_page':
                props['lc_entry_' + key.lstrip('$')] = value
        props = {**props, '$session_id': session, 'lc_collection': 'navigation_v2'}
    else:
        visitor = str(uuid.uuid4())
    props = {
        '$process_person_profile': False, '$geoip_disable': True,
        '$current_url': ORIGINS[0] + path, '$host': 'longevidence.org',
        '$pathname': path, **props,
    }
    if (confirm or enqueue(event, visitor, props, now)) and event == '$pageview':
        token = uuid.uuid4().hex
        with _view_lock:
            tick = time.monotonic()
            while _views and (len(_views) >= 8192 or next(iter(_views.values()))[0] <= tick):
                _views.popitem(last=False)
            _views[token] = (tick + 1800, visitor, props, set() if confirm else {'$pageview'}, now)
        return token


def enqueue(event, visitor, props, now=None):
    payload = {
        'api_key': TOKEN, 'event': event, 'distinct_id': visitor,
        'timestamp': (now or datetime.datetime.now(datetime.timezone.utc)).isoformat(),
        'properties': props,
    }
    try:
        pending.put_nowait(payload)
        return True
    except queue.Full:
        print('PostHog queue full, event dropped', file=sys.stderr)
        return False


def send(payload):
    request = urllib.request.Request(ENDPOINT, json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=4) as response:
        return json.load(response).get('status') in (1, 'Ok')


def deliver():
    # Keep upstream latency and failures out of both page requests and OAuth.
    while True:
        payload = pending.get()
        try:
            if not send(payload):
                print('PostHog rejected event', file=sys.stderr)
            else:
                print('PostHog accepted', payload['event'], payload['properties']['$pathname'], file=sys.stderr)
        except Exception as exc:
            print('PostHog capture failed', type(exc).__name__, getattr(exc, 'code', ''), file=sys.stderr)
        finally:
            pending.task_done()


def start(base):
    if enabled(base, {}):
        threading.Thread(target=deliver, daemon=True).start()
