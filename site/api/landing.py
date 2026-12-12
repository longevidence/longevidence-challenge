"""Campaign totals without visitor or account identifiers."""
import collections
import datetime
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.request
import uuid

ORIGINS = ('https://longevidence.org', 'https://www.longevidence.org')
TOKEN = os.environ.get('LC_POSTHOG_PROJECT_TOKEN')
ENDPOINT = 'https://us.i.posthog.com/i/v0/e/'
TAGS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content')
LABEL = re.compile(r'[a-z][a-z0-9_-]{0,39}')
EVENTS = {
    '$pageview': (None,),
    'join_clicked': ('header', 'hero', 'steps'),
    'github_signup_clicked': (None,),
    'prompt_copied': ('run', 'any', 'keep'),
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


def properties(data):
    """Build fresh properties from a small allowlist, never forward a browser payload."""
    if not isinstance(data, dict):
        return None
    event, choice = data.get('event'), data.get('choice')
    if not isinstance(event, str) or event not in EVENTS or choice not in EVENTS[event]:
        return None
    props = campaign(data)
    props.setdefault('utm_source', 'direct')
    if event == 'join_clicked':
        props['placement'] = choice
    if event == 'prompt_copied':
        props['mode'] = choice
    return props


def capture(event, props):
    # PostHog requires a distinct_id. A fresh value for each event cannot
    # connect two actions by the same person. Reports use total event counts.
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        'api_key': TOKEN, 'event': event, 'distinct_id': str(uuid.uuid4()),
        'timestamp': now.isoformat(),
        'properties': {
            '$process_person_profile': False, '$geoip_disable': True,
            '$current_url': 'https://longevidence.org/challenge/', '$host': 'longevidence.org',
            '$pathname': '/challenge/', **props,
        },
    }
    if event == '$pageview':
        # PostHog Web Analytics counts sessions. One per page load, never
        # shared with another event or stored on the visitor's device.
        # Python 3.12 lacks uuid7(). Keep UUIDv4's random bits and RFC variant,
        # replacing the first 48 bits with the event time and the version with 7.
        session = bytearray(uuid.uuid4().bytes)
        session[:6] = int(now.timestamp() * 1000).to_bytes(6, 'big')
        session[6] = 0x70 | (session[6] & 0x0f)
        payload['properties']['$session_id'] = str(uuid.UUID(bytes=bytes(session)))
    try:
        pending.put_nowait(payload)
    except queue.Full:
        print('PostHog queue full, event dropped', file=sys.stderr)


def send(payload):
    request = urllib.request.Request(ENDPOINT, json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=4) as response:
        return json.load(response).get('status') in (1, 'Ok')


def deliver():
    # Keep upstream latency and failures out of both page requests and OAuth.
    first = True
    while True:
        payload = pending.get()
        try:
            if not send(payload):
                print('PostHog rejected event', file=sys.stderr)
            elif first:
                print('PostHog accepted first event', payload['event'], file=sys.stderr)
                first = False
        except Exception as exc:
            print('PostHog capture failed', type(exc).__name__, getattr(exc, 'code', ''), file=sys.stderr)
        finally:
            pending.task_done()


def start(base):
    if enabled(base, {}):
        threading.Thread(target=deliver, daemon=True).start()
