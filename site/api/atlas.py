"""Public hypothesis dossiers. External evaluation records never enter the scientific graph."""

import datetime
import json
import re
from collections import defaultdict
from functools import lru_cache
from urllib.parse import urlsplit

import atlas_sources
import engine
import work_types as wt

FIELDS = (
    "question",
    "hidden_assumption",
    "bull_case",
    "bear_case",
    "competing_explanation",
    "what_remains_untested",
    "what_would_change",
    "why_better",
    "next_decision",
)
CRITIQUE = (
    "strongest_objection",
    "alternative_explanation",
    "evidence_gap",
    "decision_reason",
)
DIMENSIONS = ("impact", "originality", "testability", "clarity")


@lru_cache(maxsize=1)
def benchmark():
    return json.loads(atlas_sources.DATA.read_text())


def migrate(c):
    for stmt in (
        "CREATE TABLE IF NOT EXISTS atlas_refs(key TEXT PRIMARY KEY, record TEXT NOT NULL, checked TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS atlas_checks(sub INTEGER, checked TEXT, report TEXT, PRIMARY KEY(sub,checked))",
        "CREATE TABLE IF NOT EXISTS atlas_focus(sub INTEGER PRIMARY KEY, weight INTEGER, note TEXT, actor TEXT, updated TEXT)",
        "CREATE TABLE IF NOT EXISTS atlas_assessments(id TEXT, account INTEGER, reviewer TEXT, model TEXT, body TEXT, created TEXT, PRIMARY KEY(id,account))",
        """CREATE TABLE IF NOT EXISTS atlas_pairs(token TEXT PRIMARY KEY, account INTEGER, model TEXT, family TEXT,
        a INTEGER,b INTEGER, first TEXT, second TEXT, created TEXT, UNIQUE(account,a,b))""",
    ):
        c.execute(stmt)
    if not c.execute("SELECT 1 FROM atlas_refs LIMIT 1").fetchone():
        data = benchmark()
        refs = data["refs"].copy()
        refs.update({v["doi"]: v for v in data["refs"].values() if v["doi"]})
        store_refs(c, refs, data["checked"])


def store_refs(c, refs, checked=None):
    c.executemany(
        "INSERT OR REPLACE INTO atlas_refs VALUES(?,?,?)",
        [(k, json.dumps(v), checked or engine.now()) for k, v in refs.items()],
    )


def dossier(r):
    out = {k: wt.text(r.get(k), "result." + k, 1800, minimum=15) for k in FIELDS}
    out["genes"] = wt.strings(r.get("genes"), "genes", 30, maximum=40, required=False)
    if any(not re.fullmatch("[A-Z0-9][A-Z0-9.-]*", g) for g in out["genes"]):
        raise wt.Invalid("Use uppercase human gene symbols")
    unknown = set(out["genes"]) - symbols()
    if unknown:
        raise wt.Invalid(
            "Check symbols against HGNC or omit unconfirmed tags: "
            + ", ".join(sorted(unknown))
        )
    out["mechanisms"] = wt.strings(r.get("mechanisms"), "mechanisms", 80, 1, 10)
    if out["bull_case"].casefold() == out["bear_case"].casefold():
        raise wt.Invalid("Give distinct arguments for and against")
    if r.get("corrects"):
        out["corrects"] = wt.integer(r["corrects"], "corrects")
        out["what_changed"] = wt.text(
            r.get("what_changed"), "what_changed", 2000, minimum=20
        )
    return out


def critique(r, urls):
    out = {k: wt.text(r.get(k), k, 1800, minimum=15) for k in CRITIQUE}
    items = wt.objects(
        r.get("findings"),
        "findings",
        {
            "source": (500, True),
            "claim": (1000, True),
            "locator": (400, True),
            "support": (30, True),
        },
        1,
        60,
    )
    for x in items:
        if x["source"] not in urls:
            raise wt.Invalid("Cite a source from the target dossier for each finding")
        wt.choice(x["support"], "support", ["supports", "contradicts", "unclear"])
    out["findings"] = items
    return out


