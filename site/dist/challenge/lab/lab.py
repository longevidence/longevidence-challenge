#!/usr/bin/env python3
"""Drive Pocket Lab from one or more agents on the same machine.

    python3 lab.py serve
    python3 lab.py goal "Can we reproduce the calculator?"
    python3 lab.py miso assign "Find the original tables" --to pip
    python3 lab.py pip search "Checking CDC tables" --why "We need baseline rates"

Set POCKET_LAB_LOG in all terminals to use a separate JSONL file for a run.
"""
import argparse
import base64
from datetime import datetime, timezone
import fcntl
import hashlib
import ipaddress
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = Path(os.environ.get("POCKET_LAB_LOG", "~/.longevidence/pocket-lab.jsonl")).expanduser().resolve()
ASSETS = {"manifest.webmanifest", "sw.js", "lab-180.png", "lab-192.png", "lab-512.png", "lab-maskable.png",
          "index.html", "lab.css", "lab.js", "models.js", "sketch.js", "rooms.js",
          "nunito.woff2", "flask.svg"}
AGENTS = ("miso", "pip", "moss")
ACTIONS = ("assign", "search", "think", "test", "write", "finding", "done")


def record(event):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOG, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "ab") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if event["action"] == "goal":
            stream.truncate(0)
        event["at"] = datetime.now(timezone.utc).isoformat()
        stream.write((json.dumps(event, ensure_ascii=False) + "\n").encode())


def snapshot(previous):
    try:
        stream = LOG.open("rb")
    except FileNotFoundError:
        return '"empty"', None if previous == '"empty"' else b"[]"
    with stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        stat = os.fstat(stream.fileno())
        tag = f'"{stat.st_ino}-{stat.st_mtime_ns}-{stat.st_size}"'
        if tag == previous:
            return tag, None
        return tag, b"[" + b",".join(stream) + b"]"


JOBS = ("itp", "regen", "time", "synergy", "pqasd")
ACTIVE = ("running", "finishing", "retrying", "between turns")
PHASES = (*ACTIVE, "final saved", "paused", "stopped", "expired", "shutdown", "offline")
ROOM_ROOT = Path.home() / ".local/state/longevidence"


def room_root():
    if os.environ.get("POCKET_LAB_RUN"):
        return Path(os.environ["POCKET_LAB_RUN"]).expanduser()
    runs = [p for p in ROOM_ROOT.glob("recognition-*") if re.fullmatch(r"recognition-\d{8}", p.name)]
    return max(runs, default=ROOM_ROOT / "rooms")


def progress(text):
    """Match the dated prose shown in rooms.js and omit supervisor diagnostics."""
    for line in text.splitlines():
        stamp, _, message = line.partition(" ")
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT[0-9:.+Z-]+", stamp):
            continue
        if not re.match(r"[A-Z]", message) or re.match(r"(ERROR|WARN|Traceback|HTTP|Failed to|Error:)", message):
            continue
        # The lab renders links as their captions. Keep URLs and local paths off the wire.
        message = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", message)
        message = re.sub(r"https?://\S+|/(?:Users|home)/\S+|\b(?:lck_|ghp_|github_pat_|sk-)\S+", "[…]", message)
        yield stamp + " " + message


def room_snapshot(run, key):
    directory = run / key
    status = directory / "status.json"
    log = directory / "events.log"
    if directory.is_symlink() or status.is_symlink() or log.is_symlink():
        return None
    try:
        state = json.loads(status.read_text(encoding="utf-8"))
        phase = state["phase"]
        if phase not in PHASES:
            return None
        heartbeat = datetime.fromisoformat(state["heartbeat"].replace("Z", "+00:00"))
        if phase in ACTIVE and time.time() - heartbeat.timestamp() > 30:
            phase = "offline"
        return {"phase": phase, "log": "\n".join(progress(log.read_text(encoding="utf-8")))}
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None


