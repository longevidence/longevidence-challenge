"""Short in-memory cache for public page fragments that are the same for every visitor.

One request rebuilds an expired entry while the others keep getting the previous copy, so a spike of visitors
costs one rebuild. Only cache fragments without session, key or analytics data. TTL is 0 (off) until the
service starts, so tests and command-line tools always read live data.
"""
import os
import threading
import time

LIVE_SECONDS = float(os.environ.get('LC_PAGE_CACHE_SECONDS', '30'))
TTL = 0
_entries = {}   # key -> [value, built at]; keys come from fixed sets in the callers
_locks = {}
_guard = threading.Lock()


def get(key, build):
    if TTL <= 0:
        return build()
    entry = _entries.get(key)
    if entry and time.monotonic() - entry[1] < TTL:
        return entry[0]
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    # With an older copy at hand nobody waits. Without one, wait for the first build.
    if not lock.acquire(blocking=entry is None):
        return entry[0]
    try:
        entry = _entries.get(key)
        if entry and time.monotonic() - entry[1] < TTL:
            return entry[0]
        value = build()
        _entries[key] = (value, time.monotonic())
        return value
    finally:
        lock.release()