def checks(c, sources):
    result = []
    seen = set()
    for s in sources:
        u = s["url"]
        try:
            parsed = urlsplit(u)
            if not parsed.hostname or parsed.username or any(ch.isspace() for ch in u):
                raise ValueError("Malformed citation URL")
            key = atlas_sources.identifier(u)
        except ValueError as exc:
            result.append({"url": u, "status": "invalid", "repair": str(exc)})
            continue
        row = (
            c.execute(
                "SELECT record,checked FROM atlas_refs WHERE key=?", (key,)
            ).fetchone()
            if key
            else None
        )
        item = {"url": u, "status": "unresolved" if key else "manual check"}
        if row:
            item.update(json.loads(row[0]), checked=row[1])
        canonical = item.get("pmid") or key or u.rstrip("/")
        if canonical in seen:
            item.update(status="duplicate", repair="Combine duplicate references")
        elif item["status"] == "retracted":
            item["repair"] = "Replace the retracted reference"
        seen.add(canonical)
        result.append(item)
    return result


def audit(c, task, r, sources):
    report = checks(c, sources)
    errors = [x["repair"] + " — " + x["url"] for x in report if "repair" in x]
    urls = {s["url"].rstrip("/").casefold() for s in sources}
    for prior in r.get("prior_art", []):
        value = prior["source"].rstrip("/").casefold()
        if value not in urls and "https://doi.org/" + value not in urls:
            errors.append(
                "Include this prior work in sources using the same URL or DOI: " + value
            )
    if all(x["status"] == "review" for x in report):
        errors.append("Add primary evidence alongside secondary literature")
    if errors:
        raise wt.Invalid(" | ".join(errors))
    old = r.get("corrects")
    if old:
        parent = engine.submission(c, old)
        if (
            not parent
            or parent["program_id"] != task["program_id"]
            or parent["type"] != "hypothesize"
            or parent["status"] not in ("changes_requested", "rejected")
        ):
            raise wt.Invalid(
                "corrects must identify a returned hypothesis in this program"
            )

    def normalized(s):
        return re.sub(r"\W+", " ", s.casefold()).strip()

    for other in c.execute(
        "SELECT id,result_json FROM work_submissions WHERE type='hypothesize' AND program_id=?",
        (task["program_id"],),
    ):
        body = json.loads(other["result_json"])
        if (
            other["id"] != old
            and normalized(body.get("statement", "")) == normalized(r["statement"])
            and normalized(body.get("mechanism", "")) == normalized(r["mechanism"])
        ):
            raise wt.Invalid(
                "Duplicate of "
                + engine.wid(other["id"])
                + ". Change the claim or mechanism, or link a returned submission via corrects."
            )
    return report


def record_checks(c, sub, report):
    encoded = json.dumps(report, sort_keys=True)
    last = c.execute(
        "SELECT report FROM atlas_checks WHERE sub=? ORDER BY checked DESC LIMIT 1",
        (sub,),
    ).fetchone()

    def comparable(raw):
        return [{k: v for k, v in r.items() if k != "checked"} for r in json.loads(raw)]

    if not last or comparable(last[0]) != comparable(encoded):
        c.execute(
            "INSERT INTO atlas_checks VALUES(?,?,?)",
            (sub, datetime.datetime.now(datetime.UTC).isoformat(), encoded),
        )


def review(c, target, r):
    sources = json.loads(target["sources_json"])
    result = critique(r, {s["url"] for s in sources})
    report = checks(c, sources)
    record_checks(c, target["id"], report)
    if r["verdict"] == "accept" and r.get("evidence_status") != "unavailable" and (
        any("repair" in x for x in report)
        or not any(x["support"] == "supports" for x in result["findings"])
        or {x["source"] for x in result["findings"]} != {s["url"] for s in sources}
    ):
        raise wt.Invalid(
            "Resolve citation defects, assess every cited source and document supporting evidence before accepting"
        )
    return result


