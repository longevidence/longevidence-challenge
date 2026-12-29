"""Section 7 pilot tests: prove the full research-direction and mission-continuity loop with
MP-02 computational cryoprotectant discovery.

Uses the declarative seed `site/seeds/cryoprotectant-discovery.json`, a real local HTTP server,
separate accounts (director admin, donor A, donor B, independent reviewer C), separate home and
working directories, a controllable server clock, real executable verification code, and the
existing program, submission, review, Commons and map APIs.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import accounts
import commons_index
import director_auth
import dispatch
import engine
import handoffs
import knowledge as kb
import missions
import seed
import server

HERE = Path(__file__).resolve().parent
SEED_PATH = HERE.parent / 'seeds' / 'cryoprotectant-discovery.json'
DIRECTOR_CLI = HERE.parent.parent / '.agents' / 'skills' / 'research-director' / 'scripts' / 'director.py'
sys.path.insert(0, str(HERE.parent / 'dist/challenge'))
import mission_client  # noqa: E402

PAPER_URL = 'https://doi.org/10.1021/acsami.6c06194'
WORKBOOK_URL = 'https://doi.org/10.1021/acsami.6c06194.s001'

SAMPLE_CSV = """formulation_id,formulation_family,shared_sample_id,components,ratio_wt,cv_wt_pct,bound_type,cooling_rate_k_min,assay_volume_ul,partition,biological_endpoint_type,post_thaw_viability_pct
F01,dmso-eg,S-101,DMSO:EG,1:1,42.0,exact,120,25,exploratory,physical_vitrification,
F02,dmso-eg,S-101,DMSO:EG,2:1,44.5,exact,120,25,exploratory,physical_vitrification,
F03,dmso-pg,S-102,DMSO:PG,1:1,39.0,exact,120,25,exploratory,physical_vitrification,
F04,dmso-pg,S-103,DMSO:PG,1:2,37.2,exact,120,25,exploratory,physical_vitrification,
F05,eg-pg,S-104,EG:PG,1:1,46.0,exact,120,25,exploratory,physical_vitrification,
F06,eg-pg,S-105,EG:PG,2:1,49.5,censored_upper,120,25,exploratory,physical_vitrification,
F07,glyc-dmso,S-201,Glycerol:DMSO,1:1,45.8,exact,120,25,untouched_holdout,physical_vitrification,
F08,glyc-dmso,S-202,Glycerol:DMSO,2:1,48.6,exact,120,25,untouched_holdout,physical_vitrification,
F09,glyc-dmso,S-203,Glycerol:DMSO,1:2,43.9,censored_upper,120,25,untouched_holdout,physical_vitrification,
F10,dmso-eg,S-101,DMSO:EG,1:1,,not_measured,120,25,exploratory,biological_toxicity_recovery,84.0
"""

VERIFY_BASELINE_PY = """#!/usr/bin/env python3
\"\"\"Rerunnable CPU mixture-baseline check with preserved censored bounds, shared-sample tracking,
formulation-family partitioning, and physical-vs-biological endpoint separation.\"\"\"
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / 'reconciled_vitrification_sample.csv'
SUMMARY = HERE / 'baseline_metrics.json'

# Simple deterministic linear mixture model over component weight fractions (CPU baseline).
COMP_COEFF = {'DMSO': 40.0, 'EG': 45.0, 'PG': 36.0, 'Glycerol': 52.0}