def cli_events():
    events = []
    for row in json.loads(snapshot(None)[1]):
        if row.get("agent") not in AGENTS or row.get("action") not in (*ACTIONS, "goal"):
            continue
        if row.get("to") and row["to"] not in AGENTS:
            continue
        events.append({k: row[k] for k in ("at", "agent", "action", "text", "to", "why", "model")
                       if isinstance(row.get(k), str)})
    return events


class Feed:
    """One local snapshot shared by all viewers. A quiet poll only returns an ETag."""
    def __init__(self):
        self.run = room_root()
        self.lock = threading.Lock()
        self.next_read = 0

    def read(self, previous):
        with self.lock:
            if time.monotonic() >= self.next_read:
                rooms = {key: room for key in JOBS if (room := room_snapshot(self.run, key))}
                self.data = json.dumps({"rooms": rooms, "events": cli_events()}, ensure_ascii=False).encode()
                self.tag = '"' + hashlib.sha256(self.data).hexdigest() + '"'
                self.next_read = time.monotonic() + 1
            return self.tag, None if self.tag == previous else self.data


class Tailnet:
    """Bind the local Tailscale IP. Refresh same-owner source IPs on demand."""
    def __init__(self):
        self.cli = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        self.lock = threading.Lock()
        self.refresh()

    def refresh(self):
        # The macOS GUI executable also runs as a CLI under launchd.
        output = subprocess.check_output([self.cli, "status", "--json"], timeout=5,
                                         env={**os.environ, "TAILSCALE_BE_CLI": "1"})
        state = json.loads(output)
        me = state["Self"]
        if state["BackendState"] != "Running" or not me.get("UserID") or me.get("Tags"):
            raise ValueError("An online, user-owned Tailscale device is required.")
        address = next((ip for ip in me["TailscaleIPs"] if ":" not in ip), None)
        if not address or ipaddress.ip_address(address) not in ipaddress.ip_network("100.64.0.0/10"):
            raise ValueError("No Tailscale IPv4 address found.")
        if getattr(self, "address", address) != address:
            raise ValueError("Tailscale address changed. Restart the viewer.")
        self.address = address
        dns = me.get("DNSName", "").lower().rstrip(".")
        self.hosts = {h for h in (address, dns, dns.split(".")[0]) if h}
        self.clients = {address}
        for peer in (state.get("Peer") or {}).values():
            if peer.get("UserID") == me["UserID"] and not peer.get("Tags"):
                self.clients.update(peer.get("TailscaleIPs", []))
        self.next_check = time.monotonic() + 30

    def allows(self, client, host):
        with self.lock:
            if time.monotonic() >= self.next_check:
                try:
                    self.refresh()
                except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
                    self.clients.clear()
                    self.next_check = time.monotonic() + 5
            return host in self.hosts and client in self.clients