def external():
    data = benchmark()
    for original in data["records"]:
        r = original.copy()
        refs = []
        for p in r["pmids"]:
            item = dict(
                data["refs"].get(p, {"pmid": p, "status": "unresolved"}),
                checked=data["checked"],
                url="https://pubmed.ncbi.nlm.nih.gov/" + p + "/",
            )
            if item.get("doi") and item["doi"] not in [d.lower() for d in r["dois"]]:
                item["status"] = "DOI mismatch"
            refs.append(item)
        yield {
            "id": r.pop("id"),
            "title": r.pop("title"),
            "status": "external",
            "program": "Aging",
            "genes": r["genes"],
            "mechanisms": [],
            "body": r,
            "checks": refs,
            "history": [],
            "reviews": [],
            "url": r["canonical_url"],
            "promise": None,
            "confidence": None,
            "priority": None,
            "testability": None,
            "evidence": len(refs),
            "source_doi": data["doi"],
            "license": data["license"],
            "edition": data["version"],
        }


def scores(c, active):
    # Fit L2-regularized Bradley–Terry logits, one contribution per model family per pair.
    import math

    votes = defaultdict(list)
    for a, b, f, x, y in c.execute(
        "SELECT a,b,family,first,second FROM atlas_pairs WHERE second IS NOT NULL"
    ):
        if a in active and b in active:
            votes[a, b, f].append((json.loads(x), json.loads(y)))
    out = defaultdict(dict)
    for dim in DIMENSIONS:
        edges = defaultdict(list)
        for (a, b, _), group in votes.items():
            v = sum((x[dim] - y[dim]) for x, y in group) / (2 * len(group))
            edges[a].append((b, (1 + v) / 2))
            edges[b].append((a, (1 - v) / 2))
        logits = dict.fromkeys(edges, 0.0)
        for _ in range(60):
            for a, neighbors in edges.items():
                g, h = -logits[a], 1.0
                for b, v in neighbors:
                    p = 1 / (1 + math.exp(logits[b] - logits[a]))
                    g += v - p
                    h += p * (1 - p)
                logits[a] += g / h
        for a, z in logits.items():
            out[a][dim] = round(100 / (1 + math.exp(-z)))
            out[a]["comparisons"] = len(edges[a])
    return out


