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
TAGS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content')
LABEL = re.compile(r'[a-z][a-z0-9_-]{0,39}')
EVENTS = {
    'commons_view': ('home', 'roadmap', 'map', 'questions', 'library', 'search', 'record'),
    'join_clicked': ('header', 'hero', 'steps'),
    'github_signup_clicked': (None,),
    'prompt_copied': ('run', 'any', 'keep'),  # 'keep' only from pages loaded before the single agent line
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
        if isinstance(value, str) and LABEL.fullmatch(value) and not value.startswith(('lck_', 'phx_', 'ghp_', 'phc_')):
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
                for folder in ('', 'about/', 'how/', 'process/', 'research/')
                for suffix in ('', 'index.html')}


def page_path(path, args):
    if path in STATIC_PAGES:
        return path.removesuffix('index.html')
    path = path.rstrip('/')
    if path == '/knowledge':
        if args.get('id'):
            return '/knowledge/record'
        if args.get('view') == 'roadmap':
            return '/knowledge/roadmap'
        if args.get('view') == 'map' or args.get('focus'):
            return '/knowledge/map'
        if args.get('q'):
            return '/knowledge/search'
        if args.get('kind') == 'question':
            return '/knowledge/questions'
        if args.get('view') == 'list' or args.get('kind'):
            return '/knowledge/library'
        return path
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
    if 'utm_source' not in tags:
        host = urllib.parse.urlsplit(headers.get('Referer', '')).hostname or ''
        source = 'other' if host else 'direct'
        for name, domains in [('x', ('t.co', 'twitter.com', 'x.com')), ('instagram', ('instagram.com',)),
                              ('telegram', ('telegram.org', 't.me')), ('direct', ('longevidence.org',))]:
            if any(host == d or host.endswith('.' + d) for d in domains):
                source = name
                break
        tags['utm_source'] = source
    return tags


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
        return
    url = urllib.parse.urlsplit(target)
    args = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
    path = page_path(url.path, args)
    if path:
        return capture('$pageview', source_tags(args, headers), path, ip, headers)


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


def visit(ip, headers, now):
    ua = headers.get('User-Agent', '')
    key = hmac.digest(_key, f'{ip}\0{ua}'.encode(), 'sha256')
    with _visit_lock:
        tick = time.monotonic()
        while _visits and next(iter(_visits.values()))[0] <= tick:
            _visits.popitem(last=False)
        previous = _visits.pop(key, None)
        if previous and previous[1] == now.date():
            visitor, session = previous[2:]
        else:
            visitor = str(uuid.uuid4())
            # UUIDv7 for Python versions before 3.14.
            raw = bytearray(uuid.uuid4().bytes)
            raw[:6] = int(now.timestamp() * 1000).to_bytes(6, 'big')
            raw[6] = 0x70 | (raw[6] & 15)
            session = str(uuid.UUID(bytes=bytes(raw)))
        if len(_visits) >= 8192:
            _visits.popitem(last=False)
        _visits[key] = (tick + 1800, now.date(), visitor, session)
        return visitor, session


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
    elif event == '$web_vitals' and isinstance(data.get('metrics'), dict):
        for name in ('LCP', 'CLS', 'INP', 'FCP', 'TTFB'):
            value = data['metrics'].get(name)
            if type(value) in (int, float) and 0 <= value <= 1800000:
                props[f'$web_vitals_{name}_value'] = value
    if not props:
        return False
    with _view_lock:
        row = _views.get(token)
        if not row or row[0] <= time.monotonic() or event in row[3]:
            return False
        _, visitor, original, sent = row
        sent.add(event)
        if len(sent) == 2:
            del _views[token]
    return enqueue(event, visitor, {**original, **props})


def capture(event, props, path='/challenge/', ip=None, headers=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    if event == '$pageview':
        visitor, session = visit(ip, headers, now)
        props = {**props, '$session_id': session, 'lc_collection': 'navigation_v2'}
    else:
        visitor = str(uuid.uuid4())
    props = {
        '$process_person_profile': False, '$geoip_disable': True,
        '$current_url': ORIGINS[0] + path, '$host': 'longevidence.org',
        '$pathname': path, **props,
    }
    if enqueue(event, visitor, props, now) and event == '$pageview':
        token = uuid.uuid4().hex
        with _view_lock:
            tick = time.monotonic()
            while _views and (len(_views) >= 8192 or next(iter(_views.values()))[0] <= tick):
                _views.popitem(last=False)
            _views[token] = (tick + 1800, visitor, props, set())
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
