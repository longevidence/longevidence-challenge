"""Flood protection: per-address token buckets and a cap on requests in flight, all in memory.

API reads use separate token buckets. Verified keys share an account budget.
  public_api  120/minute per IP, burst 30
  agent_api   600/minute per account, burst 100
  key_check   1200/minute per IP, burst 200 before credential lookup
Other requests use independent address buckets:
  read   GET pages and API         4/second sustained, bursts of 240
  write  POST claim/submit/forms   1/second sustained, bursts of 60
  auth   sign-in, invites, tokens  30/minute, bursts of 30 (a room of people behind one address can sign in together)
  upload checkpoint file chunks    20/second sustained, bursts of 600 (a 50 MB handoff folder uploads in under a minute)
Past the bucket: 429 with Retry-After. More than LC_MAX_INFLIGHT requests at once: 503 with Retry-After.
Override with LC_RATE_READ / LC_RATE_WRITE / LC_RATE_AUTH / LC_RATE_UPLOAD as "<per minute>/<burst>".

`traffic` keeps per-minute counts for the last hour (requests, limited, busy, claims with no matching task)
for the live dashboard. Nothing here is written to disk.
"""
import collections
import os
import threading
import time


def _spec(name, default):
    rate, _, burst = os.environ.get(name, default).partition('/')
    return float(rate), float(burst or rate)


TIERS = {'public_api': _spec('LC_RATE_PUBLIC_API', '120/30'),
         'agent_api': _spec('LC_RATE_AGENT_API', '600/100'),
         'key_check': _spec('LC_RATE_KEY_CHECK', '1200/200'),
         'read': _spec('LC_RATE_READ', '240/240'), 'write': _spec('LC_RATE_WRITE', '60/60'), 'auth': _spec('LC_RATE_AUTH', '30/30'),
         'upload': _spec('LC_RATE_UPLOAD', '1200/600')}
MAX_INFLIGHT = int(os.environ.get('LC_MAX_INFLIGHT', '64'))
MAX_KEYS = 50_000


class Buckets:
    def __init__(self, tiers=TIERS, clock=time.monotonic):
        self.tiers, self.clock = tiers, clock
        self.state = {}            # (tier, address) -> [tokens, last refill]
        self.lock = threading.Lock()
        self.swept = clock()

    def take(self, tier, address):
        """Spend one token. Returns 0 when allowed, else the seconds to wait."""
        per_min, burst = self.tiers.get(tier) or self.tiers['write']
        now = self.clock()
        with self.lock:
            if now - self.swept > 60 or len(self.state) > MAX_KEYS:
                self._sweep(now)
            tokens, last = self.state.get((tier, address), (burst, now))
            tokens = min(burst, tokens + (now - last) * per_min / 60)
            if tokens < 1:
                self.state[(tier, address)] = [tokens, now]
                return max(1, int((1 - tokens) * 60 / per_min + 0.999))
            self.state[(tier, address)] = [tokens - 1, now]
            return 0

    def _sweep(self, now):
        # A bucket that has had time to refill completely carries no state worth keeping.
        self.state = {k: v for k, v in self.state.items()
                      if v[0] + (now - v[1]) * self.tiers[k[0]][0] / 60 < self.tiers[k[0]][1]}
        if len(self.state) > MAX_KEYS:
            self.state.clear()
        self.swept = now


class Traffic:
    """Per-minute counters for the last 60 minutes."""
    KINDS = ('requests', 'limited', 'busy', 'unmet_claims')

    def __init__(self, clock=time.time):
        self.clock = clock
        self.minutes = collections.OrderedDict()   # minute -> Counter
        self.lock = threading.Lock()
        self.started = clock()

    def add(self, kind, n=1):
        minute = int(self.clock() // 60)
        with self.lock:
            self.minutes.setdefault(minute, collections.Counter())[kind] += n
            while self.minutes and next(iter(self.minutes)) <= minute - 60:
                self.minutes.popitem(last=False)

    def series(self):
        """[(minute start epoch seconds, Counter)] for the last 60 minutes, oldest first, gaps filled."""
        minute = int(self.clock() // 60)
        with self.lock:
            return [(m * 60, collections.Counter(self.minutes.get(m, {}))) for m in range(minute - 59, minute + 1)]

    def total(self, kind, minutes=60):
        return sum(c[kind] for _, c in self.series()[-minutes:])


buckets = Buckets()
traffic = Traffic()
inflight = threading.BoundedSemaphore(MAX_INFLIGHT)


def tier(method, path):
    """Which bucket a request spends from; None for requests that are never limited."""
    if path == '/challenge/api/health':
        return None
    if path.startswith(('/challenge/auth/', '/challenge/invite/')) or path in ('/challenge/admin/login', '/challenge/researchers/signin'):
        return 'auth' if method == 'POST' or path.startswith('/challenge/auth/github') else 'read'
    if path.startswith('/challenge/api/work/blobs/'):
        return 'upload'
    # MCP uses POST for read-only tools. Work mutations retain their own limits.
    if (path.rstrip('/') in ('/mcp', '/challenge/api/kb/mcp', '/api/kb')
            or path.startswith('/api/kb/')
            or (method in ('GET', 'HEAD') and path.startswith('/challenge/api/')
                and path != '/challenge/api/session/move')):
        return 'public_api'
    return 'write' if method == 'POST' else 'read'