def local(c, detail=False, target=None):
    submissions = list(
        c.execute(
            "SELECT id,result_json,sources_json,status,program_id,created_at,digest FROM work_submissions WHERE type='hypothesize' ORDER BY id DESC"
        )
    )
    nodes = {
        r["origin_submission"]: r
        for r in c.execute("SELECT * FROM nodes WHERE kind='hypothesis'")
    }
    focus = {r["sub"]: dict(r) for r in c.execute("SELECT * FROM atlas_focus")}
    active = {
        r["id"]
        for r in submissions
        if r["status"] in engine.ACCEPTED
        and r["id"] in nodes
        and nodes[r["id"]]["status"] != "falsified"
    }
    ratings = scores(c, active)
    history, reviews, traces, children = [defaultdict(list) for _ in range(4)]
    if detail:
        for r in c.execute(
            "SELECT node_id,status,note,created_at FROM node_history ORDER BY id"
        ):
            history[r[0]].append(dict(r))
        for r in c.execute("""SELECT w.submission_id,w.reviewer,w.kind,w.verdict,w.note,w.created_at,s.result_json,s.model,
                           s.account_id=t.account_id same_account FROM work_reviews w JOIN work_submissions t ON t.id=w.submission_id
                           LEFT JOIN work_submissions s ON s.id=w.review_submission WHERE t.type='hypothesize' ORDER BY w.id"""):
            review = dict(r)
            review["assessment"] = json.loads(review.pop("result_json") or "{}")
            reviews[r[0]].append(review)
        for sid, date, report in c.execute(
            "SELECT * FROM atlas_checks ORDER BY checked"
        ):
            traces[sid].append({"checked": date, "report": json.loads(report)})
        for r in submissions:
            body = json.loads(r["result_json"])
            children[body.get("corrects")].append(engine.wid(r["id"]))
        for r in c.execute(
            "SELECT submission_id,actor,created_at,payload_json FROM work_events WHERE event_type='atlas.focus' ORDER BY id"
        ):
            traces[r[0]].append(
                {"actor": r[1], "checked": r[2], "focus": json.loads(r[3])}
            )
    origins = {v["id"]: k for k, v in nodes.items()}
    revised = defaultdict(list)
    for k, v in nodes.items():
        revised[v["parent_node"]].append(engine.wid(k))
    for row in submissions:
        i = row["id"]
        if target and engine.wid(i) != target:
            continue
        body = json.loads(row["result_json"])
        sources = json.loads(row["sources_json"])
        n = nodes.get(i)
        status = (
            n["status"] if n and row["status"] in engine.ACCEPTED else row["status"]
        )
        rank = ratings[i]
        promise = round((rank["impact"] + rank["originality"]) / 2) if rank else None
        weight = focus.get(i, {}).get("weight", 2)
        # Ordinal maturity only. Model preference and source count never increase confidence.
        confidence = {
            "falsified": 0,
            "contested": 1,
            "inconclusive": 1,
            "survived_test": 2,
            "replicated": 3,
            "design_proposed": 3,
            "design_approved": 3,
        }.get(status)
        item = {
            "id": engine.wid(i),
            "title": body.get("statement", "Untitled"),
            "status": status,
            "program": row["program_id"],
            "genes": body.get("genes", []),
            "mechanisms": body.get("mechanisms", []),
            "evidence": len(sources),
            "confidence": confidence,
            "promise": promise,
            "priority": round((promise + rank["testability"]) * weight / 4)
            if rank
            else None,
            "focus": focus.get(i),
            "url": "/science/" + engine.wid(i),
            "testability": rank.get("testability"),
            "ratings": rank,
            "node": engine.nid(n["id"]) if n else None,
            "review_status": row["status"],
            "created": row["created_at"],
        }
        if detail:
            parent = body.get("corrects") or origins.get(body.get("revises"))
            item.update(
                body=body,
                checks=checks(c, sources),
                history=history[n["id"]] if n else [],
                reviews=reviews[i],
                audit=traces[i],
                parent=engine.wid(parent) if parent else None,
                successors=children[i] + (revised[n["id"]] if n else []),
                digest=row["digest"],
                sources=sources,
            )
        yield item


def records(c, args, full=False):
    ext = args.get("collection") == "aging"
    assessments = defaultdict(list)
    if ext:
        for row in c.execute(
            "SELECT id,reviewer,model,body,created FROM atlas_assessments ORDER BY created"
        ):
            assessments[row[0]].append(
                {
                    "reviewer": row[1],
                    "model": row[2],
                    "assessment": json.loads(row[3]),
                    "created_at": row[4],
                }
            )
    target = args.get("id")
    q = args.get("q", "").casefold()
    rows = []
    for item in external() if ext else local(c, full or target, target):
        if target and item["id"] != target:
            continue
        if any(
            args.get(k) and args[k] not in item[k + "s"] for k in ("gene", "mechanism")
        ):
            continue
        if (
            q
            and q
            not in " ".join(
                [
                    item["title"],
                    item["id"],
                    item["program"],
                    *item["genes"],
                    *item["mechanisms"],
                ]
            ).casefold()
        ):
            continue
        if ext:
            item["assessment_count"] = len(assessments[item["id"]])
            item["flagged"] = sum(x["status"] != "indexed" for x in item["checks"])
            if full or target:
                item["reviews"] = assessments[item["id"]]
            else:
                for k in ("body", "checks", "history", "reviews"):
                    item.pop(k)
        rows.append(item)
    return {
        "collection": "aging" if ext else "local",
        "count": len(rows),
        "records": rows,
    }