class Lab(BaseHTTPRequestHandler):
    def do_GET(self):
        host = self.headers.get("Host", "").partition(":")[0].lower().rstrip(".")
        network = self.server.network
        if network:
            if not network.allows(self.client_address[0], host):
                return self.send_error(403)
        elif host not in ("127.0.0.1", "localhost"):
            return self.send_error(403)
        path = self.path.partition("?")[0]
        if network and self.path == "/":
            self.send_response(302)
            self.send_header("Location", "/?rooms")
            self.end_headers()
            return
        if path == "/feed" and self.server.feed:
            tag, body = self.server.feed.read(self.headers.get("If-None-Match"))
            content_type = "application/json"
        elif path == "/events" and not network:
            tag, body = snapshot(self.headers.get("If-None-Match"))
            content_type = "application/json"
        else:
            name = "index.html" if path == "/" else path.removeprefix("/")
            if name not in ASSETS or (ROOT / name).is_symlink() or not (ROOT / name).is_file():
                return self.send_error(404)
            body = (ROOT / name).read_bytes()
            content_type = "application/manifest+json" if name.endswith(".webmanifest") else mimetypes.guess_type(name)[0] or "application/octet-stream"
            tag = None
        self.send_response(304 if body is None else 200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        if tag:
            self.send_header("ETag", tag)
        if body is not None:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body is not None:
            self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        if code not in (200, 304):
            super().log_request(code, size)


def export_replay(demo):
    """Write all assets and the local CLI recording into a portable HTML file."""
    def read(name):
        return (ROOT / name).read_text(encoding="utf-8")

    def embed(name, mime):
        data = base64.b64encode((ROOT / name).read_bytes()).decode("ascii")
        return f"data:{mime};base64,{data}"

    css = read("lab.css")
    for family in ("nunito",):
        css = css.replace(f"{family}.woff2", embed(f"{family}.woff2", "font/woff2"))
        css += "\n/* " + read(f"{family}-OFL.txt") + " */"
    html = read("index.html").replace("flask.svg", embed("flask.svg", "image/svg+xml"))
    html = html.replace('<link rel="stylesheet" href="lab.css">', f"<style>{css}</style>")
    scripts = []
    if not demo:
        events = json.loads(snapshot(None)[1])
        if not events:
            raise SystemExit("No events yet. Start with goal or use export --demo.")
        data = json.dumps(events).replace("<", "\\u003c")
        scripts.append(f'<script id="recording" type="application/json">{data}</script>')
    for name in ("models.js", "sketch.js", "rooms.js", "lab.js"):
        html = html.replace(f'<script defer src="{name}"></script>', "")
        scripts.append("<script>" + read(name) + "</script>")
    print(html.replace("</body>", "\n".join(scripts) + "\n</body>"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="write a self-contained HTML replay to stdout")
    export.add_argument("--demo", action="store_true", help="embed the calculator demo instead")
    server = commands.add_parser("serve", help="start the local viewer")
    server.add_argument("--port", type=int)
    server.add_argument("--rooms", action="store_true", help="include supervisor rooms in the local viewer")
    binding = server.add_mutually_exclusive_group()
    binding.add_argument("--tailscale", action="store_true", help="share the mosaic with your other Tailscale devices")
    binding.add_argument("--docker", action="store_true", help="listen on container interfaces, publish the port to 127.0.0.1")
    for name in ("goal", *AGENTS):
        command = commands.add_parser(name, help="start a fresh run" if name == "goal" else "report an action")
        if name != "goal":
            command.add_argument("action", choices=ACTIONS)
            command.add_argument("--model", help="model used for a test, e.g. CellGemma")
            command.add_argument("--to", choices=AGENTS, help="recipient for assign")
        command.add_argument("text")
        command.add_argument("--why", help="short public explanation")
    args = parser.parse_args()
    if LOG.is_relative_to(ROOT):
        parser.error("Choose a POCKET_LAB_LOG outside the lab directory.")
    if args.command == "export":
        return export_replay(args.demo)
    if args.command == "serve":
        try:
            network = Tailnet() if args.tailscale else None
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
            parser.error(f"Tailscale unavailable. {exc}")
        address = network.address if network else ("0.0.0.0" if args.docker else "127.0.0.1")
        port = args.port if args.port is not None else (8766 if network else 8765)
        with ThreadingHTTPServer((address, port), Lab) as httpd:
            httpd.network = network
            httpd.feed = Feed() if network or args.rooms else None
            mode = "rooms" if httpd.feed else "live"
            print(f"http://{network.address if network else '127.0.0.1'}:{httpd.server_port}/?{mode}", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
        return
    if not args.text.strip():
        parser.error("Provide a short summary.")
    event = {"agent": "miso", "action": "goal", "text": args.text.strip()}
    if args.command != "goal":
        event.update(agent=args.command, action=args.action)
        if args.model is not None:
            if args.action != "test" or not args.model.strip():
                parser.error("Use --model with test and a model name.")
            event["model"] = args.model.strip()
        if args.action == "assign":
            if not args.to or args.to == args.command:
                parser.error("Use --to with another agent's name for assign.")
            event["to"] = args.to
        elif args.to:
            parser.error("--to is for assign.")
    if args.why:
        event["why"] = args.why.strip()
    record(event)


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        raise SystemExit(str(error))
