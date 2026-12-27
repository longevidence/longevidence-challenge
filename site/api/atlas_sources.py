"""Rebuild the CC0 benchmark or refresh local identifier checks outside SQLite writes."""

import datetime
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

DATA = Path(__file__).with_name("atlas_aging.json")
DOI = r'10\.\d{4,9}/[^\s"()]+(?:\([^()]*\)[^\s"()]*)*'


def identifier(url):
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    path = urllib.parse.unquote(u.path.strip("/")).lower()
    if host in ("doi.org", "dx.doi.org", "www.doi.org"):
        if not re.fullmatch(DOI, path):
            raise ValueError("Malformed DOI")
        return path
    if host == "pubmed.ncbi.nlm.nih.gov":
        if not re.fullmatch("[1-9][0-9]{0,8}", path):
            raise ValueError("Use the canonical PubMed record URL")
        return path


def fetch(ids, timeout=20):
    result = {}
    ids = sorted(set(ids))
    for start in range(0, len(ids), 20):
        group = ids[start : start + 20]
        terms = ["EXT_ID:" + i if i.isdigit() else 'DOI:"' + i + '"' for i in group]
        query = urllib.parse.urlencode(
            {
                "query": "SRC:MED AND (" + " OR ".join(terms) + ")",
                "format": "json",
                "pageSize": 100,
            }
        )
        with urllib.request.urlopen(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + query,
            timeout=timeout,
        ) as resp:
            records = json.load(resp)["resultList"]["result"]
        for r in records:
            types = r.get("pubType", "").lower()
            entry = {
                "pmid": r["id"],
                "doi": r.get("doi", "").lower(),
                "title": r.get("title", ""),
                "status": "retracted"
                if "retracted publication" in types or r.get("isRetracted") == "Y"
                else "review"
                if "review" in types
                else "indexed",
            }
            for key in (entry["pmid"], entry["doi"]):
                if key:
                    result[key] = entry
    return result


def build(catalog, ledger, next_ledger):
    source = json.loads(Path(catalog).read_text())
    audit = json.loads(Path(ledger).read_text())
    if "zero/1.0" not in source["license"] or audit["license"] != "CC0-1.0":
        raise ValueError("Check licenses before import")
    later = json.loads(Path(next_ledger).read_text())
    if later["license"] != "CC0-1.0":
        raise ValueError("Check licenses before import")
    upstream = {
        r["id"]: (r, source_audit)
        for source_audit in (audit, later)
        for r in source_audit["records"]
    }
    fields = [
        "id",
        "title",
        "genes",
        "question",
        "hypothesis",
        "hidden_assumption",
        "why_it_matters",
        "bull_case",
        "bear_case",
        "what_remains_untested",
        "what_would_change",
        "prior_work",
        "pmids",
        "dois",
        "canonical_url",
        "literature_status",
    ]
    items = [
        {k: r[k] for k in fields}
        for r in source["conjectures"]
        if r["field"] == "Aging"
    ]
    if len({r["id"] for r in items}) != 32 or len(items) != 32:
        raise ValueError("Unexpected benchmark edition")
    refs = fetch([p for r in items for p in r["pmids"]])
    for r in items:
        a, audit = upstream.get(r["id"], (None, None))
        r["upstream"] = (
            {
                "audit": audit["audit"],
                "date": audit["date"],
                "triage": a["triage"],
                "action": a["action"],
                "summary": a["summary"],
            }
            if a
            else None
        )
    data = {
        "doi": source["doi"],
        "license": source["license"],
        "version": source["version"],
        "checked": datetime.date.today().isoformat(),
        "records": items,
        "refs": {k: v for k, v in refs.items() if k.isdigit()},
    }
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def refresh(db):
    import atlas

    with db() as c:
        ids = set()
        for row in c.execute(
            "SELECT sources_json FROM work_submissions WHERE type='hypothesize'"
        ):
            for src in json.loads(row[0]):
                try:
                    key = identifier(src["url"])
                except ValueError:
                    continue
                if key:
                    ids.add(key)
    refs = fetch(ids)
    with db() as c:
        atlas.store_refs(c, refs)
        for sid, raw in c.execute(
            "SELECT id,sources_json FROM work_submissions WHERE type='hypothesize'"
        ):
            atlas.record_checks(c, sid, atlas.checks(c, json.loads(raw)))
    print(
        f"{len(ids.intersection(refs))}/{len(ids)} identifiers resolved in Europe PMC"
    )


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["refresh"]:
        import server

        refresh(server.db)
    else:
        build(*sys.argv[1:])


def preflight(db, payload, account):
    """Only send normalized public identifiers to the fixed metadata service, outside transactions."""
    import atlas
    import engine
    import work_types as wt

    if not isinstance(payload, dict) or not isinstance(payload.get("lease"), str):
        return
    with db() as c:
        lease = engine.lease(c, payload["lease"])
        if lease["account_id"] != account or lease["state"] not in (
            "active",
            "expired",
        ):
            return
        if (
            c.execute(
                "SELECT type FROM work_tasks WHERE id=?", (lease["task_id"],)
            ).fetchone()[0]
            != "hypothesize"
        ):
            return
        keys = set()
        for src in wt.sources(payload.get("sources")):
            try:
                key = identifier(src["url"])
            except ValueError:
                continue
            if (
                key
                and not c.execute(
                    "SELECT 1 FROM atlas_refs WHERE key=? AND checked>?",
                    (key, engine.ago(days=1)),
                ).fetchone()
            ):
                keys.add(key)
    if keys:
        try:
            found = fetch(keys, timeout=4)
        except (OSError, ValueError, KeyError):
            return
        with db() as c:
            atlas.store_refs(c, found)