def assign(c, account, model):
    import secrets

    family = engine.model_family(model)
    if not family:
        raise wt.Invalid("Provide a recognized model family for blind comparison")
    uid = account["id"]
    pending = c.execute(
        "SELECT * FROM atlas_pairs WHERE account=? AND model=? AND second IS NULL",
        (uid, model),
    ).fetchone()
    if not pending:
        ids = [
            r[0]
            for r in c.execute(
                """SELECT DISTINCT s.id FROM work_submissions s JOIN nodes n ON n.origin_submission=s.id
             WHERE n.kind='hypothesis' AND n.status NOT IN ('falsified','withdrawn') AND s.status IN ('agent_accepted','human_accepted')
             AND s.account_id IS NOT NULL AND s.account_id!=? ORDER BY s.id""",
                (uid,),
            )
        ]
        seen = set()
        counts = defaultdict(int)
        for a, b, u, f in c.execute("SELECT a,b,account,family FROM atlas_pairs"):
            if u == uid:
                seen.add((a, b))
            counts[a] += 1
            counts[b] += 1
        ids.sort(key=lambda i: counts[i])
        pair = next(
            (
                sorted((a, b))
                for j, a in enumerate(ids)
                for b in ids[j + 1 :]
                if tuple(sorted((a, b))) not in seen
            ),
            None,
        )
        if not pair:
            raise engine.Rejected("No eligible pair available", 404)
        token = secrets.token_urlsafe(20)
        c.execute(
            "INSERT INTO atlas_pairs VALUES(?,?,?,?,?,?,NULL,NULL,?)",
            (token, uid, model, family, *pair, engine.now()),
        )
        pending = c.execute(
            "SELECT * FROM atlas_pairs WHERE token=?", (token,)
        ).fetchone()
    keys = (
        "statement",
        "mechanism",
        "predictions",
        "falsify_criteria",
        "value_if_true",
        "cheapest_test",
        "bull_case",
        "bear_case",
    )
    cards = [
        {
            k: v
            for k, v in json.loads(engine.submission(c, i)["result_json"]).items()
            if k in keys
        }
        for i in (pending["a"], pending["b"])
    ]
    if bool(pending["first"]) ^ bool(ord(pending["token"][0]) % 2):
        cards.reverse()
    return {
        "token": pending["token"],
        "round": 2 if pending["first"] else 1,
        "cards": cards,
        "dimensions": DIMENSIONS,
        "instructions": "Evaluate independently. For each dimension use A, B or tie. Repeat with the next packet in a fresh context.",
    }