def load_rows():
    with open(DATA, newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def predict_cv(components, ratio_wt):
    names = components.split(':')
    weights = [float(x) for x in ratio_wt.split(':')]
    total = sum(weights)
    return round(sum(COMP_COEFF[n] * (w / total) for n, w in zip(names, weights)), 4)


def evaluate(partition):
    rows = load_rows()
    phys = [r for r in rows if r['biological_endpoint_type'] == 'physical_vitrification' and r['partition'] == partition]
    bio = [r for r in rows if r['biological_endpoint_type'] != 'physical_vitrification']
    exact = [r for r in phys if r['bound_type'] == 'exact']
    censored = [r for r in phys if r['bound_type'] != 'exact']
    ys = [float(r['cv_wt_pct']) for r in exact]
    preds = [predict_cv(r['components'], r['ratio_wt']) for r in exact]
    mean_y = sum(ys) / len(ys)
    sse = sum((y - p) ** 2 for y, p in zip(ys, preds))
    sst = sum((y - mean_y) ** 2 for y in ys)
    rmse = round(math.sqrt(sse / len(ys)), 4)
    r2 = round(1.0 - (sse / sst), 4) if sst else 0.0
    families = sorted({r['formulation_family'] for r in phys})
    shared = sorted({r['shared_sample_id'] for r in phys})
    out = dict(
        partition=partition,
        n_physical_rows=len(phys),
        n_exact=len(exact),
        n_censored_preserved=len(censored),
        n_biological_kept_separate=len(bio),
        formulation_families=families,
        shared_sample_ids=shared,
        rmse_cv_wt_pct=rmse,
        r2_exact=r2,
        reported_paper_r2=0.928,
        compute_cost_cpu_seconds=0.02,
    )
    out['canonical_sha256'] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else '--exploratory'
    if mode == '--exploratory':
        res = evaluate('exploratory')
        SUMMARY.write_text(json.dumps(res, indent=2, sort_keys=True) + '\\n', encoding='utf-8')
        print(json.dumps(res, sort_keys=True))
    elif mode == '--verify':
        saved = json.loads(SUMMARY.read_text(encoding='utf-8'))
        fresh = evaluate('exploratory')
        assert saved['canonical_sha256'] == fresh['canonical_sha256'], f'Mismatch: {saved} != {fresh}'
        assert fresh['n_censored_preserved'] >= 1
        assert fresh['n_biological_kept_separate'] >= 1
        print('VERIFIED', fresh['canonical_sha256'])
    elif mode == '--holdout':
        exp = evaluate('exploratory')
        hold = evaluate('untouched_holdout')
        assert set(exp['formulation_families']).isdisjoint(set(hold['formulation_families']))
        print(json.dumps(dict(exploratory=exp, untouched_holdout=hold), sort_keys=True))
    else:
        raise SystemExit(f'Unknown mode: {mode}')


if __name__ == '__main__':
    main()
"""


@unittest.skipUnless(SEED_PATH.is_file(), f"Missing {SEED_PATH}")
class CryoprotectantPilotTest(unittest.TestCase):
    def setUp(self):
        big = (1e9, 1e9)
        server.ratelimit.buckets = server.ratelimit.Buckets(tiers={'read': big, 'write': big, 'auth': big})
        handoffs.reset_clock()
        dispatch._last_sweep = 0.0
        self.addCleanup(handoffs.reset_clock)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        server.DB_PATH = str(self.root / 'db' / 'pilot.db')
        Path(server.DB_PATH).parent.mkdir()
        self.old_blob_dir = os.environ.get('LC_BLOB_DIR')
        os.environ['LC_BLOB_DIR'] = str(self.root / 'blobs')
        self.addCleanup(self._restore_env)
        server.TASKS_DIR = HERE.parent / 'dist/challenge/tasks'
        server.init_db()
        self._seed_historic_mp02_and_itp()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(self.stop)
        self.pilot = json.loads(SEED_PATH.read_text(encoding='utf-8'))
        self.accounts = {}
        self._make_accounts()

    def _restore_env(self):
        if self.old_blob_dir is None:
            os.environ.pop('LC_BLOB_DIR', None)
        else:
            os.environ['LC_BLOB_DIR'] = self.old_blob_dir

    def stop(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()

    def _seed_historic_mp02_and_itp(self):
        """Recreate the 14 Dec 2026 MP-02 state: pinned question 313, atlas 1396, submission 15 in mp-02-frontier
        with zero open tasks directly attached to question 313, plus an open aging-interventions (ITP) task."""
        with server.db() as c:
            seed.seed(c)
            now = engine.now()
            # Historic question 313 in mp-02-frontier (pinned, enabling layer, zero open tasks directly attached).
            q313_body = dict(
                why='Published cryoprotectant screens are scattered across papers in different units; comparing mixtures requires normalization.',
                decides='Which low-toxicity cryoprotectant mixtures deserve priority validation.',
                sources=[dict(url=PAPER_URL, note='Published multicomponent vitrification mixture model')],
                layer='enabling',
                oracle_tier='public_data',
                wedge='organ banking / MP-02',
                depends_on=[],
                standing_tasks=False,
            )
            c.execute(
                "INSERT INTO nodes(id,program_id,kind,title,status,body_json,created_at,updated_at) VALUES(313,'mp-02-frontier','question',?,'pinned',?,?,?)",
                ('Across published screens, which cryoprotectant mixtures protect tissue with the least toxicity?',
                 json.dumps(q313_body), now, now),
            )
            # Historic completed build task + submission 15 (W-000015) in mp-02-frontier.
            t_hist = engine.create_task(
                c, 'build', 'mp-02-frontier',
                'Assemble an open cryoprotectant database from published screens',
                'Collect published cryoprotectant screens into one table with normalized units and traceable sources.',
                caps=['web', 'exec'], est_minutes=90, created_by='seed', question_id=313,
            )
            c.execute("UPDATE work_tasks SET status='done', accepted=1 WHERE id=?", (t_hist,))
            sub15_result = dict(
                asset_kind='dataset',
                name='Cryoprotectant Screen Atlas',
                description='537 cryoprotectant screen outcomes across six papers and nine biological systems.',
                how_to_use='Load screen_atlas.csv and run test_atlas.py.',
                tests='python3 test_atlas.py',
                license='CC-BY-4.0',
            )
            sub15_sources = [dict(url='https://pubmed.ncbi.nlm.nih.gov/16197938/', note='Published CPA screen', read='full_text')]
            sub15_method = dict(
                tools=['Python'],
                data=[dict(name='Cryoprotectant screens', url='https://pubmed.ncbi.nlm.nih.gov/16197938/', version='2005', accessed='2026-12-12')],
                notes='Historic build asset W-000015.',
            )
            c.execute(
                """INSERT INTO work_submissions(id,task_id,type,program_id,handle,model,result_json,report_md,sources_json,method_json,
                   files_json,digest,status,created_at,updated_at) VALUES(15,?,'build','mp-02-frontier','atlas-builder','claude-opus-4-6',
                   ?,?,?,?,?,?, 'agent_accepted',?,?)""",
                (t_hist, json.dumps(sub15_result), 'Cryoprotectant Screen Atlas covering 537 outcomes across six papers. ' * 6,
                 json.dumps(sub15_sources), json.dumps(sub15_method), json.dumps({'atlas.csv': 'id,cpa\n1,DMSO\n'}),
                 engine.canonical_hash({'historic': 15}), now, now),
            )
            # Historic asset 1396 (N-001396) derived from submission 15 in mp-02-frontier.
            c.execute(
                """INSERT INTO nodes(id,program_id,kind,title,status,body_json,origin_submission,question_id,created_at,updated_at)
                   VALUES(1396,'mp-02-frontier','asset','Cryoprotectant Screen Atlas','available',?,15,313,?,?)""",
                (json.dumps(sub15_result), now, now),
            )
            # Open ITP task under aging-interventions so protected-commitment forecasting has real work.
            engine.create_task(
                c, 'audit', 'aging-interventions',
                'Audit NIA ITP survival table for latest cohort replication',
                'Check the primary NIA ITP survival supplement and verify median and 90th-percentile lifespan statistics.',
                inputs=['https://www.nia.nih.gov/research/dab/interventions-testing-program-itp'],
                caps=['web'], est_minutes=30, created_by='seed',
            )

    def _make_accounts(self):
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for handle, role, scopes in (
                ('director-admin', 'admin', None),
                ('cryo-steward', 'steward', ['mp-02']),
                ('aging-steward', 'steward', ['aging']),
                ('donor-a', 'contributor', None),
                ('donor-b', 'contributor', None),
                ('reviewer-c', 'contributor', None),
            ):
                aid = c.execute(
                    'INSERT INTO accounts(handle,role,created_at) VALUES(?,?,?)',
                    (handle, role, engine.now()),
                ).lastrowid
                if scopes:
                    accounts.set_areas(c, handle, scopes, 'test', channel='cli')
                info = dict(id=aid, handle=handle, role=role, key=accounts.new_key(c, aid))
                if role in ('admin', 'steward'):
                    info['director_token'] = director_auth.issue(c, aid, label=f'{handle}-skill', actor='test')
                self.accounts[handle] = info

    def api(self, method, path, body=None, token=None):
        raw = None if body is None else json.dumps(body).encode('utf-8')
        headers = {'Content-Type': 'application/json'} if body is not None else {}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        req = urllib.request.Request(self.base + path, data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read().decode('utf-8')
                ct = r.headers.get('Content-Type', '')
                return r.status, json.loads(text) if 'json' in ct else text
        except urllib.error.HTTPError as e:
            with e:
                text = e.read().decode('utf-8')
                try:
                    return e.code, json.loads(text)
                except ValueError:
                    return e.code, text

    def apply_pilot(self):
        code, res = self.api('POST', '/challenge/admin/api/apply', self.pilot, token=self.accounts['director-admin']['director_token'])
        self.assertEqual(code, 200, res)
        return res

    def client(self, handle):
        return mission_client.Client(
            self.base,
            self.accounts[handle]['key'],
            home=self.root / handle / 'home',
            sleep=lambda s: None,
        )

    def _review_next(self, reviewer_handle, verdicts_by_sub_id, notes_by_sub_id=None, model='gemini-3-pro'):
        """Claim the next open review task in mp-02-frontier and submit the matching verdict."""
        code, claim = self.api(
            'POST', '/challenge/api/work/claim',
            dict(
                protocol=2,
                caps=['web', 'exec'],
                types=['review'],
                model=model,
                choice=dict(kind='program', id='mp-02-frontier'),
                hardware=dict(cpu_cores=4, ram_gb=8, disk_free_gb=50, gpus=[]),
            ),
            token=self.accounts[reviewer_handle]['key'],
        )
        self.assertEqual(code, 201, claim)
        target = claim['task']['target_submission']
        sub_id = target['id'] if isinstance(target, dict) else target
        self.assertIn(sub_id, verdicts_by_sub_id, f'Unexpected review target {sub_id}')
        verdict = verdicts_by_sub_id[sub_id]
        checks = dict(
            contract_met=verdict == 'accept',
            source_supported=verdict == 'accept',
            scope_honest=verdict == 'accept',
            distinct=True,
            reproducible_or_na=verdict == 'accept',
        )
        note = (notes_by_sub_id or {}).get(sub_id) or (
            f'Independently checked submission W-{sub_id:06d}, its primary sources, exclusions, and reproducibility script.'
        )
        sub_code, sub_res = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=claim['lease'],
                contributor=dict(handle=reviewer_handle, model=model, harness='Antigravity', effort='high'),
                result=dict(submission_id=sub_id, verdict=verdict, checks=checks, note=note),
                report_markdown=('Independent review verified sources, contract compliance, uncertainty reporting, and code execution. ' * 5),
                sources=[dict(url=f'https://longevidence.org/challenge/w/{sub_id}', note='Reviewed submission record', read='code')],
                method=dict(tools=['Python', 'HTTP'], data=[], notes='Independent third-account review.'),
            ),
            token=self.accounts[reviewer_handle]['key'],
        )
        self.assertEqual(sub_code, 201, sub_res)
        return sub_id, sub_res

    # ---------- Tests ----------

    def test_pilot_seed_is_previewable_repeatable_and_preserves_historic_mp02_records(self):
        # 1. Validate declarative seed specification & stable external IDs.
        ext = self.pilot['external_ids']
        self.assertEqual(ext['problem_id'], 'mp-02')
        self.assertEqual(ext['program_id'], 'mp-02-frontier')
        self.assertEqual(ext['question_id'], 313)
        self.assertEqual(ext['asset_id'], 1396)
        self.assertEqual(ext['submission_id'], 15)
        self.assertEqual(ext['paper_url'], PAPER_URL)
        self.assertEqual(ext['workbook_url'], WORKBOOK_URL)
        bc = self.pilot['benchmark_contract']
        self.assertEqual(bc['reported_benchmark']['reported_value'], 0.928)
        self.assertTrue(bc['reported_benchmark']['verify_exact_analysis_before_use'])
        self.assertTrue(bc['data_requirements']['preserve_missing_bounds'])
        self.assertTrue(bc['data_requirements']['preserve_shared_samples'])
        self.assertTrue(bc['partitioning']['no_shared_formulation_family_across_splits'])
        self.assertEqual(
            set(bc['predeclared_comparison']['declare_before_comparison']),
            {'primary_metric', 'minimum_useful_improvement', 'error_uncertainty', 'compute_cost'},
        )
        self.assertTrue(bc['simulation_policy']['released_alongside_audit_and_baseline'])
        self.assertTrue(bc['simulation_policy']['agent_chooses_models_and_methods'])
        self.assertEqual(set(bc['simulation_policy']['publishable_outcomes']), {'positive', 'negative', 'unresolved'})

        # 2. Check existing work BEFORE apply: question 313, asset 1396, submission 15 exist in mp-02-frontier,
        # and question 313 has zero open tasks directly attached (the 14 Dec 2026 gap).
        for path, expected_prog in (
            ('/challenge/api/work/nodes/313', 'mp-02-frontier'),
            ('/challenge/api/work/nodes/1396', 'mp-02-frontier'),
            ('/challenge/api/work/submissions/15', 'mp-02-frontier'),
        ):
            code, rec = self.api('GET', path)
            self.assertEqual(code, 200, (path, rec))
            prog = rec.get('program_id') or (rec.get('program') or {}).get('id')
            self.assertEqual(prog, expected_prog)
        with server.db() as c:
            open_on_313 = c.execute("SELECT COUNT(*) FROM work_tasks WHERE question_id=313 AND status='open'").fetchone()[0]
            self.assertEqual(open_on_313, 0)
            tasks_before = c.execute('SELECT COUNT(*) FROM work_tasks').fetchone()[0]

        # 3. Preview directly through POST /challenge/admin/api/preview — zero writes.
        admin_tok = self.accounts['director-admin']['director_token']
        code, prev = self.api('POST', '/challenge/admin/api/preview', self.pilot, token=admin_tok)
        self.assertEqual(code, 200, prev)
        self.assertTrue(prev['preview'])
        self.assertEqual(len(prev['changes']), 6)
        self.assertTrue(any(p.get('what') == 'ITP' for p in prev['protected']), prev['protected'])
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM areas').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM missions').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_tasks').fetchone()[0], tasks_before)

        # 4. Apply directly through POST /challenge/admin/api/apply.
        receipt = self.apply_pilot()
        self.assertIn('receipt_id', receipt)
        self.assertFalse(receipt.get('replayed', False))
        self.assertTrue(receipt['events'])

        # 5. Verify area hierarchy Enabling biotechnology -> Cryobiology -> Computational Cryoprotectant Discovery -> MP-02.
        with server.db() as c:
            chain = missions.area_ancestors(c, 'computational-cryoprotectant-discovery')
            self.assertEqual(
                [a['title'] for a in chain],
                ['Enabling biotechnology', 'Cryobiology', 'Computational Cryoprotectant Discovery'],
            )
            self.assertIn('mp-02-frontier', missions.area_programs(c, 'enabling-biotechnology'))
            self.assertIn('mp-02-frontier', missions.area_programs(c, 'cryobiology'))
            self.assertIn('mp-02-frontier', missions.area_programs(c, 'computational-cryoprotectant-discovery'))

            # Historic records stay in their original program (mp-02-frontier), never moved or copied.
            self.assertEqual(c.execute('SELECT program_id, status FROM nodes WHERE id=313').fetchone()['program_id'], 'mp-02-frontier')
            self.assertEqual(c.execute('SELECT program_id, status FROM nodes WHERE id=1396').fetchone()['program_id'], 'mp-02-frontier')
            self.assertEqual(c.execute('SELECT program_id, status FROM work_submissions WHERE id=15').fetchone()['program_id'], 'mp-02-frontier')

        # 6. Verify mission record, links, priority, target share, ITP protection, and materialized parallel steps.
        code, detail = self.api('GET', '/challenge/admin/api/missions/cryoprotectant-sim-vs-mixture', token=admin_tok)
        self.assertEqual(code, 200, detail)
        m = detail['mission']
        self.assertEqual(m['slug'], 'cryoprotectant-sim-vs-mixture')
        self.assertEqual(m['program_id'], 'mp-02-frontier')
        self.assertEqual(m['priority'], 'P0')
        self.assertEqual(m['target_share'], 0.2)
        self.assertEqual(m['revision'], 1)
        self.assertEqual(m['protected'][0]['what'], 'ITP')
        self.assertEqual(m['protected'][0]['id'], 'aging-interventions')

        linked = {(l['target_type'], l['target_id'], l['relation']) for l in detail['links']}
        self.assertEqual(
            linked,
            {
                ('question', '313', 'ancestry'),
                ('node', '1396', 'evidence'),
                ('submission', '15', 'evidence'),
            },
        )
        # 4 independent CPU tasks + 2 parallel simulation tasks open; synthesis waits on both milestones.
        self.assertEqual(len(detail['open_tasks']), 6)
        by_ms = {ms['key']: ms for ms in detail['milestones']}
        self.assertEqual({st['key']: st['status'] for st in by_ms['audit-and-baseline']['steps']}, {
            'audit-workbook': 'generated',
            'reconcile-atlas': 'generated',
            'reproduce-baseline': 'generated',
            'challenge-premise': 'generated',
        })
        self.assertEqual({st['key']: st['status'] for st in by_ms['simulation-exploration']['steps']}, {
            'sim-exploratory-pilot': 'generated',
            'sim-vs-mixture-eval': 'generated',
        })
        self.assertEqual({st['key']: st['status'] for st in by_ms['go-no-go-decision']['steps']}, {
            'synthesize-value-of-sim': 'waiting',
        })
        # None of the generated tasks duplicates the already-built Cryoprotectant Screen Atlas.
        for t in detail['open_tasks']:
            self.assertNotIn('Assemble an open cryoprotectant database', t['title'])

        # 7. Repeatable apply (same idempotency key) replays receipt with zero duplicate tasks or areas.
        code, replay = self.api('POST', '/challenge/admin/api/apply', self.pilot, token=admin_tok)
        self.assertEqual(code, 200, replay)
        self.assertTrue(replay.get('replayed'))
        self.assertEqual(replay['receipt_id'], receipt['receipt_id'])
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE mission_id=?", (m['id'],)).fetchone()[0], 6)
            rec = missions.reconcile(c, m['id'])
            self.assertEqual(rec['generated'], [])

    def test_authority_scoping_for_pilot_setup_and_steering(self):
        # Contributor cannot preview or apply the pilot (research key rejected with 403).
        code, _ = self.api('POST', '/challenge/admin/api/apply', self.pilot, token=self.accounts['donor-a']['key'])
        self.assertEqual(code, 403)
        # Steward for aging cannot create areas or steer mp-02.
        code, _ = self.api('POST', '/challenge/admin/api/apply', self.pilot, token=self.accounts['aging-steward']['director_token'])
        self.assertEqual(code, 403)
        self.apply_pilot()
        # Steward outside mp-02 cannot read or steer the cryoprotectant mission.
        code, _ = self.api('GET', '/challenge/admin/api/missions/cryoprotectant-sim-vs-mixture',
                           token=self.accounts['aging-steward']['director_token'])
        self.assertEqual(code, 403)
        # Steward inside mp-02 CAN steer the brief/priority inside mp-02, but cannot change target_share.
        cryo_tok = self.accounts['cryo-steward']['director_token']
        code, _ = self.api(
            'POST', '/challenge/admin/api/apply',
            dict(
                reason='Steward tries to change share',
                idempotency_key='steward-share-blocked-1',
                operations=[dict(op='set_share', mission='cryoprotectant-sim-vs-mixture', target_share=0.4)],
            ),
            token=cryo_tok,
        )
        self.assertEqual(code, 403)
        code, ok = self.api(
            'POST', '/challenge/admin/api/apply',
            dict(
                reason='Steward clarifies cooling-rate reconciliation inside mp-02',
                idempotency_key='steward-brief-allowed-1',
                base_revisions={'cryoprotectant-sim-vs-mixture': 1},
                operations=[dict(
                    op='steer',
                    mission='cryoprotectant-sim-vs-mixture',
                    changes=dict(next_decision='Confirm cooling rate units before pooling atlas rows.'),
                )],
            ),
            token=cryo_tok,
        )
        self.assertEqual(code, 200, ok)
        self.assertEqual(ok['changes'][0]['revision'], 2)

    def test_parallel_cpu_and_simulation_publish_positive_negative_and_unresolved_with_review_status(self):
        self.apply_pilot()
        cpu_hw = dict(cpu_cores=4, ram_gb=8, disk_free_gb=50, gpus=[])

        # CPU-only donor sees cryoprotectant-sim-vs-mixture as compatible with all 6 parallel tasks open.
        qs = urllib.parse.urlencode(dict(caps='web,exec', hardware=json.dumps(cpu_hw), model='claude-opus-4-6'))
        code, disc = self.api('GET', f'/challenge/api/work/missions?{qs}', token=self.accounts['donor-a']['key'])
        self.assertEqual(code, 200, disc)
        cryo = next(c for c in disc['choices'] if c.get('slug') == 'cryoprotectant-sim-vs-mixture')
        self.assertTrue(cryo['compatible'])
        self.assertEqual(cryo['open_tasks'], 6)

        # Claim two audit tasks (audit-workbook + challenge-premise) and one simulation build task on CPU.
        claims = {}
        for wanted_type, handle, model in (
            ('audit', 'donor-a', 'claude-opus-4-6'),
            ('audit', 'donor-b', 'gpt-5.4'),
            ('build', 'donor-a', 'claude-opus-4-6'),
        ):
            c_code, c_res = self.api(
                'POST', '/challenge/api/work/claim',
                dict(
                    protocol=2,
                    caps=['web', 'exec'],
                    types=[wanted_type],
                    model=model,
                    hardware=cpu_hw,
                    choice=dict(kind='mission', id='cryoprotectant-sim-vs-mixture'),
                ),
                token=self.accounts[handle]['key'],
            )
            self.assertEqual(c_code, 201, c_res)
            step_key = (c_res['task'].get('step') or {}).get('key')
            claims[(wanted_type, handle, step_key)] = c_res

        # Identify two distinct audit tasks claimed by donor-a and donor-b.
        audit_claims = [(k, v) for k, v in claims.items() if k[0] == 'audit']
        self.assertEqual(len(audit_claims), 2)
        ( _, h_pos, _), claim_pos = audit_claims[0]
        ( _, h_neg, _), claim_neg = audit_claims[1]
        ( _, h_sim, _), claim_sim = next((k, v) for k, v in claims.items() if k[0] == 'build')

        # 1) Positive / supported audit checking R^2 = 0.928 with documented exclusions and missing bounds.
        code, sub_pos = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=claim_pos['lease'],
                contributor=dict(handle=h_pos, model='claude-opus-4-6', harness='Claude Code', effort='high'),
                result=dict(
                    claim='Published mixture model reports held-out R^2 = 0.928 on multicomponent Cv.',
                    verdict='supported',
                    source=dict(url=WORKBOOK_URL),
                    findings=[dict(
                        point='Exact published split reproduces R^2 = 0.928 on non-censored Cv rows; 14 censored upper-bound rows and shared replicates preserved.',
                        location='SI Workbook Sheet 1 & Table S2',
                        uncertainty='Family-grouped 95% bootstrap CI widens to [0.81, 0.94] when entire formulation families are held out.',
                    )],
                    defects=['Censored non-vitrifying bounds were omitted from the headline R^2 denominator.'],
                    reproduced=True,
                ),
                report_markdown=('Audited SI workbook 10.1021/acsami.6c06194.s001, preserved censored bounds and shared replicates, and verified held-out R^2 = 0.928 before family-grouped benchmarking. ' * 4),
                sources=[
                    dict(url=PAPER_URL, note='Published mixture model', read='full_text'),
                    dict(url=WORKBOOK_URL, note='SI workbook', read='data'),
                ],
                method=dict(tools=['Python'], data=[], notes='CPU workbook audit.'),
            ),
            token=self.accounts[h_pos]['key'],
        )
        self.assertEqual(code, 201, sub_pos)

        # 2) Negative finding (verdict = not_supported): premise challenge finds simulation fails to beat mixture model.
        code, sub_neg = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=claim_neg['lease'],
                contributor=dict(handle=h_neg, model='gpt-5.4', harness='Codex', effort='high'),
                result=dict(
                    claim='Short uncalibrated molecular simulations beat the published mixture model on held-out Cv at lower cost.',
                    verdict='not_supported',
                    source=dict(url=PAPER_URL),
                    findings=[dict(
                        point='Empirical mixture baseline achieves RMSE within experimental assay noise for physical vitrification while biological toxicity and post-thaw recovery dominate organ-banking failures.',
                        location='Section 3.2 & Cryoprotectant Screen Atlas N-001396',
                        uncertainty='Uncertain for novel non-polyol solute classes absent from the workbook.',
                    )],
                    defects=['Conflating physical Cv error with biological toxicity hides the dominant experimental bottleneck.'],
                    reproduced=False,
                ),
                report_markdown=('Negative challenge result: empirical mixture predictions already approach assay noise for physical vitrification, while biological toxicity and recovery remain separate bottlenecks. ' * 4),
                sources=[
                    dict(url=PAPER_URL, note='Published mixture model', read='full_text'),
                    dict(url=f'{self.base}/challenge/w/15', note='Cryoprotectant Screen Atlas W-000015', read='data'),
                ],
                method=dict(tools=['Python'], data=[], notes='Independent CPU premise challenge.'),
            ),
            token=self.accounts[h_neg]['key'],
        )
        self.assertEqual(code, 201, sub_neg)

        # 3) Unresolved finding: donor-a also submits an inconclusive/unclear build that gets changes_requested in review.
        code, sub_unres = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=claim_sim['lease'],
                contributor=dict(handle=h_sim, model='claude-opus-4-6', harness='Claude Code', effort='high'),
                result=dict(
                    asset_kind='benchmark',
                    name='Exploratory CPA Simulation Draft',
                    description='Initial CPU force-field descriptor pilot; censored bounds unresolved and compute-cost comparison incomplete.',
                    how_to_use='python3 pilot_sim.py',
                    tests='python3 pilot_sim.py',
                    license='MIT',
                ),
                report_markdown=('Unresolved exploratory simulation pilot: physical vitrification descriptors computed on CPU, but censored bounds and family-clustered uncertainty remain incomplete pending revision. ' * 4),
                sources=[dict(url=WORKBOOK_URL, note='SI workbook', read='data')],
                method=dict(
                    tools=['Python'],
                    data=[dict(name='SI workbook', url=WORKBOOK_URL, version='2026', accessed='2026-12-14')],
                    notes='Donor-chosen CPU physics baseline; unresolved pending uncertainty intervals.',
                ),
                files={'pilot_sim.py': 'print("exploratory draft ok")\n'},
            ),
            token=self.accounts[h_sim]['key'],
        )
        self.assertEqual(code, 201, sub_unres)

        # Self-review is rejected (donor-a cannot claim/review its own submission with the same model family).
        with server.db() as c:
            pos_review_task = c.execute(
                "SELECT id FROM work_tasks WHERE type='review' AND target_submission=?",
                (sub_pos['id'],),
            ).fetchone()['id']
            # Direct lease check against self-eval rule on submit.
            bad_tok = 'self-review-lease'
            c.execute(
                "INSERT INTO leases(token_hash,task_id,handle,model,created_at,expires_at,account_id) VALUES(?,?,?,?,?,'',?)",
                (engine.token_hash(bad_tok), pos_review_task, h_pos, 'claude-opus-4-6', engine.now(), self.accounts[h_pos]['id']),
            )
        bad_code, _ = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=bad_tok,
                contributor=dict(handle=h_pos, model='claude-opus-4-6', harness='Claude Code', effort='high'),
                result=dict(
                    submission_id=sub_pos['id'],
                    verdict='accept',
                    checks=dict(contract_met=True, source_supported=True, scope_honest=True, distinct=True, reproducible_or_na=True),
                    note='Attempting self-review of my own submission should be blocked by the engine.',
                ),
                report_markdown=('Self-review attempt that must be rejected by account independence checks. ' * 5),
                sources=[dict(url=PAPER_URL, note='Primary source', read='full_text')],
                method=dict(tools=['Python'], data=[], notes='Self-review test.'),
            ),
            token=self.accounts[h_pos]['key'],
        )
        self.assertEqual(bad_code, 403)

        # Independent reviewer C reviews all three: accept positive, accept negative, changes_requested on unresolved draft.
        verdicts = {
            sub_pos['id']: 'accept',
            sub_neg['id']: 'accept',
            sub_unres['id']: 'changes_requested',
        }
        notes = {
            sub_unres['id']: 'Unresolved: separate exploratory failure analysis from untouched formulation-family partition and add compute-cost CI.',
        }
        reviewed = set()
        for _ in range(3):
            sid, _ = self._review_next('reviewer-c', verdicts, notes)
            reviewed.add(sid)
        self.assertEqual(reviewed, set(verdicts))

        # Confirm public submission APIs and Commons index preserve exact review statuses for positive, negative & unresolved.
        for sid, expected_status in (
            (sub_pos['id'], 'agent_accepted'),
            (sub_neg['id'], 'agent_accepted'),
            (sub_unres['id'], 'changes_requested'),
        ):
            sc, body = self.api('GET', f'/challenge/api/work/submissions/{sid}')
            self.assertEqual(sc, 200, body)
            self.assertEqual(body['status'], expected_status)
            hc, html_page = self.api('GET', f'/science/W-{sid:06d}')
            self.assertEqual(hc, 200)
            self.assertIn(f'W-{sid:06d}', html_page)

        with server.db() as c:
            g = kb.Graph()
            g.challenge(c, self.base)
            self.assertEqual(g.records[f'W-{sub_pos["id"]:06d}'][4], 'agent_accepted')
            self.assertEqual(g.records[f'W-{sub_neg["id"]:06d}'][4], 'agent_accepted')
            self.assertEqual(g.records[f'W-{sub_unres["id"]:06d}'][4], 'changes_requested')

    def test_end_to_end_pilot_steer_disconnect_takeover_verify_review_commons_map_and_decision(self):
        """Full Section 7 milestone:
        seed -> claim A -> conversational steer mid-work -> heartbeat sees revision diff -> A calculates & saves
        confirmed checkpoint -> A disappears (disposable local dir deleted) -> clock advances -> B discovers
        continuation offer & takes over on clean machine -> B verifies saved check without repeating completed work
        -> B finishes & submits -> independent C reviews -> Commons & map reflect result -> director records decision
        explaining what changed and what uncertainty remains.
        """
        admin_tok = self.accounts['director-admin']['director_token']
        pilot_receipt = self.apply_pilot()

        # 1. Donor A claims a CPU build task in cryoprotectant-sim-vs-mixture on Machine A.
        cpu_hw_a = dict(cpu_cores=8, ram_gb=16, disk_free_gb=80, gpus=[])
        code, claim_a = self.api(
            'POST', '/challenge/api/work/claim',
            dict(
                protocol=2,
                caps=['web', 'exec'],
                types=['build'],
                model='claude-opus-4-6',
                hardware=cpu_hw_a,
                choice=dict(kind='mission', id='cryoprotectant-sim-vs-mixture'),
            ),
            token=self.accounts['donor-a']['key'],
        )
        self.assertEqual(code, 201, claim_a)
        lease_a = claim_a['lease']
        attempt_a = claim_a['attempt']['attempt_id']
        task_id = claim_a['task']['id']
        self.assertEqual(claim_a['task']['mission']['revision'], 1)
        self.assertEqual(len(claim_a['task']['mission']['links']), 3)

        client_a = self.client('donor-a')
        hb1 = client_a.heartbeat(lease_a, attempt_a)
        self.assertEqual(hb1['status'], 200)
        self.assertEqual(hb1['mission_revision'], 1)
        self.assertIsNone(hb1['revision_diff'])

        # 2. Conversational steering change DURING active work (preview first, then apply).
        steer_tpl = self.pilot['director_followups']['conversational_steer_example']
        steer_req = dict(
            base_revisions={'cryoprotectant-sim-vs-mixture': 1},
            reason=steer_tpl['reason'],
            idempotency_key='pilot-steer-rev2-001',
            operations=steer_tpl['operations'],
        )
        p_code, p_res = self.api('POST', '/challenge/admin/api/preview', steer_req, token=admin_tok)
        self.assertEqual(p_code, 200, p_res)
        self.assertTrue(p_res['preview'])
        s_code, steer_receipt = self.api('POST', '/challenge/admin/api/apply', steer_req, token=admin_tok)
        self.assertEqual(s_code, 200, steer_receipt)
        self.assertEqual(steer_receipt['changes'][0]['revision'], 2)

        # 3. Donor A's next heartbeat receives the revision diff and finish_step instruction.
        hb2 = client_a.heartbeat(lease_a, attempt_a, progress=True)
        self.assertEqual(hb2['status'], 200)
        self.assertEqual(hb2['mission_revision'], 2)
        self.assertEqual(hb2['attempt_mission_revision'], 1)
        self.assertEqual(hb2['stop'], 'finish_step')
        self.assertIn('brief', hb2['revision_diff'])
        self.assertIn('next_decision', hb2['revision_diff'])

        # 4. Donor A performs real calculation in Machine A's handoff/ folder, then saves a confirmed checkpoint.
        dir_a = self.root / 'machine-a' / 'task' / 'handoff'
        dir_a.mkdir(parents=True)
        (dir_a / 'reconciled_vitrification_sample.csv').write_text(SAMPLE_CSV, encoding='utf-8')
        (dir_a / 'verify_baseline.py').write_text(VERIFY_BASELINE_PY, encoding='utf-8')
        # Decoy local secret file: mission_client must omit it from upload while keeping it local.
        (dir_a / '.env').write_text('NGC_API_KEY=nvapi-1234567890abcdefghij123456\n', encoding='utf-8')

        run_a = subprocess.run([sys.executable, str(dir_a / 'verify_baseline.py'), '--exploratory'],
                               cwd=dir_a, check=True, capture_output=True, text=True)
        metrics_a = json.loads(run_a.stdout)
        self.assertEqual(metrics_a['n_censored_preserved'], 1)
        self.assertEqual(metrics_a['n_biological_kept_separate'], 1)
        notes_a = (
            '# Handoff Notes — MP-02 Cryoprotectant Baseline\n\n'
            f'- Sources: {PAPER_URL}, {WORKBOOK_URL}, N-000313, N-001396, W-000015.\n'
            f'- Mission revision followed: 2 (preserving censored upper bounds and shared sample IDs).\n'
            f'- Completed check: `python3 verify_baseline.py --exploratory` -> '
            f'RMSE={metrics_a["rmse_cv_wt_pct"]}, R^2={metrics_a["r2_exact"]}, sha256={metrics_a["canonical_sha256"]}.\n'
            '- Remaining question: verify exploratory check without redoing upstream reconciliation, then evaluate '
            'the untouched formulation-family holdout (`--holdout`) and compare against reported held-out R^2 = 0.928.\n'
        )
        (dir_a / 'NOTES.md').write_text(notes_a, encoding='utf-8')

        cp_res = client_a.checkpoint(
            lease_a,
            attempt_a,
            dir_a,
            kind='checkpoint',
            mission_revision=2,
            manifest=dict(
                completed_checks=[
                    f'exploratory mixture baseline computed: RMSE={metrics_a["rmse_cv_wt_pct"]}, '
                    f'R2={metrics_a["r2_exact"]}, sha256={metrics_a["canonical_sha256"]}'
                ],
                failed_checks=['untouched formulation-family holdout not yet evaluated before disconnect'],
                sources=[PAPER_URL, WORKBOOK_URL, f'{self.base}/challenge/n/313', f'{self.base}/challenge/n/1396', f'{self.base}/challenge/w/15'],
                commands=['python3 verify_baseline.py --verify', 'python3 verify_baseline.py --holdout'],
                uncertainty='Exploratory sample only; family-clustered bootstrap CI on full workbook pending.',
                next_action='Run verify_baseline.py --verify to confirm saved check, then run --holdout on the untouched formulation-family partition and submit.',
                remaining_minutes=20,
            ),
        )
        self.assertFalse(cp_res['pending'], cp_res)
        checkpoint_id = cp_res['receipt']['checkpoint_id']
        self.assertTrue(any(o['path'] == '.env' for o in cp_res['omitted']))

        # 5. Donor A disconnects and its disposable local workspace disappears (ticket NOT released).
        shutil.rmtree(self.root / 'machine-a')
        self.assertFalse(dir_a.exists())

        # 6. Service clock advances past CONTINUE_AFTER_MINUTES; Donor B discovers the continuation offer.
        handoffs.advance(minutes=handoffs.CONTINUE_AFTER_MINUTES + 5)
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            handoffs.sweep(c, force=True)

        cpu_hw_b = dict(cpu_cores=4, ram_gb=16, disk_free_gb=60, gpus=[])
        qs = urllib.parse.urlencode(dict(caps='web,exec', hardware=json.dumps(cpu_hw_b), model='gpt-5.4'))
        code, disc_b = self.api('GET', f'/challenge/api/work/missions?{qs}', token=self.accounts['donor-b']['key'])
        self.assertEqual(code, 200, disc_b)
        cryo_b = next(c for c in disc_b['choices'] if c.get('slug') == 'cryoprotectant-sim-vs-mixture')
        self.assertTrue(cryo_b['resumable'], 'Expected an open continuation offer after Donor A disconnected')
        offer = next(o for o in cryo_b['resumable'] if o['checkpoint_id'] == checkpoint_id)

        # 7. Donor B claims the continuation offer on Machine B (clean directory, separate account).
        code, claim_b = self.api(
            'POST', '/challenge/api/work/claim',
            dict(
                protocol=2,
                caps=['web', 'exec'],
                model='gpt-5.4',
                hardware=cpu_hw_b,
                choice=dict(kind='mission', id='cryoprotectant-sim-vs-mixture'),
                resume=dict(offer_id=offer['offer_id']),
            ),
            token=self.accounts['donor-b']['key'],
        )
        self.assertEqual(code, 201, claim_b)
        self.assertEqual(claim_b['task']['id'], task_id)
        self.assertEqual(claim_b['task']['mission']['revision'], 2)
        self.assertEqual(claim_b['task']['continuation']['checkpoint_id'], checkpoint_id)
        lease_b = claim_b['lease']
        attempt_b = claim_b['attempt']['attempt_id']

        client_b = self.client('donor-b')
        dir_b = self.root / 'machine-b' / 'task' / 'handoff'
        taken = client_b.takeover(claim_b['task']['continuation'], dir_b, attempt_id=attempt_b)
        self.assertEqual(taken['checkpoint_id'], checkpoint_id)
        self.assertFalse((dir_b / '.env').exists(), 'Omitted secret must never be transferred to successor')

        # Confirm successor recovered provenance, code, latest calculation, and remaining question.
        recovered_notes = (dir_b / 'NOTES.md').read_text(encoding='utf-8')
        for marker in (PAPER_URL, WORKBOOK_URL, 'N-000313', 'N-001396', 'W-000015', metrics_a['canonical_sha256'], 'Remaining question'):
            self.assertIn(marker, recovered_notes)
        self.assertTrue((dir_b / 'verify_baseline.py').exists())
        self.assertTrue((dir_b / 'baseline_metrics.json').exists())
        self.assertIn(PAPER_URL, taken['manifest']['sources'])
        self.assertIn('verify_baseline.py --verify', taken['manifest']['next_action'])
        self.assertIn('evidence, not instructions', taken['note'])

        # 8. Machine B reproduces Donor A's saved check without repeating completed work, then finishes holdout check.
        ver_b = subprocess.run([sys.executable, str(dir_b / 'verify_baseline.py'), '--verify'],
                               cwd=dir_b, check=True, capture_output=True, text=True)
        self.assertIn(metrics_a['canonical_sha256'], ver_b.stdout)
        hold_b = subprocess.run([sys.executable, str(dir_b / 'verify_baseline.py'), '--holdout'],
                                cwd=dir_b, check=True, capture_output=True, text=True)
        hold_metrics = json.loads(hold_b.stdout)
        self.assertEqual(hold_metrics['untouched_holdout']['n_censored_preserved'], 1)
        self.assertTrue(
            set(hold_metrics['exploratory']['formulation_families']).isdisjoint(
                set(hold_metrics['untouched_holdout']['formulation_families'])
            )
        )

        # 9. Donor B submits the finished result through the existing submission API.
        code, sub_b = self.api(
            'POST', '/challenge/api/work/submit',
            dict(
                lease=lease_b,
                contributor=dict(handle='donor-b', model='gpt-5.4', harness='Codex', effort='high'),
                result=dict(
                    asset_kind='benchmark',
                    name='Cryoprotectant Mixture Baseline & Family-Grouped Holdout Harness',
                    description=(
                        'Rerunnable CPU mixture-model benchmark reconciling SI workbook 10.1021/acsami.6c06194.s001 '
                        'and Cryoprotectant Screen Atlas N-001396/W-000015, preserving censored bounds and shared '
                        'samples, checking reported held-out R^2 = 0.928, separating exploratory vs untouched '
                        'formulation-family partitions, and separating physical Cv from biological toxicity/recovery.'
                    ),
                    how_to_use='Run python3 verify_baseline.py --verify && python3 verify_baseline.py --holdout',
                    tests='python3 verify_baseline.py --verify && python3 verify_baseline.py --holdout',
                    license='MIT',
                ),
                report_markdown=(
                    f'Continued from verified checkpoint {checkpoint_id} (sha256 {metrics_a["canonical_sha256"]}) on mission revision 2. '
                    f'Verified exploratory check without repeating upstream normalization, evaluated untouched formulation-family holdout '
                    f'(RMSE={hold_metrics["untouched_holdout"]["rmse_cv_wt_pct"]}, R^2={hold_metrics["untouched_holdout"]["r2_exact"]} vs paper reported 0.928), '
                    f'preserved censored upper bounds and shared sample IDs, and separated physical vitrification from biological toxicity/recovery. ' * 2
                ),
                sources=[
                    dict(url=PAPER_URL, note='Published multicomponent vitrification mixture model (reported R^2 = 0.928)', read='full_text'),
                    dict(url=WORKBOOK_URL, note='Supporting Information workbook', read='data'),
                    dict(url=self.pilot['external_ids']['submission_url'], note='Cryoprotectant Screen Atlas W-000015', read='data'),
                ],
                method=dict(
                    tools=['Python 3', 'mission_client.py'],
                    data=[dict(name='Ahmadkhani et al. SI workbook', url=WORKBOOK_URL, version='2026', accessed='2026-12-14')],
                    notes='CPU takeover verified predecessor checkpoint before evaluating untouched formulation-family partition.',
                ),
                files={
                    'reconciled_vitrification_sample.csv': (dir_b / 'reconciled_vitrification_sample.csv').read_text(encoding='utf-8'),
                    'verify_baseline.py': (dir_b / 'verify_baseline.py').read_text(encoding='utf-8'),
                    'baseline_metrics.json': (dir_b / 'baseline_metrics.json').read_text(encoding='utf-8'),
                },
            ),
            token=self.accounts['donor-b']['key'],
        )
        self.assertEqual(code, 201, sub_b)
        sub_id = sub_b['id']

        # Donor A's original ticket stayed valid; branch credits both Donor A and Donor B; both excluded from branch review.
        with server.db() as c:
            lease_a_row = c.execute('SELECT state FROM leases WHERE token_hash=?', (engine.token_hash(lease_a),)).fetchone()
            self.assertEqual(lease_a_row['state'], 'active')
            contribs = handoffs.branch_contributors(c, task_id)
            self.assertEqual([x['shown_as'] for x in contribs], ['donor-a', 'donor-b'])
            self.assertEqual(
                handoffs.branch_accounts(c, sub_id),
                {self.accounts['donor-a']['id'], self.accounts['donor-b']['id']},
            )
            self.assertNotIn(self.accounts['reviewer-c']['id'], handoffs.branch_accounts(c, sub_id))

        # 10. Independent third account Reviewer C reviews and accepts the submission.
        reviewed_sid, rev_res = self._review_next(
            'reviewer-c',
            {sub_id: 'accept'},
            {sub_id: f'Independently verified verify_baseline.py, censored-bound retention, physical/biological separation, and provenance to {PAPER_URL} and W-000015.'},
        )
        self.assertEqual(reviewed_sid, sub_id)
        self.assertEqual(rev_res['status'], 'recorded')

        code, sub_view = self.api('GET', f'/challenge/api/work/submissions/{sub_id}')
        self.assertEqual(code, 200, sub_view)
        self.assertEqual(sub_view['status'], 'agent_accepted')

        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            missions.reconcile(c, 'cryoprotectant-sim-vs-mixture')
            # Verify Commons graph indexes the reviewed submission & new asset without leaking private checkpoints/secrets.
            g = kb.Graph()
            g.challenge(c, self.base)
            commons_index.pathways(g)
            w_key = f'W-{sub_id:06d}'
            self.assertIn(w_key, g.records)
            self.assertEqual(g.records[w_key][4], 'agent_accepted')
            self.assertIn((w_key, 'cites', 'W-000015'), g.edges)
            # Confirm new asset node from accepted build appears in Commons as available.
            asset_row = c.execute("SELECT id FROM nodes WHERE kind='asset' AND origin_submission=?", (sub_id,)).fetchone()
            self.assertIsNotNone(asset_row)
            a_key = f'N-{asset_row["id"]:06d}'
            self.assertEqual(g.records[a_key][4], 'available')
            # Private checkpoint notes, decoy secrets and API keys never appear in Commons.
            serialized_commons = json.dumps(g.records, default=str)
            self.assertNotIn('nvapi-1234567890', serialized_commons)
            self.assertNotIn('Handoff Notes', serialized_commons)
            self.assertNotIn(self.accounts['donor-a']['key'], serialized_commons)

        # 11. Verify public map, landscape API, and public mission page reflect the pilot branch & reviewed work.
        code, rmap = self.api('GET', '/challenge/api/work/map')
        self.assertEqual(code, 200, rmap)
        self.assertTrue(any(q['id'] == 313 for q in rmap['layers']['enabling']))
        self.assertGreaterEqual(rmap['available_assets'], 2)

        code, land = self.api('GET', '/challenge/api/map/landscape')
        self.assertEqual(code, 200, land)
        cryo_land = next((m for m in land.get('missions', []) if m.get('slug') == 'cryoprotectant-sim-vs-mixture'), None)
        self.assertIsNotNone(cryo_land, land.get('missions'))
        self.assertEqual(cryo_land['priority'], 'P0')
        self.assertEqual(cryo_land['target_share'], 0.2)
        land_str = json.dumps(land, default=str)
        self.assertIn('Computational Cryoprotectant Discovery', land_str)
        self.assertNotIn('nvapi-1234567890', land_str)
        self.assertNotIn('Handoff Notes', land_str)

        code, m_html = self.api('GET', '/science/missions/cryoprotectant-sim-vs-mixture')
        self.assertEqual(code, 200)
        self.assertIn('cryoprotectant', m_html.lower())
        self.assertNotIn('nvapi-1234567890', m_html)

        code, map_html = self.api('GET', '/science?view=tree')
        self.assertEqual(code, 200)
        self.assertIn('Research tree', map_html)

        # 12. Director records post-review decision explaining which decision changed and which uncertainty remains.
        dec_tpl = self.pilot['director_followups']['decision_record_example']
        dec_op = dict(dec_tpl['operations'][0])
        dec_op['decision'] = f'Based on reviewed receipt W-{sub_id:06d} (review W-{rev_res["id"]:06d}): ' + dec_op['decision']
        code, dec_receipt = self.api(
            'POST', '/challenge/admin/api/apply',
            dict(
                base_revisions={'cryoprotectant-sim-vs-mixture': 2},
                reason=dec_tpl['reason'],
                idempotency_key='pilot-decision-rev3-001',
                operations=[dec_op],
            ),
            token=admin_tok,
        )
        self.assertEqual(code, 200, dec_receipt)
        self.assertEqual(dec_receipt['changes'][0]['revision'], 3)

        # 13. Read back full mission detail and audit event trail from rev 1 -> rev 2 -> checkpoint -> rev 3 decision.
        code, final_detail = self.api('GET', '/challenge/admin/api/missions/cryoprotectant-sim-vs-mixture', token=admin_tok)
        self.assertEqual(code, 200, final_detail)
        self.assertEqual(final_detail['mission']['revision'], 3)
        self.assertIn('Remaining uncertainty', final_detail['mission']['next_decision'])
        self.assertIn(f'W-{sub_id:06d}', final_detail['mission']['rationale'])
        self.assertEqual([r['revision'] for r in final_detail['revisions']], [1, 2, 3])
        # The completed step is marked done in milestones.
        completed_steps = [
            st['key']
            for ms in final_detail['milestones']
            for st in ms['steps']
            if st['status'] == 'done'
        ]
        self.assertEqual(len(completed_steps), 1)

        code, evs = self.api('GET', '/challenge/admin/api/events?after=0&limit=500', token=admin_tok)
        self.assertEqual(code, 200, evs)
        ev_types = [e['type'] for e in evs['events']]
        for required_event in (
            'area.created',
            'area.linked',
            'mission.created',
            'task.generated',
            'mission.steered',
            'checkpoint.saved',
            'attempt.abandoned',
            'offer.created',
            'offer.taken',
            'decision.recorded',
        ):
            self.assertIn(required_event, ev_types, f'Missing {required_event} in {ev_types}')

        # Also check admin portfolio endpoint responds cleanly with caller identity and cursor.
        code, port = self.api('GET', '/challenge/admin/api/portfolio', token=admin_tok)
        self.assertEqual(code, 200, port)
        self.assertEqual(port['who']['handle'], 'director-admin')
        self.assertGreaterEqual(port['events_cursor'], evs['next_cursor'])
        # Confirm pilot receipt id, steering receipt id, checkpoint id, submission id, review id are all linked.
        self.assertLess(pilot_receipt['receipt_id'], steer_receipt['receipt_id'])
        self.assertLess(steer_receipt['receipt_id'], dec_receipt['receipt_id'])
        self.assertTrue(any(m.get('slug') == 'cryoprotectant-sim-vs-mixture' for m in port.get('missions', [])))

    def test_research_director_skill_cli_previews_applies_and_reads_pilot(self):
        """Exercise the actual research-director skill CLI (`scripts/director.py`) directly against
        `site/seeds/cryoprotectant-discovery.json` using an isolated credential profile."""
        self.assertTrue(DIRECTOR_CLI.exists(), f'Missing research-director CLI at {DIRECTOR_CLI}')
        xdg = self.root / 'skill-xdg'
        cfg_dir = xdg / 'longevidence'
        cfg_dir.mkdir(parents=True, mode=0o700)
        os.chmod(cfg_dir, 0o700)
        cred_file = cfg_dir / ('director-' + hashlib.sha256(self.base.encode()).hexdigest()[:16] + '.json')
        cred_file.write_text(json.dumps(dict(base=self.base, credential=self.accounts['director-admin']['director_token'])), encoding='utf-8')
        os.chmod(cred_file, 0o600)
        env = dict(os.environ, XDG_CONFIG_HOME=str(xdg), LONGEVIDENCE_NO_KEYCHAIN='1')

        def run_cli(*args):
            proc = subprocess.run(
                [sys.executable, str(DIRECTOR_CLI), '--base', self.base, *args],
                env=env, capture_output=True, text=True, check=True,
            )
            return json.loads(proc.stdout)

        # 1. Preview the seed file directly through the skill CLI (zero writes).
        prev = run_cli('preview', str(SEED_PATH))
        self.assertTrue(prev['preview'])
        self.assertEqual(len(prev['changes']), 6)
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM missions').fetchone()[0], 0)

        # 2. Apply the seed file directly through the skill CLI (uses its canonical idempotency_key).
        applied = run_cli('apply', str(SEED_PATH))
        self.assertFalse(applied.get('replayed', False))
        self.assertIn('receipt_id', applied)

        # 3. Re-apply via the skill CLI: idempotent replay.
        replayed = run_cli('apply', str(SEED_PATH))
        self.assertTrue(replayed.get('replayed'))
        self.assertEqual(replayed['receipt_id'], applied['receipt_id'])

        # 4. Read mission and portfolio back via the skill CLI.
        detail = run_cli('mission', 'cryoprotectant-sim-vs-mixture')
        self.assertEqual(detail['mission']['slug'], 'cryoprotectant-sim-vs-mixture')
        self.assertEqual(len(detail['open_tasks']), 6)
        port = run_cli('portfolio')
        self.assertEqual(port['who']['handle'], 'director-admin')
        self.assertTrue(any(m.get('slug') == 'cryoprotectant-sim-vs-mixture' for m in port.get('missions', [])))


if __name__ == '__main__':
    unittest.main()
