import hashlib
import json
import unittest
from unittest.mock import patch

import atlas
import atlas_sources
import engine
import fake_agent
import server
import test_engine


class Atlas(unittest.TestCase):
    def setUp(self):
        self.h = test_engine.Engine()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.url = "/challenge/api/work/atlas"

    def test_external_isolation_exports_mcp(self):
        h = self.h
        self.assertEqual(h.j(self.url)[1]["count"], 0)
        url = self.url + "?collection=aging"
        records = h.j(url)[1]["records"]
        self.assertEqual(len(records), 32)
        self.assertTrue(all(r["status"] == "external" for r in records))
        for fmt in ["json", "jsonl", "csv", "md"]:
            status, body, headers = h.req(url + "&format=" + fmt + "&full=1")
            self.assertEqual(status, 200)
            self.assertEqual(
                headers["X-Content-SHA256"], hashlib.sha256(body.encode()).hexdigest()
            )
            self.assertNotIn("account_id", body)
            self.assertIn(records[0]["id"], body)
        resp = h.j(
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "hypothesis_atlas",
                    "arguments": {"collection": "aging", "id": records[0]["id"]},
                },
            },
        )
        self.assertEqual(resp[0], 200, resp)
        item = json.loads(resp[1]["result"]["content"][0]["text"])["records"][0]
        self.assertTrue(item["body"]["upstream"])
        body = {
            k: "An independent assessment of the scope."
            for k in (
                *atlas.CRITIQUE,
                "novelty",
                "internal_consistency",
                "evidence_quality",
                "unresolved_disagreements",
            )
        }
        body.update(
            model="test-model",
            id=item["id"],
            verdict="uncertain",
            findings=[
                {
                    "source": item["checks"][0]["url"],
                    "claim": "narrow claim",
                    "locator": "Abstract",
                    "support": "unclear",
                }
            ],
        )
        self.assertEqual(h.j(self.url + "/assess", body)[0], 401)
        self.assertEqual(h.j(self.url + "/assess", body, key=h.key("joe"))[0], 200)
        self.assertEqual(h.j(self.url + "/assess", body, key=h.key("joe"))[0], 409)
        self.assertEqual(h.j(self.url)[1]["count"], 0)
        self.assertEqual(
            len(h.j(url + "&id=" + item["id"])[1]["records"][0]["reviews"]), 1
        )

    def test_repair_lease_and_reviewer(self):
        h = self.h
        claim = h.claim("author", ["hypothesize"])[1]
        env = fake_agent.envelope(claim["task"])
        env["lease"] = claim["lease"]
        env["result"]["genes"] = ["BAD GENE"]
        submit = "/challenge/api/work/submit"
        self.assertEqual(h.j(submit, env)[0], 400)
        env["result"]["genes"] = ["TP53"]
        url = "https://pubmed.ncbi.nlm.nih.gov/12345/"
        env["sources"] = [{"url": url, "read": "abstract"}]
        env["result"]["prior_art"][0]["source"] = url
        with patch.object(
            atlas_sources,
            "fetch",
            return_value={"12345": {"status": "retracted", "pmid": "12345"}},
        ):
            code, error = h.j(submit, env)
        self.assertEqual(code, 400)
        self.assertIn("retracted", error["error"])
        env["sources"] = fake_agent.SRC
        env["result"]["prior_art"][0]["source"] = fake_agent.SRC[0]["url"]
        code, res = h.j(submit, env)
        self.assertEqual(code, 201, res)
        record = self.url + "?id=" + res["ref"]
        self.assertTrue(h.j(record)[1]["records"][0]["audit"])
        review = h.claim("critic", ["review"])[1]
        reply = fake_agent.envelope(review["task"])
        reply["lease"] = review["lease"]
        reply["result"]["findings"][0]["support"] = "unclear"
        self.assertEqual(h.j(submit, reply)[0], 400)
        reply["result"]["verdict"] = "changes_requested"
        self.assertEqual(h.j(submit, reply)[0], 201)
        rev = h.claim("author2", ["hypothesize"])[1]
        env["lease"] = rev["lease"]
        self.assertEqual(h.j(submit, env)[0], 400)
        env["result"].update(
            corrects=res["id"], what_changed="Scope now limited to a single study."
        )
        self.assertEqual(h.j(submit, env)[0], 201)
        self.assertEqual(len(h.j(record)[1]["records"][0]["successors"]), 1)

    def test_swapped_ballots_and_scope(self):
        h = self.h
        refs = []
        for i in range(2):
            refs.append(h.do("author" + str(i), ["hypothesize"])[1]["ref"])
            h.do("critic" + str(i), ["review"])

        def post(op, data, user):
            return h.j(self.url + "/" + op, data, key=h.key(user))

        body = {
            "ids": refs,
            "note": "Prioritize review of the two shortlisted ideas.",
            "weight": 4,
        }
        self.assertEqual(post("focus", body, "editor")[0], 403)
        with server.db() as c:
            c.execute("UPDATE accounts SET role='admin' WHERE handle='editor'")
        self.assertEqual(post("focus", body, "editor")[0], 200)
        self.assertEqual(post("pair", {"model": "gpt-6"}, "author0")[0], 404)
        for model in ("gpt-6", "claude-4"):
            status, pair = post("pair", {"model": model}, model)
            self.assertEqual(status, 200, pair)
            self.assertNotIn("handle", str(pair))
            vote = dict.fromkeys(atlas.DIMENSIONS, "A")
            vote.update(token=pair["token"], round=1, model=model)
            second = post("vote", vote, model)[1]
            self.assertEqual(pair["cards"], second["cards"][::-1])
            self.assertEqual(post("vote", vote, model)[0], 409)
            vote.update(dict.fromkeys(atlas.DIMENSIONS, "B"), round=2)
            self.assertEqual(post("vote", vote, model)[0], 200)
            self.assertEqual(post("vote", vote, model)[0], 409)
        for r in h.j(self.url)[1]["records"]:
            self.assertEqual(r["ratings"]["comparisons"], 2)
            self.assertIsNone(r["confidence"])
            self.assertEqual(r["focus"]["weight"], 4)
        with server.db() as c:
            engine.human_decide(
                c,
                int(refs[0][2:]),
                "reject",
                "editor",
                "Withdraw the proposal after review.",
            )
        item = h.j(self.url + "?id=" + refs[0])[1]["records"][0]
        self.assertEqual(item["status"], "rejected")
        self.assertIsNone(item["promise"])
        self.assertEqual(item["reviews"][-1]["kind"], "human")

    def test_opt_in_benchmark_runner(self):
        import sys

        import atlas_agent

        h = self.h
        cmd = [
            sys.executable,
            "-c",
            """
import json,sys,os
assert 'LC_API_KEY' not in os.environ
task=json.load(sys.stdin)['task']
record=task['dossier']
assert 'upstream' not in record['body'] and 'reviews' not in record
answer=dict.fromkeys(task['schema'],'Unverified in this offline fixture.')
answer.update(verdict='uncertain',findings=[dict(source=record['checks'][0]['url'],claim='Scope',locator='Abstract',support='unclear')])
print(json.dumps(answer))
""",
        ]
        for _ in range(2):
            atlas_agent.run(
                h.base, "benchmark", "test-model", cmd, 1, h.key("assessor")
            )
        items = h.j(self.url + "?collection=aging")[1]["records"]
        self.assertEqual(sum(r["assessment_count"] > 0 for r in items), 2)

    def test_refresh_and_retraction_history(self):
        h = self.h
        ref = h.do("first", ["hypothesize"])[1]["ref"]
        with server.db() as c:
            c.execute(
                "UPDATE work_submissions SET sources_json=? WHERE type='hypothesize'",
                (json.dumps([{"url": "https://pubmed.ncbi.nlm.nih.gov/456/"}]),),
            )
        for status in ("indexed", "indexed", "retracted"):
            with patch.object(
                atlas_sources,
                "fetch",
                return_value={"456": {"status": status, "pmid": "456"}},
            ):
                atlas_sources.refresh(server.db)
        item = h.j(self.url + "?id=" + ref)[1]["records"][0]
        self.assertEqual(
            [x["report"][0]["status"] for x in item["audit"]],
            ["manual check", "indexed", "retracted"],
        )
        self.assertIn("repair", item["checks"][0])


    def test_unavailable_review_preserves_hypothesis_evidence_checks(self):
        h = self.h
        _, target = h.do('author', ['hypothesize'])
        with server.db() as c:
            sub = engine.submission(c, target['id'])
            source = json.loads(sub['sources_json'])[0]['url']
            critique = {k: 'The source could not be accessed independently.' for k in atlas.CRITIQUE}
            critique.update(verdict='accept', evidence_status='unavailable', findings=[dict(source=source, claim='Evidence could not be checked', locator='Abstract unavailable', support='unclear')])
            result = atlas.review(c, sub, critique)
            self.assertEqual(result['findings'][0]['support'], 'unclear')


class Refinement(unittest.TestCase):
    def test_hypotheses_only(self):
        from atlas_refine import refine

        calls = []

        def agent(prompt):
            calls.append(prompt)
            return json.dumps({"pass": len(calls)})

        template = '=== TASK PACKET (JSON) ===\n{"type":"%s"}\n=== END TASK PACKET ==='
        result = refine(template % "hypothesize", agent)
        self.assertEqual(json.loads(result)["pass"], 6)
        self.assertIn('"pass": 5', calls[-1])
        refine(template % "review", agent)
        self.assertEqual(len(calls), 7)