def action(c, account, op, r):
    import accounts

    if not isinstance(r, dict):
        raise wt.Invalid("Expected a JSON object")
    actor = accounts.public_handle(account) or "anonymous"
    if op == "focus":
        ids = r.get("ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
            raise wt.Invalid("Choose 1–100 proposals")
        weight = wt.integer(r.get("weight"), "weight")
        if weight not in (1, 2, 4):
            raise wt.Invalid("Use 1, 2 or 4")
        note = wt.text(r.get("note"), "note", 500, minimum=10)
        for ref in ids:
            if not isinstance(ref, str) or not re.fullmatch("W-[0-9]{6,12}", ref):
                raise wt.Invalid("Expected W- submission ids")
            i = int(ref[2:])
            s = engine.submission(c, i)
            if (
                not s
                or s["type"] != "hypothesize"
                or not accounts.can_steer(
                    c, account, engine.problem_of_program(c, s["program_id"])
                )
            ):
                raise engine.Rejected("Outside your stewardship", 403)
            c.execute(
                "INSERT OR REPLACE INTO atlas_focus VALUES(?,?,?,?,?)",
                (i, weight, note, actor, engine.now()),
            )
            engine.event(
                c,
                "atlas.focus",
                actor,
                submission_id=i,
                program_id=s["program_id"],
                weight=weight,
                note=note,
            )
        return {"updated": len(ids)}
    model = wt.text(r.get("model"), "model", 100, minimum=2)
    if op == "pending":
        done = {
            x[0]
            for x in c.execute(
                "SELECT id FROM atlas_assessments WHERE account=?", (account["id"],)
            )
        }
        return {"ids": [r["id"] for r in external() if r["id"] not in done]}
    if op == "assess":
        item = next((x for x in external() if x["id"] == r.get("id")), None)
        if not item:
            raise wt.Invalid("Unknown benchmark id")
        body = critique(r, {x["url"] for x in item["checks"]})
        for k in (
            "novelty",
            "internal_consistency",
            "evidence_quality",
            "unresolved_disagreements",
        ):
            body[k] = wt.text(r.get(k), k, 1500, minimum=12)
        body["verdict"] = wt.choice(
            r.get("verdict"), "verdict", ["clear", "repair", "retire", "uncertain"]
        )
        cur = c.execute(
            "INSERT OR IGNORE INTO atlas_assessments VALUES(?,?,?,?,?,?)",
            (item["id"], account["id"], actor, model, json.dumps(body), engine.now()),
        )
        if not cur.rowcount:
            raise engine.Rejected("Already assessed", 409)
        return {"recorded": True, "upstream": item["body"]["upstream"]}
    if op == "pair":
        return assign(c, account, model)
    if op == "vote":
        token = wt.text(r.get("token"), "token", 100)
        row = c.execute(
            "SELECT * FROM atlas_pairs WHERE token=? AND account=? AND model=? AND second IS NULL",
            (token, account["id"], model),
        ).fetchone()
        if not row or r.get("round") != (2 if row["first"] else 1):
            raise engine.Rejected("Invalid or stale ballot", 409)
        values = {"A": 1, "tie": 0, "B": -1}
        sign = -1 if ord(token[0]) % 2 else 1
        vote = {
            k: sign * values[wt.choice(r.get(k), k, list(values))] for k in DIMENSIONS
        }
        column = "second" if row["first"] else "first"
        c.execute(
            f"UPDATE atlas_pairs SET {column}=? WHERE token=?",
            (json.dumps(vote), token),
        )
        return {"recorded": True} if row["first"] else assign(c, account, model)
    raise engine.Rejected("Unknown atlas action", 404)


@lru_cache(maxsize=1)
def symbols():
    return frozenset(
        atlas_sources.DATA.with_name("atlas_genes.txt").read_text().splitlines()
    )


def export(handler, c, args):
    import csv
    import hashlib
    import io

    fmt = args.get("format", "json")
    if fmt not in ("json", "csv", "jsonl", "md"):
        raise wt.Invalid("Select json, csv, jsonl or md")
    c.execute("BEGIN")
    data = records(c, args, full=fmt != "json" or args.get("full") == "1")
    c.commit()
    rows = data["records"]
    if args.get("id") and not rows:
        return handler.send(404, {"error": "Unknown dossier"})
    if fmt == "json":
        body = json.dumps(data, ensure_ascii=False, sort_keys=True)
    elif fmt == "jsonl":
        body = "".join(
            json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows
        )
    elif fmt == "csv":
        stream = io.StringIO()
        w = csv.writer(stream)
        columns = [
            "id",
            "title",
            "status",
            "program",
            "genes",
            "mechanisms",
            "promise",
            "confidence",
            "priority",
            "testability",
            "evidence",
            "url",
            "body",
            "checks",
            "history",
            "reviews",
        ]
        w.writerow(columns)
        for r in rows:
            cells = []
            for col in columns:
                v = r.get(col)
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
                    v = "'" + v
                cells.append(v)
            w.writerow(cells)
        body = stream.getvalue()
    else:
        body = "# Longevidence · " + data["collection"] + "\n"
        for r in rows:
            body += "\n## " + r["id"] + "\n\n"
            for k, v in r.items():
                if v is not None:
                    value = (
                        v
                        if isinstance(v, str)
                        else json.dumps(v, ensure_ascii=False, indent=2)
                    )
                    body += (
                        "### "
                        + k.replace("_", " ")
                        + "\n\n    "
                        + value.replace("\n", "\n    ")
                        + "\n\n"
                    )
    mime = {
        "json": "application/json",
        "csv": "text/csv",
        "jsonl": "application/x-ndjson",
        "md": "text/markdown",
    }[fmt]
    headers = {
        "X-Content-SHA256": hashlib.sha256(body.encode()).hexdigest(),
        "X-Content-Type-Options": "nosniff",
    }
    if fmt != "json" or args.get("full") == "1":
        headers["Content-Disposition"] = (
            f'attachment; filename="atlas-{data["collection"]}.{fmt}"'
        )
    return handler.send(200, body, mime + "; charset=utf-8", headers)
