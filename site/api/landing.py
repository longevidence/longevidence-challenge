"""Anonymous landing funnel. Only the server talks to PostHog."""
import datetime
import json
import os
import queue
import re
import sys
import threading
import urllib.request

ORIGINS = ('https://longevidence.org', 'https://www.longevidence.org')
TOKEN = os.environ.get('LC_POSTHOG_PROJECT_TOKEN')
ENDPOINT = 'https://us.i.posthog.com/i/v0/e/'
VISIT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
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


def properties(data):
    """Build fresh properties from a small allowlist, never forward a browser payload."""
    if not isinstance(data, dict):
        return None
    event, choice = data.get('event'), data.get('choice')
    if not isinstance(event, str) or event not in EVENTS or choice not in EVENTS[event]:
        return None
    if event == 'join_clicked':
        return {'placement': choice}
    if event == 'prompt_copied':
        return {'mode': choice}
    props = {}
    if event == '$pageview':
        for name in ('utm_source', 'utm_medium', 'utm_campaign'):
            value = data.get(name)
            if isinstance(value, str) and re.fullmatch(r'[\w .-]{1,80}', value) and not re.search(r'(?:lck|phx|ghp)_', value):
                props[name] = value
        domain = data.get('referrer')
        if isinstance(domain, str) and re.fullmatch(r'[a-z0-9.-]{1,253}', domain):
            props['$referring_domain'] = domain
            props['$referrer'] = 'https://' + domain + '/'
        if data.get('device') in ('Mobile', 'Tablet', 'Desktop'):
            props['$device_type'] = data['device']
    return props


def capture(visit, event, props):
    if not VISIT.fullmatch(visit or ''):
        return
    payload = {
        'api_key': TOKEN, 'event': event, 'distinct_id': visit,
        'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'properties': {
            '$session_id': visit, '$process_person_profile': False, '$geoip_disable': True,
            '$current_url': 'https://longevidence.org/challenge/', '$host': 'longevidence.org',
            '$pathname': '/challenge/', **props,
        },
    }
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
                print('PostHog accepted first event', file=sys.stderr)
                first = False
        except Exception as exc:
            print('PostHog capture failed', type(exc).__name__, getattr(exc, 'code', ''), file=sys.stderr)
        finally:
            pending.task_done()


def start(base):
    if enabled(base, {}):
        threading.Thread(target=deliver, daemon=True).start()
