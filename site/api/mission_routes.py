"""Routes for research direction, dispatch, handoffs and the portfolio. Keeps server.py thin.

Each feature module exposes ROUTES = [(method, regex, handler)], where handler(h, match, query) gets the request handler
`h` (server.Handler: h.send, h.html, h.json_body, h.cookie, h.headers, h.private_html, h.redirect), the regex match and the
parsed query string ({name: [values]}). Handlers return nothing; raising engine.Rejected / work_types.Invalid is turned
into the usual JSON error by server.py. Routes are tried in module order, first match wins, and are checked before the
older routes in server.py, so a module can take over an existing path (claim, heartbeat) while keeping its response
compatible.

Shared request contract (claim, mission discovery, heartbeat, checkpoints), protocol version 2:
  hardware  {"cpu_cores": 8, "ram_gb": 32, "disk_free_gb": 120, "gpus": [{"model": "RTX 4090", "memory_gb": 24}],
             "os": "linux", "arch": "x86_64"}            (optional; unknown fields are ignored)
  choice    {"kind": "auto"} | {"kind": "mission"|"program"|"area"|"problem", "id": "<id or slug>"}
            Donors choose first: a chosen scope only gets work from there and its time never counts against shares.
  protocol  2   (older clients send nothing and get compatible work and responses)
"""
import importlib
import re

MODULES = ('director', 'dispatch', 'handoffs', 'portfolio_views', 'release_routes', 'direction_log')
_routes = None


def routes():
    global _routes
    if _routes is None:
        found = []
        for name in MODULES:
            try:
                mod = importlib.import_module(name)
            except ModuleNotFoundError as exc:
                if exc.name != name:
                    raise
                continue
            for method, pattern, handler in getattr(mod, 'ROUTES', ()):
                found.append((method, re.compile(pattern), handler))
        _routes = found
    return _routes


def handle(h, method, path, query):
    """Run the first matching route. Returns True when handled."""
    for m, rx, handler in routes():
        if m != method:
            continue
        match = rx.fullmatch(path)
        if match:
            handler(h, match, query)
            return True
    return False


def migrate(c):
    """Schema for every feature module, in dependency order. Called from server.init_db."""
    import missions
    missions.migrate(c)
    for name in MODULES:
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
            continue
        if hasattr(mod, 'migrate'):
            mod.migrate(c)
    import engine
    engine.add_indexes(c)
