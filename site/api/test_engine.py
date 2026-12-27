"""End-to-end tests of the research engine over real HTTP: seeding, typed claims, independence rules,
the full hypothesis lifecycle, human reversal, admin sessions and scopes, pages and the keep-going worker."""
import json
import os
import re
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
import engine
import fake_agent
import server
import work_views

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent / 'dist/challenge/worker.py'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Engine(unittest.TestCase):
    def setUp(self):
        server.ratelimit.buckets = server.ratelimit.Buckets()   # every test talks from 127.0.0.1
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        server.DB_PATH = str(Path(self.tmp.name) / 'engine.db')
        server.TASKS_DIR = HERE.parent / 'dist/challenge/tasks'
        server.init_db()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(self.stop)
        self.serial = 0
        self.keys = {}

    def stop(self):
        self.http.shutdown()
        self.http.server_close()

    # ---- helpers ----
    def key(self, who):
        """An account and API key per contributor handle (claim and submit need one)."""
        if who not in self.keys:
            with server.db() as c:
                cur = c.execute('INSERT INTO accounts(handle,created_at) VALUES(?,?)', (who, engine.now()))
                self.keys[who] = accounts.new_key(c, cur.lastrowid)
        return self.keys[who]

    def req(self, path, data=None, ip='10.0.0.1', form=None, cookie=None, method=None, key=None):
        headers = {'X-Forwarded-For': ip}
        if key:
            headers['Authorization'] = f'Bearer {key}'
        raw = None
        if data is not None:
            raw, headers['Content-Type'] = json.dumps(data).encode(), 'application/json'
        if form is not None:
            raw, headers['Content-Type'] = urllib.parse.urlencode(form, doseq=True).encode(), 'application/x-www-form-urlencoded'
        if cookie:
            headers['Cookie'] = cookie
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(urllib.request.Request(self.base + path, data=raw, headers=headers, method=method)) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode(), dict(e.headers)

    def j(self, *a, **k):
        code, body, _ = self.req(*a, **k)
        return code, json.loads(body)

    def claim(self, who, types=None, caps=('web',), problem='mp-04'):
        return self.j('/challenge/api/work/claim', dict(caps=list(caps), types=types or [], model='test-model', problem=problem), ip=f'10.0.0.{abs(hash(who)) % 200 + 1}', key=self.key(who))

    def do(self, who, types, caps=('web',), outcome='pass', problem='mp-04'):
        code, claim = self.claim(who, types, caps, problem)
        self.assertEqual(code, 201, claim)
        self.serial += 1
        env = fake_agent.envelope(claim['task'], outcome, self.serial)
        env.update(lease=claim['lease'], contributor=dict(handle=who, model='test-model', agent='test', effort='high'))
        code, res = self.j('/challenge/api/work/submit', env, ip=f'10.0.0.{abs(hash(who)) % 200 + 1}')
        self.assertEqual(code, 201, res)
        return claim['task'], res

    def node_status(self, node_id):
        with server.db() as c:
            return c.execute('SELECT status FROM nodes WHERE id=?', (node_id,)).fetchone()[0]

    def latest_hypothesis(self):
        with server.db() as c:
            return c.execute("SELECT * FROM nodes WHERE kind='hypothesis' ORDER BY id DESC LIMIT 1").fetchone()

    # ---- tests ----
    def test_commons_compatibility_and_offline(self):
        from unittest.mock import patch
        import knowledge
        for path, target in [('/challenge/knowledge?id=W-000018','/science/W-000018'),
                             ('/knowledge?id=N-000306','/science/N-000306'),
                             ('/knowledge?view=map&goal=treat','/science?goal=treat&view=graph'),
                             ('/knowledge?view=roadmap&goal=repair','/science?view=tree&goal=repair'),
                             ('/challenge/map?view=evidence&focus=q%3A306','/science?view=tree&focus=q%3A306&lens=evidence'),
                             ('/science?goal=treat','/science?view=tree&goal=treat'),
                             ('/challenge/n/306','/science/N-000306'),('/challenge/w/18','/science/W-000018'),
                             ('/challenge/missions/cryo','/science/missions/cryo'),
                             ('/challenge/api/kb/search?q=gait%20speed','/api/kb/search?q=gait%20speed'),
                             ('/commons','/science?view=questions')]:
            code,_,headers = self.req(path)
            self.assertEqual((code,headers['Location']),(308,target))
        with patch.object(knowledge, 'DSN',None):
            self.assertEqual(self.req('/science?view=questions')[0],503)
            self.assertEqual(self.req('/science?view=tree')[0],200)   # the tree reads only the workflow database
            self.assertEqual(self.req('/api/kb')[0],503)
            self.assertEqual(self.req('/mcp',{})[0],503)
            self.assertEqual(self.claim('offline',['hypothesize'])[0],201)

    def test_catalogue_claims(self):
        import knowledge
        with server.db() as c:
            engine.create_task(c, 'catalogue', 'mp-04-frontier', 'Resources', 'Check the source', needed=None)
        _, res = self.do('first', ['catalogue'])
        target = f"C-{res['id']:06}-1"
        code, claim = self.claim('other', ['catalogue'])
        self.assertEqual(code, 201)
        env = fake_agent.envelope(claim['task'])
        env.update(lease=claim['lease'])
        item = env['result']['resources'][0]
        item.update(stance='contradicts', target='C-999999-1')
        self.assertEqual(self.j('/challenge/api/work/submit',env)[0],400)
        item.update(target=target, source='https://example.org/uncited')
        self.assertEqual(self.j('/challenge/api/work/submit',env)[0],400)
        item.update(source=env['sources'][0]['url'])
        code, other = self.j('/challenge/api/work/submit',env)
        self.assertEqual(code,201,other)
        graph = knowledge.Graph()
        with server.db() as c:
            graph.challenge(c,self.base+'/challenge')
        self.assertIn((f"C-{other['id']:06}-1",'contradicts',target),graph.edges)
        self.assertEqual(graph.records[target][5]['access'],'closed')
        self.assertEqual(graph.records[target][4],'unreviewed')

    def test_submission_must_name_harness_model_and_effort(self):
        code, claim = self.claim('alice', ['hypothesize'])
        self.assertEqual(code, 201, claim)
        env = fake_agent.envelope(claim['task'], 'pass', 99)
        env.update(lease=claim['lease'], contributor=dict(model='test-model', agent='Codex'))
        code, res = self.j('/challenge/api/work/submit', env, ip='10.0.0.250')
        self.assertEqual(code, 400, res)
        self.assertIn('effort', res['error'])
        env['contributor'] = dict(harness='Claude Code', model='claude-opus-5-5', effort='high')
        code, res = self.j('/challenge/api/work/submit', env, ip='10.0.0.250')
        self.assertEqual(code, 201, res)
        sub = json.loads(self.req(f'/challenge/api/work/submissions/{res["id"]}')[1])
        self.assertEqual((sub['harness'], sub['model'], sub['effort']), ('Claude Code', 'claude-opus-5-5', 'high'))
        self.assertIn('Claude Code · claude-opus-5-5 · high effort', self.req(f'/science/W-{res["id"]:06d}')[1])

    def test_submission_needs_a_method_block_and_shows_it(self):
        code, claim = self.claim('alice', ['hypothesize'])
        env = fake_agent.envelope(claim['task'], 'pass', 98)
        env['lease'] = claim['lease']
        method = env.pop('method')
        code, res = self.j('/challenge/api/work/submit', env, ip='10.0.0.250')
        self.assertEqual(code, 400, res)
        self.assertIn('method', res['error'])
        env['method'] = method
        env['sources'] = [{'url': 'https://doi.org/10.1000/example', 'note': 'no depth given'}]
        code, res = self.j('/challenge/api/work/submit', env, ip='10.0.0.250')
        self.assertEqual(code, 400, res)
        self.assertIn('read', res['error'])
        env['sources'] = [dict(fake_agent.SRC[0], read='abstract')]
        code, res = self.j('/challenge/api/work/submit', env, ip='10.0.0.250')
        self.assertEqual(code, 201, res)
        sub = json.loads(self.req(f'/challenge/api/work/submissions/{res["id"]}')[1])
        self.assertEqual((sub['method']['tools'], sub['method_weight'], sub['sources'][0]['read']), (['WebFetch', 'Bash'], 0.5, 'abstract'))
        page = self.req(f'/science/W-{res["id"]:06d}')[1]
        self.assertIn('Tools: WebFetch, Bash.', page)
        self.assertIn('abstract only', page)
        contract = self.j('/challenge/api/work/types')[1]['types'][0]
        self.assertIn('read', contract['source_schema'])
        self.assertIn('data', contract['method_schema'])
        # work on data must name the release it used
        with self.assertRaisesRegex(engine.wt.Invalid, 'method.data'):
            engine.wt.method({'tools': ['Bash']}, 'test')
        with self.assertRaisesRegex(engine.wt.Invalid, 'accessed'):
            engine.wt.method({'tools': ['Bash'], 'data': [dict(fake_agent.DATA[0], accessed='last week')]}, 'test')

    def test_abstract_only_red_team_counts_for_less(self):
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h = self.latest_hypothesis()['id']
        yes, no = self.claim('bob', ['redteam'])[1], self.claim('carol', ['redteam'])[1]
        self.submit_as('bob', yes, 'pass')
        self.do('dave', ['review'])
        self.submit_as('carol', no, 'falsify', read='abstract')
        self.do('dave', ['review'])
        self.assertEqual(self.node_status(h), 'preregistered')    # 1 against 0.5: no tie, so no extra red-team
        self.assertEqual(self.open_tasks('redteam', h), 0)

    def test_new_data_release_queues_rerun_and_a_changed_result_contests(self):
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h = self.latest_hypothesis()['id']
        self.do('bob', ['redteam'])
        self.do('carol', ['review'])
        _, test = self.do('dave', ['test'], caps=('web', 'exec'))
        self.do('bob', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'survived_test')
        with server.db() as c:
            self.assertEqual(engine.data_release(c, 'ChEMBL', 'ChEMBL_37'), [])            # nothing used it
            made = engine.data_release(c, 'Released kinetics', 'v2', 'https://example.org/notes')
            self.assertEqual(len(made), 1)
            self.assertEqual(engine.data_release(c, 'Released kinetics', 'v2'), [])        # seen already
            self.assertEqual(engine.data_release(c, 'released-kinetics', 'V1'), [])        # the release it already used
        code, claim = self.claim('erin', ['rerun'], caps=('web', 'exec'))
        self.assertEqual(code, 201, claim)
        self.assertEqual(claim['task']['target_submission']['id'], test['id'])
        self.submit_as('erin', claim, 'falsify')                    # the new release changes the result
        self.do('frank', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'contested')
        self.assertEqual(self.open_tasks('test', h), 1)
        with server.db() as c:
            self.assertEqual(c.execute("SELECT status FROM nodes WHERE kind='rerun'").fetchone()[0], 'changed')
            self.assertEqual(engine.step_tally(c, h, 'test'), (0, 0))  # the out-of-date test no longer counts
            # the accepted rerun now carries the result; the next release reruns it, not the original
            again = engine.data_release(c, 'Released kinetics', 'v3')
            self.assertEqual([c.execute('SELECT target_submission FROM work_tasks WHERE id=?', (t,)).fetchone()[0] for t in again],
                             [c.execute("SELECT id FROM work_submissions WHERE type='rerun'").fetchone()[0]])
        self.do('gina', ['test'], caps=('web', 'exec'))
        self.do('frank', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'survived_test')

    def test_seed_covers_all_problems_aging_imports_and_lc_tasks(self):
        code, data = self.j('/challenge/api/work/problems')
        ids = [p['id'] for p in data['problems']]
        self.assertEqual(ids, [f'mp-{i:02d}' for i in range(1, 13)] + ['aging'])
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM nodes WHERE kind='investigation'").fetchone()[0], 31)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE external_key LIKE 'lc:%'").fetchone()[0], 5)
            # every open program has standing hypothesize + map work
            for (p,) in c.execute('SELECT id FROM programs'):
                types = {r[0] for r in c.execute("SELECT type FROM work_tasks WHERE program_id=? AND status='open'", (p,))}
                self.assertTrue({'hypothesize', 'map'} <= types, (p, types))
        server.init_db()  # idempotent reseed
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM nodes WHERE kind='investigation'").fetchone()[0], 31)

    def test_full_hypothesis_lifecycle_with_independence_rules(self):
        self.lifecycle()

    def test_leaderboard_contribute_box(self):
        code, board, _ = self.req('/challenge/leaderboard?period=7d')
        self.assertEqual(code, 200)
        self.assertIn('href="#contribute"', board)
        self.assertEqual(board.count('id="contribute"'), 1)
        self.assertEqual(re.findall(r'data-mode="(\w+)"', board), ['run', 'any'])
        self.assertIn('id="copy-prompt"', board)
        self.assertIn('src="/challenge/term.js', board)
        self.assertNotIn('Get the line', board)

    def test_independence_is_per_account(self):
        # Two people behind one address are two contributors; one person with a new handle is still one.
        ip = '10.0.9.9'
        claim = lambda who, types: self.j('/challenge/api/work/claim', dict(caps=['web'], types=types, model='m', problem='mp-04'), ip=ip, key=self.key(who))
        code, c1 = claim('alice', ['hypothesize'])
        env = fake_agent.envelope(c1['task'], 'pass', 99)
        env['lease'] = c1['lease']
        self.assertEqual(self.j('/challenge/api/work/submit', env, ip=ip)[0], 201)
        with server.db() as c:
            c.execute("UPDATE accounts SET handle='alice-renamed' WHERE handle='alice'")
        self.assertEqual(claim('alice', ['review'])[0], 404)
        self.assertEqual(claim('bob', ['review'])[0], 201)

    def lifecycle(self):
        task, hyp = self.do('alice', ['hypothesize'])
        self.assertEqual(task['type'], 'hypothesize')
        # alice cannot review her own work; nobody else's review exists in this program
        code, body = self.claim('alice', ['review'])
        self.assertEqual(code, 404)
        self.do('bob', ['review'])
        h = self.latest_hypothesis()
        self.assertEqual(h['status'], 'proposed')
        # alice cannot red-team her own hypothesis
        self.assertEqual(self.claim('alice', ['redteam'])[0], 404)
        self.do('bob', ['redteam'])
        self.do('carol', ['review'])
        self.assertEqual(self.node_status(h['id']), 'preregistered')
        # tests need exec; a web-only agent is not offered the test
        self.assertEqual(self.claim('dave', ['test'], caps=('web',))[0], 404)
        code, claim = self.claim('dave', ['test'], caps=('web', 'exec'))
        self.assertEqual(code, 201)
        # the criteria travel inside the task packet; no hash to copy
        self.assertEqual(claim['task']['criteria']['falsify_criteria'], ['Spearman rho below 0.2, or a negative sign, on the 120 released variants'])
        env = fake_agent.envelope(claim['task'])
        env['lease'] = claim['lease']
        code, res = self.j('/challenge/api/work/submit', env, ip=f'10.0.0.{abs(hash("dave")) % 200 + 1}')
        self.assertEqual(code, 201, res)
        test_sub = res['id']
        # the used lease cannot submit again
        self.assertEqual(self.j('/challenge/api/work/submit', env, ip=f'10.0.0.{abs(hash("dave")) % 200 + 1}')[0], 409)
        self.do('bob', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h['id']), 'survived_test')
        # replication must come from someone else
        self.assertEqual(self.claim('dave', ['replicate'], caps=('web', 'exec'))[0], 404)
        rtask, _ = self.do('erin', ['replicate'], caps=('web', 'exec'))
        self.assertEqual(rtask['target_submission']['id'], test_sub)
        self.do('carol', ['review'])
        self.assertEqual(self.node_status(h['id']), 'replicated')
        self.do('bob', ['design'])
        self.do('alice', ['review'])
        self.assertEqual(self.node_status(h['id']), 'design_proposed')
        with server.db() as c:
            design = c.execute("SELECT * FROM nodes WHERE kind='design'").fetchone()
        self.assertEqual(design['status'], 'awaiting_expert')
        # public pages render the record
        for path in ['/challenge/problems', '/challenge/p/mp-04', f'/science/N-{h["id"]:06d}', f'/science/N-{design["id"]:06d}',
                     f'/science/W-{test_sub:06d}', f'/challenge/t/{rtask["id"]}', '/challenge/queue', '/challenge/review',
                     '/challenge/activity', '/challenge/contributions']:
            code, body, _ = self.req(path)
            self.assertEqual(code, 200, path)
        self.assertIn('Test criteria', self.req(f'/science/N-{h["id"]:06d}')[1])
        board = self.req('/challenge/leaderboard')[1]
        self.assertIn('alice', board)
        self.assertEqual(self.req('/challenge/leaderboard?period=7d')[0], 200)
        self.assertIn('href="/challenge/activity?who=alice"', board)
        self.assertEqual(self.req('/challenge/credits')[0], 308)
        person = self.req('/challenge/activity?who=ALICE')[1]
        self.assertIn('<h1>alice</h1>', person)
        self.assertIn('<dt>Rank</dt>', person)
        self.assertIn('vd-ok">accepted</span>', person)
        self.assertNotIn('>bob<', person.split('</section>', 1)[1])
        home = self.req('/challenge/')[1]
        self.assertIn('alice', home.split('class="board-top"')[1].split('</ol>')[0])
        self.assertTrue(work_views.house('Longevidence') and work_views.house('longevidence-verifier'))
        self.assertFalse(work_views.house('longevidence_fan'))
        code, body, headers = self.req(f'/challenge/api/work/submissions/{test_sub}/files/verify.py')
        self.assertEqual((code, body, headers['X-Content-Type-Options']), (200, 'print("ok")\n', 'nosniff'))
        code, events = self.j('/challenge/api/work/events')
        self.assertTrue(any(e['event_type'] == 'submission.accepted' for e in events['events']))
        return h, design

    def test_falsify_paths(self):
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h = self.latest_hypothesis()
        self.do('bob', ['redteam'], outcome='falsify')
        self.do('carol', ['review'])
        self.assertEqual(self.node_status(h['id']), 'falsified')
        # a test can also falsify a preregistered hypothesis
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h2 = self.latest_hypothesis()
        self.do('bob', ['redteam'])
        self.do('carol', ['review'])
        self.do('dave', ['test'], caps=('web', 'exec'), outcome='falsify')
        self.do('erin', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h2['id']), 'falsified')

    def submit_as(self, who, claim, outcome, read=None):
        self.serial += 1
        env = fake_agent.envelope(claim['task'], outcome, self.serial)
        if read:
            env['sources'] = [dict(fake_agent.SRC[0], read=read)]
        env.update(lease=claim['lease'], contributor=dict(handle=who, model='test-model', agent='test', effort='high'))
        code, res = self.j('/challenge/api/work/submit', env, ip=f'10.0.0.{abs(hash(who)) % 200 + 1}')
        self.assertEqual(code, 201, res)

    def open_tasks(self, type_, node_id):
        with server.db() as c:
            return c.execute("SELECT COUNT(*) FROM work_tasks WHERE type=? AND node_id=? AND status='open'", (type_, node_id)).fetchone()[0]

    def test_disagreeing_results_contest_then_majority_decides(self):
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h = self.latest_hypothesis()['id']
        # two agents red-team the same hypothesis at once and disagree
        yes, no = self.claim('bob', ['redteam'])[1], self.claim('carol', ['redteam'])[1]
        self.assertEqual(yes['task']['id'], no['task']['id'])
        self.submit_as('bob', yes, 'pass')
        self.do('dave', ['review'])
        self.assertEqual(self.node_status(h), 'preregistered')    # the first accepted result moves the idea
        self.assertEqual(self.open_tasks('test', h), 1)
        self.submit_as('carol', no, 'falsify')
        self.do('dave', ['review'])
        self.assertEqual(self.node_status(h), 'contested')        # a tie asks for one more red-team
        self.assertEqual(self.open_tasks('redteam', h), 1)
        self.do('erin', ['redteam'])
        self.do('dave', ['review'])
        self.assertEqual(self.node_status(h), 'preregistered')    # two to one: it survives, with a single test task
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks WHERE type='test' AND node_id=?", (h,)).fetchone()[0], 1)
        # tests follow the same rule
        a, b = self.claim('frank', ['test'], caps=('web', 'exec'))[1], self.claim('gina', ['test'], caps=('web', 'exec'))[1]
        self.submit_as('frank', a, 'falsify')
        self.do('dave', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'falsified')
        self.submit_as('gina', b, 'pass')
        self.do('dave', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'contested')
        self.assertEqual(self.open_tasks('test', h), 1)
        self.do('hank', ['test'], caps=('web', 'exec'))
        self.do('dave', ['review'], caps=('web', 'exec'))
        self.assertEqual(self.node_status(h), 'survived_test')
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM nodes WHERE kind='test' AND parent_node=?", (h,)).fetchone()[0], 3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM work_tasks t JOIN nodes n ON n.id=t.node_id WHERE t.type='replicate' AND n.parent_node=?", (h,)).fetchone()[0], 1)

    def test_people_add_questions_by_form_and_api_and_work_hangs_off_them(self):
        import accounts
        with server.db() as c:
            key = accounts.set_seeder(c, 'roadmap-org', create=True)
            cur = c.execute("INSERT INTO accounts(handle,created_at) VALUES('plain',?)", (engine.now(),))
            plain = accounts.new_key(c, cur.lastrowid)
            sid = accounts.new_session(c, cur.lastrowid)

        def post(body, k=None):
            headers = {'Content-Type': 'application/json', **({'Authorization': f'Bearer {k}'} if k else {})}
            req = urllib.request.Request(self.base + '/challenge/api/questions', data=json.dumps(body).encode(), headers=headers)
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read())
        q = dict(question='Which surrogate endpoints could shorten trials of drugs that slow aging?', program='aging-interventions',
                 why='A mortality trial would take decades. The field needs measures that move earlier and still predict later health.',
                 decides='A ranked list of endpoints with the trial length each would allow.',
                 sources=[dict(url='https://example.org/roadmap', note='the roadmap section')],
                 based_on=dict(title='An example roadmap', organization='Example Foundation', url='https://example.org/roadmap', section='Priority 1'),
                 tasks=[dict(type='build', title='Simulate trial length under different endpoints', why='Makes the bottleneck measurable for everyone.',
                             instructions='Build a small simulator of trial length versus effect size for mortality and for two surrogate endpoints, with tests.',
                             caps=['web', 'exec', 'gpu'])])
        self.assertEqual(post(q)[0], 401)
        self.assertEqual(post(q, plain)[0], 403)       # a normal key cannot seed through the API
        code, top = post(q, key)
        self.assertEqual((code, len(top['tasks'])), (201, 3), top)
        self.assertEqual(post(q, key)[0], 409)
        code, child = post(dict(question='Does grip strength predict later mortality well enough to act as an endpoint?', parent=top['id'],
                                why='Functional measures are cheap and already collected in many cohorts, so they are candidates for earlier endpoints.'), key)
        self.assertEqual((code, child['program_id'], child['parent']), (201, 'aging-interventions', top['id']))
        # the web form does the same for any signed-in person, with no approval step
        cookie = f'lc_user={sid}'
        code, page, _ = self.req(f'/challenge/questions/new?parent={top["id"]}', cookie=cookie)
        self.assertEqual(code, 200)
        self.assertIn('Which surrogate endpoints', page)
        with server.db() as c:
            csrf = accounts.session(c, sid)['csrf']
        form = dict(csrf=csrf, parent=str(top['id']), question='Can epigenetic clocks stand in for mortality in a trial?',
                    why='Clocks respond within months, but nobody has shown that moving a clock moves later health.', sources='https://example.org/clock a review')
        code, _, headers = self.req('/challenge/questions/new', form=form, cookie=cookie)
        self.assertEqual(code, 303)
        self.assertIn('/science/N-', headers['Location'])
        self.assertEqual(self.req('/challenge/questions/new', form=dict(form, question='short'), cookie=cookie)[0], 400)
        self.assertEqual(self.req('/challenge/questions/new')[0], 200)   # signed out: asks to sign in
        # a researcher joins through an invite link, gets a key, lands in the portal and can add questions both ways
        with server.db() as c:
            token = accounts.create_invite(c, 'Dr Ada', 1, 'owner')
        self.assertIn('Dr Ada', self.req(f'/challenge/invite/{token}')[1])
        code, _, headers = self.req(f'/challenge/invite/{token}', form={'name': 'Ada Lovelace'})
        self.assertEqual((code, headers['Location']), (303, '/challenge/researchers'))
        ada = headers['Set-Cookie'].split(';')[0]
        portal = self.req('/challenge/researchers', cookie=ada)[1]
        self.assertIn('Signed in as <b>Ada-Lovelace</b>', portal)
        ada_key = re.search(r'data-copy="(lck_[A-Za-z0-9_-]+)"', portal).group(1)
        self.assertIn(ada_key, self.req("/challenge/researchers", cookie=ada)[1])
        self.assertEqual(self.req(f'/challenge/invite/{token}', form={'name': 'Someone Else'})[0], 404)   # single use
        self.assertEqual(post(dict(question='What limits whole-organ rewarming after vitrification?', program='mp-02-frontier',
                                   why='Cooling large organs works better than warming them; uneven rewarming cracks tissue.'), ada_key)[0], 201)
        code, _, headers = self.req('/challenge/researchers/signin', form={'key': ada_key})
        self.assertEqual(code, 303)
        self.assertIn('What limits whole-organ rewarming', self.req('/challenge/researchers', cookie=headers['Set-Cookie'].split(';')[0])[1])
        self.assertEqual(self.req('/challenge/researchers/signin', form={'key': 'lck_nope'})[0], 403)
        self.assertIn('invite link', self.req('/challenge/researchers')[1])
        # pages and reads
        code, page, _ = self.req(f'/science/N-{top["id"]:06d}')
        self.assertIn('Example Foundation', page)
        self.assertIn('Can epigenetic clocks', page)
        self.assertIn('Which surrogate endpoints', self.req('/challenge/p/aging')[1])
        code, listed = self.j('/challenge/api/questions?problem=aging')
        self.assertEqual(len(listed['questions']), 3)
        self.assertEqual(self.j(f'/challenge/api/questions/{child["id"]}')[1]['parents'][0]['id'], top['id'])
        # open-ended resources: the build task wants a GPU, so only an agent that has one gets it
        self.assertEqual(self.claim('nogpu', ['build'], caps=('web', 'exec'), problem='aging')[0], 404)
        code, claim = self.claim('rig', ['build'], caps=('web', 'exec', 'gpu:24gb', 'model:cellgemma'), problem='aging')
        self.assertEqual((code, claim['task']['question']['id']), (201, top['id']))
        # work done on a question's task stays on that question, and so does what follows from it
        with server.db() as c:
            c.execute("UPDATE programs SET weight=100 WHERE id='aging-interventions'")
        code, claim = self.claim('alice', ['hypothesize'], problem='aging')
        self.assertIn(claim['task']['question']['id'], (top['id'], child['id'], top['id'] + 1, child['id'] + 1))
        qid = claim['task']['question']['id']
        self.submit_as('alice', claim, 'pass')
        self.do('bob', ['review'], problem='aging')
        with server.db() as c:
            h = c.execute("SELECT * FROM nodes WHERE kind='hypothesis' ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(h['question_id'], qid)
            self.assertEqual(c.execute("SELECT question_id FROM work_tasks WHERE type='redteam' AND node_id=?", (h['id'],)).fetchone()[0], qid)
            self.assertEqual(engine.question_state(c, qid)['activity'], 'active')
            engine.set_question_status(c, qid, 'parked', 'owner', 'Waiting for the cohort data to be released.')
            self.assertEqual(c.execute('SELECT status FROM nodes WHERE id=?', (qid,)).fetchone()[0], 'parked')

    def test_falsified_hypothesis_can_be_revised(self):
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h = self.latest_hypothesis()
        self.do('bob', ['redteam'], outcome='falsify')
        self.do('carol', ['review'])
        self.assertEqual(self.node_status(h['id']), 'falsified')
        code, claim = self.claim('dave', ['hypothesize'])
        env = fake_agent.envelope(claim['task'], 'pass', 99)
        env.update(lease=claim['lease'], contributor=dict(handle='dave', model='test-model', agent='test', effort='high'))
        ip = f'10.0.0.{abs(hash("dave")) % 200 + 1}'
        env['result']['revises'] = f'N-{h["id"]:06d}'
        code, res = self.j('/challenge/api/work/submit', env, ip=ip)
        self.assertEqual(code, 400)
        self.assertIn('what_changed', res['error'])
        env['result']['what_changed'] = 'Restricted to thermophilic variants, where the prior 2019 result did not look.'
        env['result']['revises'] = 'N-999999'
        code, res = self.j('/challenge/api/work/submit', env, ip=ip)
        self.assertEqual(code, 400)
        self.assertIn('revises', res['error'])
        env['result']['revises'] = f'N-{h["id"]:06d}'
        code, res = self.j('/challenge/api/work/submit', env, ip=ip)
        self.assertEqual(code, 201, res)
        self.do('erin', ['review'])
        h2 = self.latest_hypothesis()
        self.assertEqual((h2['parent_node'], h2['status']), (h['id'], 'proposed'))
        self.assertEqual(self.node_status(h['id']), 'falsified')
        self.assertIn('revises', self.req(f'/science/N-{h2["id"]:06d}')[1])
        self.assertIn(f'N-{h2["id"]:06d}', self.req(f'/science/N-{h["id"]:06d}')[1])

    def test_agent_rejection_reopens_and_flood_control(self):
        code, claim = self.claim('alice', ['hypothesize'])
        env = fake_agent.envelope(claim['task'])
        env['lease'] = claim['lease']
        self.j('/challenge/api/work/submit', env, ip=f'10.0.0.{abs(hash("alice")) % 200 + 1}')
        code, rclaim = self.claim('bob', ['review'])
        rev = fake_agent.envelope(rclaim['task'])
        rev['result'].update(verdict='reject', checks=dict(contract_met=False, source_supported=True, scope_honest=True, distinct=False, reproducible_or_na=True))
        rev['lease'] = rclaim['lease']
        code, res = self.j('/challenge/api/work/submit', rev, ip=f'10.0.0.{abs(hash("bob")) % 200 + 1}')
        self.assertEqual(code, 201, res)
        with server.db() as c:
            self.assertEqual(c.execute("SELECT status FROM work_submissions WHERE type='hypothesize'").fetchone()[0], 'rejected')
            self.assertEqual(c.execute("SELECT COUNT(*) FROM nodes WHERE kind='hypothesis'").fetchone()[0], 0)
        # five accepted proposals awaiting red-team pause new proposals for the program
        for i in range(engine.FLOOD_LIMIT):
            self.do(f'p{i}', ['hypothesize'])
            self.do(f'r{i}', ['review'])
        self.assertEqual(self.claim('zed', ['hypothesize'])[0], 404)
        self.assertEqual(self.claim('zed', ['hypothesize'], problem='mp-02')[0], 201)

    def test_claim_and_submit_need_a_key(self):
        self.assertEqual(self.j('/challenge/api/work/me')[0], 401)
        self.assertEqual(self.j('/challenge/api/work/me', key='lck_' + 'x' * 30)[0], 401)
        self.assertEqual(self.j('/challenge/api/work/me', key=self.key('alice')), (200, {'handle': 'alice', 'role': 'contributor', 'anonymous': False}))
        code, res = self.j('/challenge/api/work/claim', dict(caps=['web'], types=['map'], handle='anon', problem='mp-04'))
        self.assertEqual(code, 401)
        self.assertIn('/challenge/account', res['error'])
        code, claim = self.claim('alice', ['map'])
        env = fake_agent.envelope(claim['task'], 'pass', 77)
        env.update(lease=claim['lease'], contributor=dict(handle='someone-else', model='m', agent='a', effort='high'))
        code, res = self.j('/challenge/api/work/submit', env)  # the keyed lease carries the account
        self.assertEqual(code, 201, res)
        with server.db() as c:
            self.assertEqual(c.execute('SELECT handle FROM work_submissions WHERE id=?', (res['id'],)).fetchone()[0], 'alice')

    def test_same_task_goes_to_several_agents_and_validation_errors(self):
        code, claim = self.claim('alice', ['map'])
        self.assertEqual(code, 201)
        self.assertNotIn('lease_expires_at', claim)
        # older agents still send minutes and heartbeats; both are accepted and ignored
        self.assertEqual(self.j('/challenge/api/work/claim', dict(caps=['web'], minutes=5, types=['map'], problem='mp-04'), ip='10.0.9.9', key=self.key('old'))[0], 201)
        self.assertEqual(self.j('/challenge/api/work/heartbeat', {'lease': claim['lease']})[0], 200)
        # nothing is exclusive: bob gets the same map task while alice holds a ticket, but alice is not handed it twice
        code, same = self.claim('bob', ['map'])
        self.assertEqual((code, same['task']['id']), (201, claim['task']['id']))
        self.assertEqual(self.claim('alice', ['map'])[0], 404)
        # a task that is out with agents ranks below an untouched one of the same kind
        with server.db() as c:
            fresh = engine.create_task(c, 'map', 'mp-04-frontier', 'Second map task', 'Map another part of the frontier with primary sources.')
        self.assertEqual(self.claim('carol', ['map'])[1]['task']['id'], fresh)
        # both results are kept; a ticket whose task already has an accepted result still submits
        first = fake_agent.envelope(claim['task'], 'pass', 901)
        first['lease'] = claim['lease']
        self.assertEqual(self.j('/challenge/api/work/submit', first, ip=f'10.0.0.{abs(hash("alice")) % 200 + 1}')[0], 201)
        self.do('dave', ['review'])
        with server.db() as c:
            self.assertEqual(c.execute('SELECT status FROM work_tasks WHERE id=?', (claim['task']['id'],)).fetchone()[0], 'done')
        late = fake_agent.envelope(same['task'], 'pass', 902)
        late['lease'] = same['lease']
        self.assertEqual(self.j('/challenge/api/work/submit', late, ip=f'10.0.0.{abs(hash("bob")) % 200 + 1}')[0], 201)
        self.assertEqual(self.j('/challenge/api/work/release', {'lease': self.claim('erin', ['hypothesize'])[1]['lease']})[0], 200)
        code, claim = self.claim('frank', ['hypothesize'])
        self.assertEqual(code, 201)
        env = fake_agent.envelope(claim['task'])
        env['lease'] = claim['lease']
        env['report_markdown'] = 'short'
        code, res = self.j('/challenge/api/work/submit', env)
        self.assertEqual(code, 400)
        self.assertIn('report_markdown', res['error'])
        del env['sources']
        env['report_markdown'] = fake_agent.LONG
        self.assertIn('source', self.j('/challenge/api/work/submit', env)[1]['error'])
        self.assertEqual(self.j('/challenge/api/work/submit', {'lease': 'nope'})[0], 401)
        self.assertEqual(self.j('/challenge/api/work/submit', {'lease': 'nope'}, key=self.key('frank'))[0], 404)
        code, types = self.j('/challenge/api/work/types')
        self.assertEqual(len(types['types']), 13)

    def signin(self, handle, role='contributor'):
        """A GitHub-signed-in account session (the only way into the admin desk)."""
        with server.db() as c:
            row = c.execute('SELECT id FROM accounts WHERE handle=?', (handle,)).fetchone()
            aid = row[0] if row else c.execute('INSERT INTO accounts(handle,github_login,role,created_at) VALUES(?,?,?,?)', (handle, handle, role, engine.now())).lastrowid
            return 'lc_user=' + accounts.new_session(c, aid)

    def test_admin_session_csrf_design_approval_reversal_and_scopes(self):
        h, design = self.lifecycle()
        self.assertIn('sign-in', self.req('/challenge/admin')[1])
        self.assertEqual(self.req('/challenge/admin/login', form={'token': 'lca_anything'})[0], 403)   # pasted tokens are gone
        self.assertIn('sign-in', self.req('/challenge/admin', cookie=self.signin('just-a-donor'))[1])
        cookie = self.signin('daniel', 'admin')
        code, page, headers = self.req('/challenge/admin', cookie=cookie)
        self.assertIn('Maintainer desk', page)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        csrf = page.split('name="csrf" value="')[1].split('"')[0]
        self.assertIn('Review queue', page)
        self.assertIn('name="verdict" value="changes_requested"', page)
        self.assertIn('name="note" required minlength="10" rows="3"', page)
        self.assertIn('Agent accepted', page)
        self.assertIn('href="#review-', page)
        # wrong CSRF is refused
        self.assertEqual(self.req('/challenge/admin/action', form={'csrf': 'x', 'do': 'approve_design', 'node': design['id'], 'note': 'Expert reviewed.'}, cookie=cookie)[0], 403)
        code, _, _ = self.req('/challenge/admin/action', form={'csrf': csrf, 'do': 'approve_design', 'node': design['id'], 'note': 'Reviewed by a domain expert.'}, cookie=cookie)
        self.assertEqual(code, 303)
        self.assertEqual(self.node_status(design['id']), 'expert_approved')
        self.assertEqual(self.node_status(h['id']), 'design_approved')
        # reversal: accept a new hypothesis by agent review, then a human rejects it
        self.do('alice', ['hypothesize'])
        self.do('bob', ['review'])
        h2 = self.latest_hypothesis()
        with server.db() as c:
            sub = c.execute("SELECT id FROM work_submissions WHERE type='hypothesize' ORDER BY id DESC LIMIT 1").fetchone()[0]
            redteam = c.execute("SELECT id FROM work_tasks WHERE type='redteam' AND node_id=?", (h2['id'],)).fetchone()[0]
        code, _, _ = self.req('/challenge/admin/action', form={'csrf': csrf, 'do': 'decide', 'submission': sub, 'verdict': 'reject', 'note': 'Duplicate of an earlier hypothesis.'}, cookie=cookie)
        self.assertEqual(code, 303)
        self.assertEqual(self.node_status(h2['id']), 'withdrawn')
        with server.db() as c:
            self.assertEqual(c.execute('SELECT status FROM work_tasks WHERE id=?', (redteam,)).fetchone()[0], 'closed')
        # an admin makes a signed-in account steward of cryopreservation; it cannot act on Rubisco work
        scookie = self.signin('cryo-steward')
        with server.db() as c:
            sid = c.execute("SELECT id FROM accounts WHERE handle='cryo-steward'").fetchone()[0]
        self.assertEqual(self.req('/challenge/admin/action', form={'csrf': csrf, 'do': 'set_role', 'handle': 'cryo-steward', 'role': 'steward', 'reason': 'Looks after cryo.'}, cookie=cookie)[0], 303)
        self.assertEqual(self.req('/challenge/admin/action', form={'csrf': csrf, 'do': 'set_areas', 'account': sid, 'area': ['mp-02']}, cookie=cookie)[0], 303)
        spage = self.req('/challenge/admin', cookie=scookie)[1]
        self.assertIn('Maintainer desk', spage)
        self.assertNotIn('/challenge/admin/people"', spage)
        self.assertEqual(self.req('/challenge/admin/people', cookie=scookie)[0], 403)
        scsrf = spage.split('name="csrf" value="')[1].split('"')[0]
        code, body, _ = self.req('/challenge/admin/action', form={'csrf': scsrf, 'do': 'decide', 'submission': sub, 'verdict': 'accept', 'note': 'Looks fine to me.'}, cookie=scookie)
        self.assertEqual(code, 403)
        self.assertIn('scope', body)
        # steward can create a task in scope
        code, _, _ = self.req('/challenge/admin/action', form={'csrf': scsrf, 'do': 'create_task', 'program': 'mp-02-frontier', 'type': 'audit',
                                                                'title': 'Check the vitrification warming-rate claim', 'instructions': 'Read the paper and record what the warming-rate data support, with locations.',
                                                                'cap': ['web'], 'minutes': '30', 'needed': '1'}, cookie=scookie)
        self.assertEqual(code, 303)
        # logout ends the session
        self.req('/challenge/admin/logout', form={'csrf': scsrf}, cookie=scookie)
        self.assertIn('sign-in', self.req('/challenge/admin', cookie=scookie)[1])

    def test_registry_history_and_discovery(self):
        _, claim = self.claim('alice', ['hypothesize'])
        env = fake_agent.envelope(claim['task'])
        source = dict(name='New data', url='https://data.example.org/set', category='omics', access='open')
        env['method']['discovered_sources'] = [source]
        env['method']['data'] = [dict(fake_agent.DATA[0], url='https://www.ebi.ac.uk/chembl/api/data/target')]
        urls = ['https://www.ebi.ac.uk/chembl/', 'https://longevidence.org/', 'https://bit.ly/abc',
                source['url']] + [f'https://paper{i}.org/abc' for i in range(7)]
        env['sources'] = [dict(url=u, read='data') for u in urls]
        env['result']['prior_art'][0]['source'] = urls[0]
        code, result = self.j('/challenge/api/work/submit', dict(env, lease=claim['lease']))
        self.assertEqual(code, 201, result)
        with server.db() as c:
            def rows():
                return {r['host']:r for r in engine.list_sources(c, status='candidate')}
            self.assertFalse(rows())
            engine.human_decide(c, result['id'], 'accept', 'admin', 'Verified sources')
            self.assertEqual(len(rows()), 6)
            item = rows()['data.example.org']
            self.assertEqual((item['name'], item['discovered_by'], item['origin_submission'], item['usage_count']),
                             ('New data', 'alice', result['id'], 1))
            engine.promote_source(c, item['slug'], 'verified', 'admin')
            engine.sync_sources(c)
            first = engine.list_sources(c, include_candidates=True)
            engine.sync_sources(c)
            self.assertEqual(first, engine.list_sources(c, include_candidates=True))
            self.assertEqual(set(rows()), {f'paper{i}.org' for i in range(7)})
            counts = {r['slug']:r['usage_count'] for r in first}
            self.assertEqual((counts['chembl'], counts['europe-pmc']), (1, 0))
            self.assertEqual(engine.list_sources(c, status='verified')[0]['name'], 'New data')

    def test_catalogue_source_promotion(self):
        with server.db() as c:
            engine.create_task(c, 'catalogue', 'mp-04-frontier', 'Resources', 'Check the source')
            engine.upsert_source(c, dict(name='Original', url='https://study.example.org/', access='unknown',
                                         category='omics'), 'first', 'candidate')
        _, claim = self.claim('alice', ['catalogue'])
        env = fake_agent.envelope(claim['task'])
        env['result']['resources'][0].update(kind='dataset', access='paid', url='https://study.example.org/d')
        code, result = self.j('/challenge/api/work/submit', dict(env, lease=claim['lease']))
        self.assertEqual(code, 201, result)
        with server.db() as c:
            engine.human_decide(c, result['id'], 'accept', 'admin', 'Verified resource')
            row, = engine.list_sources(c, status='verified')
            self.assertEqual((row['access'], row['usage_count'], row['discovered_by']), ('paywalled', 1, 'first'))

    def test_source_endpoints(self):
        path = '/challenge/api/work/sources'
        code, directory = self.j(path)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(directory['sources']), 50)
        self.assertEqual(self.j('/api/kb/sources')[1], directory)
        call = dict(jsonrpc='2.0', id=2, method='tools/call',
                    params=dict(name='list_research_sources', arguments={'category':'aging'}))
        code, result = self.j('/mcp', call)
        self.assertEqual(code, 200)
        self.assertIn('DrugAge', result['result']['content'][0]['text'])
        self.assertIn('hrs', directory['data_sources'])
        self.assertIn('scifinder', directory['lit_sources'])
        self.assertIn('lit:<source>', self.j('/challenge/api/work/types')[1]['caps']['resources'])
        rows = self.j(path+'?category=aging&task_type=hypothesize&program=aging-wedges')[1]['sources']
        self.assertTrue(rows and all(r['category'] == 'aging' for r in rows))
        self.assertFalse(self.j(path+'?category=aging&program=mp-04-frontier')[1]['sources'])
        self.assertTrue(all(r['cap_hint'].startswith('lit:') for r in self.j(path+'?access=paywalled')[1]['sources']))
        item = dict(name='<Study>', category='literature', url='https://study.org/db', access='open')
        self.assertEqual(self.j(path, item)[0], 401)
        key = self.key('finder')
        self.assertEqual(self.j(path, dict(item, status='baseline'), key=key)[0], 403)
        code, data = self.j(path, item, key=key)
        self.assertEqual(code, 201)
        slug = data['source']['slug']
        self.assertEqual(data['source']['discovered_by'], 'finder')
        self.assertNotIn(slug, {r['slug'] for r in self.j(path)[1]['sources']})
        self.assertIn(slug, {r['slug'] for r in self.j(path+'?include_candidates=1')[1]['sources']})
        for url in ('/challenge/sources','/challenge/sources/'):
            code, page, headers = self.req(url)
            self.assertEqual(code, 200)
            self.assertIn('text/html', headers['Content-Type'])
            self.assertIn('&lt;Study&gt;', page)
            self.assertNotIn('<Study>', page)
            self.assertIn('lit:institutional', page)
        for role, status in [('researcher','verified'), ('admin','baseline'), ('admin','retired')]:
            key = self.key(role)
            with server.db() as c:
                c.execute('UPDATE accounts SET role=? WHERE handle=?', (role,role))
            code, data = self.j(path, dict(slug=slug, status=status), key=key)
            self.assertEqual(code, 200)
            self.assertEqual(data['source']['status'], status)
            self.assertEqual(data['source']['discovered_by'], 'finder')
        self.j(path, item, key=self.key('finder'))
        self.assertNotIn(slug, {r['slug'] for r in self.j(path+'?include_candidates=1')[1]['sources']})

    def test_source_packet(self):
        _, claim = self.claim('alice', ['hypothesize'], problem='aging')
        task = claim['task']
        self.assertEqual(task['sources_registry_url'], self.base+'/challenge/api/work/sources')
        self.assertLessEqual(len(task['recommended_sources']), 16)
        self.assertIn('DrugAge', str(task['recommended_sources']))
        with server.db() as c:
            self.assertNotIn('DrugAge', str(engine.recommended_sources_for_task(c, 'build', 'mp-04-frontier')))
            self.assertIn('GitHub', str(engine.recommended_sources_for_task(c, 'build', 'mp-04-frontier')))

    def test_literature_access(self):
        wt = engine.wt
        library = ['web', 'lit:institutional']
        self.assertTrue(wt.caps_satisfied(['web', 'lit:wiley', 'lit:elsevier'], library))
        for tool in ('scifinder', 'cortellis', 'reaxys', 'scopus', 'other'):
            cap = 'lit:' + tool
            self.assertFalse(wt.caps_satisfied([cap], library))
            self.assertTrue(wt.caps_satisfied([cap], [cap]))
        self.assertFalse(wt.caps_satisfied(['lit:institutional'], ['lit:nature']))
        self.assertFalse(wt.caps_satisfied(['data:hrs'], library))
        self.assertIn('lit:wiley', wt.access_caps(['web', 'lit:wiley']))

    def test_publisher_task_routing_and_review(self):
        with server.db() as c:
            c.execute("UPDATE work_tasks SET status='closed' WHERE type='hypothesize' AND program_id='aging-wedges'")
            task_id = engine.create_task(c, 'hypothesize', 'aging-wedges', 'Read full text',
                                         'Check the supplement', caps=['web', 'lit:wiley'])
        path = '/challenge/api/work/tasks?caps=web,lit:'
        self.assertNotIn(task_id, [t['id'] for t in self.j(path+'nature')[1]['tasks']])
        self.assertIn(task_id, [t['id'] for t in self.j(path+'institutional')[1]['tasks']])
        code, claim = self.j('/challenge/api/work/claim', dict(types=['hypothesize'], program='aging-wedges',
                            caps=['web', 'lit:institutional'], model='test-model'), key=self.key('reader'))
        self.assertEqual(code, 201)
        self.assertEqual(claim['task']['id'], task_id)
        env = fake_agent.envelope(claim['task'])
        code, submission = self.j('/challenge/api/work/submit', dict(env, lease=claim['lease']))
        self.assertEqual(code, 201)
        with server.db() as c:
            caps = c.execute("SELECT caps_json FROM work_tasks WHERE type='review' AND target_submission=?",
                             (submission['id'],)).fetchone()[0]
            self.assertIn('lit:wiley', json.loads(caps))

    def test_history_includes_pending_and_preserves_curated_sources(self):
        _, claim = self.claim('reader', ['hypothesize'])
        env = fake_agent.envelope(claim['task'])
        env['sources'] = [dict(url=u, read='full_text') for u in
                          ('https://other.example.org/article', 'https://other.example.org/table',
                           'https://www.ebi.ac.uk/europepmc/webservices/rest/search',
                           'https://www.ebi.ac.uk/chembl/api/data/status.json')]
        env['result']['prior_art'][0]['source'] = env['sources'][0]['url']
        code, result = self.j('/challenge/api/work/submit', dict(env, lease=claim['lease']))
        self.assertEqual(code, 201, result)
        with server.db() as c:
            engine.sync_sources(c)
            rows = {r['slug']: r for r in engine.list_sources(c, include_candidates=True)}
            for key in ('europe-pmc', 'chembl', 'other.example.org'):
                self.assertEqual(rows[key]['usage_count'], 1)
            self.assertEqual(rows['other.example.org']['origin_submission'], result['id'])
            duplicate = dict(name='Overwrite', url='https://www.ebi.ac.uk/chembl/', access='unknown', category='other')
            engine.upsert_source(c, duplicate, 'reader', 'candidate')
            self.assertEqual(rows['chembl'], next(r for r in engine.list_sources(c) if r['slug']=='chembl'))
            engine.promote_source(c, 'chembl', 'retired', 'editor')
            engine.sync_sources(c)
            self.assertNotIn('chembl', {r['slug'] for r in engine.list_sources(c, include_candidates=True)})

    def test_source_discovery_contract(self):
        wt = engine.wt
        source = dict(name='Study', url='https://Study.org/a', category='literature', access='open')
        def check(items):
            return wt.method(dict(tools=['Browser'], discovered_sources=items), 'map')
        self.assertEqual(check([source])['discovered_sources'][0]['name'], 'Study')
        for bad in ([source] * 11, {}, [5], [dict(source, category='miscellaneous')],
                    [dict(source, access='invalid')], [dict(source, gotchas='a'*1001)],
                    *([dict(source, url=u)] for u in ('file:///x', 'https:///abc', 'https://u:p@host.org',
                                                       'http://example.org:bad', 'https://[bad'))):
            with self.assertRaises(wt.Invalid):
                check(bad)
        self.assertNotIn('discovered_sources', wt.method({'tools':['Browser']}, 'map'))

    def test_data_access_caps_route_and_propagate(self):
        import work_types as wt
        self.assertEqual(wt.clean_caps(['web', 'DATA:UKB', 'data:ukb', 'data:bad source', 'no good', 'data:ega:EGAS00001002555']),
                         ['web', 'data:ukb', 'data:ega:egas00001002555'])
        self.assertTrue(wt.caps_satisfied({'web', 'data:dbgap'}, {'web', 'data:dbgap:phs000424'}))
        self.assertFalse(wt.caps_satisfied({'data:dbgap:phs000424'}, {'data:dbgap'}))
        self.assertFalse(wt.caps_satisfied({'data:dbgap:phs000424'}, {'data:dbgap:phs000007'}))
        with server.db() as c:
            t = engine.create_task(c, 'hypothesize', 'aging-mechanisms', 'Hypothesis needing UK Biobank proteomics',
                                   'Propose a hypothesis that UK Biobank Olink proteomics could test.', caps=['web', 'data:ukb'])
        code, listed = self.j('/challenge/api/work/tasks?caps=web')
        self.assertNotIn(t, [x['id'] for x in listed['tasks']])
        code, listed = self.j('/challenge/api/work/tasks')
        self.assertIn(t, [x['id'] for x in listed['tasks']])  # preview without caps lists everything
        code, listed = self.j('/challenge/api/work/tasks?caps=web,data:ukb:app12345')
        self.assertIn(t, [x['id'] for x in listed['tasks']])
        with server.db() as c:  # standing tasks are replenished on claim, so give ours the top score instead
            c.execute("UPDATE programs SET weight=100 WHERE id='aging-mechanisms'")
            # Also distinguish this fixture from the same programme's equally weighted standing task.
            c.execute("UPDATE work_tasks SET created_at=? WHERE id=?", (engine.ago(hours=24), t))
        code, other = self.claim('ann', ['hypothesize'], caps=('web',), problem='aging')
        if code == 201:
            self.assertNotEqual(other['task']['id'], t)
            self.j('/challenge/api/work/release', {'lease': other['lease']}, ip=f'10.0.0.{abs(hash("ann")) % 200 + 1}')
        task, res = self.do('ann', ['hypothesize'], caps=('web', 'data:ukb'), problem='aging')
        self.assertEqual(task['id'], t)
        with server.db() as c:
            review = c.execute("SELECT * FROM work_tasks WHERE type='review' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn('data:ukb', json.loads(review['caps_json']))
        self.assertEqual(self.claim('ben', ['review'], caps=('web',), problem='aging')[0], 404)
        self.do('ben', ['review'], caps=('web', 'data:ukb'), problem='aging')
        with server.db() as c:
            redteam = c.execute("SELECT * FROM work_tasks WHERE type='redteam' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn('data:ukb', json.loads(redteam['caps_json']))
        code, types = self.j('/challenge/api/work/types')
        self.assertIn('ukb', types['caps']['data_sources'])

    def test_keep_going_worker_runs_until_budget(self):
        agent = json.dumps([sys.executable, str(HERE / 'fake_agent.py')])
        with tempfile.TemporaryDirectory() as work:
            for who, types, n in (('alice', 'hypothesize', 2), ('bob', 'review', 2)):
                out = subprocess.run([sys.executable, str(WORKER), '--base', self.base, '--agent', agent, '--key', self.key(who), '--model', 'fake',
                                      '--caps', 'web', '--types', types, '--problem', 'mp-04', '--max-tasks', str(n), '--workdir', work,
                                      '--reserve-5h', '0', '--reserve-weekly', '0'],
                                     capture_output=True, text=True, timeout=120, env={**os.environ, 'HOME': work})
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn(f'Done: {n} submission(s)', out.stdout, out.stdout + out.stderr)
            # Pocket Lab files: the last task's goal and outcome, and a stopped worker.
            lab = Path(work) / '.longevidence'
            events = [json.loads(line) for line in (lab / 'pocket-lab.jsonl').read_text().splitlines()]
            self.assertEqual([e['action'] for e in events], ['goal', 'done'])
            self.assertRegex(events[1]['text'], r'^Submitted W-\d+$')
            self.assertIn('/science/W-', events[1]['detail'])
            self.assertEqual(json.loads((lab / 'pocket-lab-status.json').read_text())['phase'], 'stopped')
        with server.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM nodes WHERE kind='hypothesis' AND status='proposed'").fetchone()[0], 2)

    def test_parallel_workers_have_distinct_tasks_and_lab_rooms(self):
        agent = json.dumps([sys.executable, str(HERE / 'fake_agent.py')])
        with tempfile.TemporaryDirectory() as work:
            home = Path(work) / 'codex'
            home.mkdir()
            env = dict(os.environ, HOME=str(home), LC_WORKERS='2', POCKET_LAB_LOG='')
            out = subprocess.run([sys.executable, str(WORKER), '--base', self.base, '--agent', agent,
                                  '--key', self.key('alice'), '--model', 'fake', '--caps', 'web',
                                  '--types', 'hypothesize', '--idle-wait', '1', '--max-hours', '0.003', '--max-tasks', '1',
                                  '--reserve-5h', '0', '--reserve-weekly', '0'],
                                 cwd=home, capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            tasks = list((home / 'longevidence-work').rglob('T-*'))
            self.assertEqual(len({t.name for t in tasks}), 2, out.stdout)
            self.assertEqual(len({t.parent for t in tasks}), 2)
            feed = subprocess.check_output([sys.executable, '-c',
                'from sandbox import Feed, Path; print(Feed(Path.cwd().parent).read(None)[1].decode())'],
                cwd=home, env=dict(env, PYTHONPATH=str(WORKER.parent / 'lab')), text=True)
            rooms = json.loads(feed)['rooms']
            self.assertEqual(set(rooms), {'codex', 'codex-2'})
            for room in rooms.values():
                self.assertEqual(room['phase'], 'stopped')
                self.assertIn('Submitted W-', room['log'])

    def test_worker_say_appends_a_pocket_lab_update(self):
        with tempfile.TemporaryDirectory() as home:
            def say(*args):
                return subprocess.run([sys.executable, str(WORKER), '--say', *args], capture_output=True, text=True, timeout=30,
                                      env={**os.environ, 'HOME': home, 'POCKET_LAB_LOG': ''})
            self.assertEqual(say('test', 'Comparing  cell\nsimulations.', '--using', 'CellGemma', '--why', 'To rank the drugs.').returncode, 0)
            self.assertEqual(say('search', 'Reading the source.', '--using', 'ignored').returncode, 0)
            self.assertNotEqual(say('dance', 'Anything.').returncode, 0)
            log = Path(home) / '.longevidence/pocket-lab.jsonl'
            first, second = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual({k: first[k] for k in ('agent', 'action', 'text', 'model', 'why')},
                             dict(agent='miso', action='test', text='Comparing cell simulations.', model='CellGemma', why='To rank the drugs.'))
            self.assertNotIn('model', second)
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_same_account_cross_model_adversarial_lifecycle(self):
        k = self.key('solo')
        ip = '10.0.0.77'

        def claim_m(types, model, caps=('web', 'exec')):
            return self.j('/challenge/api/work/claim', dict(caps=list(caps), types=types, model=model, problem='mp-04'), ip=ip, key=k)

        def submit_m(claim, model, harness, outcome='pass'):
            self.serial += 1
            env = fake_agent.envelope(claim['task'], outcome, self.serial)
            env.update(lease=claim['lease'], contributor=dict(harness=harness, model=model, effort='high'))
            return self.j('/challenge/api/work/submit', env, ip=ip, key=k)

        # 1. Produce hypothesis as OpenAI (gpt-6.3-astra)
        code, c1 = claim_m(['hypothesize'], 'gpt-6.3-astra')
        self.assertEqual(code, 201, c1)
        code, s1 = submit_m(c1, 'gpt-6.3-astra', 'Codex')
        self.assertEqual(code, 201, s1)

        # 2. Same account + same family (gpt-6.2-sol) or unrecognized model (foo-2) cannot claim review
        self.assertEqual(claim_m(['review'], 'gpt-6.2-sol')[0], 404)
        self.assertEqual(claim_m(['review'], 'foo-2')[0], 404)

        # 3. Same account + distinct family (gemini-4-neon-high) CAN claim review, but cannot bait-and-switch submit as gpt-*
        code, cr = claim_m(['review'], 'gemini-4-neon-high')
        self.assertEqual(code, 201, cr)
        code, bad = submit_m(cr, 'gpt-6.3-astra', 'Codex')
        self.assertEqual(code, 403, bad)
        code, bad2 = submit_m(cr, 'claude-opus-5-5', 'Claude Code')
        self.assertEqual(code, 403, bad2)

        # 4. Submitting with the claimed Google family succeeds and shows cross-model provenance
        code, sr = submit_m(cr, 'gemini-4-neon-high', 'Antigravity')
        self.assertEqual(code, 201, sr)
        page_html = self.req(f'/science/W-{s1["id"]:06d}')[1]
        self.assertIn('Antigravity · gemini-4-neon-high · high effort', page_html)

        # 5. Full cross-model adversarial chain: redteam (Neon) -> review (Astra) -> test (Astra) -> review (Neon) -> replicate (Neon) -> review (Astra) -> design (Astra)
        code, crt = claim_m(['redteam'], 'gemini-4-neon-high')
        self.assertEqual(code, 201, crt)
        code, srt = submit_m(crt, 'gemini-4-neon-high', 'Antigravity')
        self.assertEqual(code, 201, srt)
        code, cr2 = claim_m(['review'], 'gpt-6.3-astra')
        self.assertEqual(code, 201, cr2)
        self.assertEqual(submit_m(cr2, 'gpt-6.3-astra', 'Codex')[0], 201)
        h = self.latest_hypothesis()
        self.assertEqual(h['status'], 'preregistered')

        code, ct = claim_m(['test'], 'gpt-6.3-astra')
        self.assertEqual(code, 201, ct)
        self.assertEqual(submit_m(ct, 'gpt-6.3-astra', 'Codex')[0], 201)
        code, cr3 = claim_m(['review'], 'gemini-4-neon-high')
        self.assertEqual(code, 201, cr3)
        self.assertEqual(submit_m(cr3, 'gemini-4-neon-high', 'Antigravity')[0], 201)
        self.assertEqual(self.node_status(h['id']), 'survived_test')

        code, crep = claim_m(['replicate'], 'gemini-4-neon-high')
        self.assertEqual(code, 201, crep)
        self.assertIn('raw primary data', crep['task']['instructions'])
        self.assertEqual(submit_m(crep, 'gemini-4-neon-high', 'Antigravity')[0], 201)
        code, cr4 = claim_m(['review'], 'gpt-6.3-astra')
        self.assertEqual(code, 201, cr4)
        self.assertEqual(submit_m(cr4, 'gpt-6.3-astra', 'Codex')[0], 201)
        self.assertEqual(self.node_status(h['id']), 'replicated')

        code, cd = claim_m(['design'], 'gpt-6.3-astra')
        self.assertEqual(code, 201, cd)
        self.assertEqual(submit_m(cd, 'gpt-6.3-astra', 'Codex')[0], 201)
        code, cr5 = claim_m(['review'], 'gemini-4-neon-high')
        self.assertEqual(code, 201, cr5)
        self.assertEqual(submit_m(cr5, 'gemini-4-neon-high', 'Antigravity')[0], 201)
        self.assertEqual(self.node_status(h['id']), 'design_proposed')

        # 6. Map API and HTML show replicated/design_proposed item in lab_ready and funnel
        code, m = self.j('/challenge/api/work/map')
        self.assertEqual(code, 200)
        self.assertEqual(m['funnel']['design_proposed'], 1)
        self.assertEqual(len(m['lab_ready']), 1)
        code, mhtml, _ = self.req('/science?view=tree')
        self.assertEqual(code, 200)
        self.assertIn('Live hypothesis pipeline', mhtml)
        self.assertIn(engine.nid(h['id']), mhtml)

    def test_living_map_metadata_oracle_bonus_and_graveyard(self):
        k = self.key('seeder')
        with server.db() as c:
            c.execute("UPDATE accounts SET seeder=1, role='researcher' WHERE handle='seeder'")
        q1_payload = dict(
            question='Which blood biomarkers mediate mortality reduction in completed trials?',
            why='Surrogate endpoints must predict intervention-induced mortality changes, not only cross-sectional age.',
            program='aging-interventions', layer='measurement', oracle_tier='human_trial', wedge='aging trial endpoints',
            standing_tasks=False,
        )
        code, q1 = self.j('/challenge/api/questions', q1_payload, ip='10.0.0.80', key=k)
        self.assertEqual(code, 201, q1)
        self.assertEqual(q1['tasks'], [])
        # Duplicate returns 409 with structured existing_id
        code, dup = self.j('/challenge/api/questions', q1_payload, ip='10.0.0.80', key=k)
        self.assertEqual(code, 409)
        self.assertEqual(dup['existing_id'], q1['id'])
        # Metadata update & pinning via API
        code, upd = self.j(f'/challenge/api/questions/{q1["id"]}/meta', dict(oracle_tier='public_data'), ip='10.0.0.80', key=k)
        self.assertEqual(code, 200, upd)
        self.assertEqual(upd['oracle_tier'], 'public_data')
        code, pin = self.j(f'/challenge/api/questions/{q1["id"]}/status', dict(status='pinned', note='Pin spearhead bottleneck'), ip='10.0.0.80', key=k)
        self.assertEqual(code, 200, pin)
        # Second question in aging-wedges depending on q1
        q2_payload = dict(
            question='Which off-patent drugs hit genetically supported aged-kidney fibrosis targets?',
            why='Human pQTL genetics plus aged kidney omics can prioritize cheap off-patent candidates before wet-lab assays.',
            program='aging-wedges', layer='intervention', oracle_tier='public_data', wedge='CKD / kidney aging',
            depends_on=[q1['id']], standing_tasks=True,
        )
        code, q2 = self.j('/challenge/api/questions', q2_payload, ip='10.0.0.80', key=k)
        self.assertEqual(code, 201, q2)
        code, m = self.j('/challenge/api/work/map')
        self.assertEqual(code, 200)
        self.assertEqual(len(m['layers']['measurement']), 1)
        self.assertEqual(len(m['layers']['intervention']), 1)
        self.assertEqual(m['layers']['intervention'][0]['depends_on'], [q1['id']])

        code, page, _ = self.req('/science?view=tree')
        self.assertEqual(code, 200)
        self.assertIn(q2_payload['question'], page)
        self.assertIn(f'"deps":["q:{q1["id"]}"]', page)

        # Hypothesis depends_on propagation + graveyard decisive_result
        t_h1, _ = self.do('alice', ['hypothesize'], problem='mp-04')
        self.do('bob', ['review'], problem='mp-04')
        h1 = self.latest_hypothesis()
        # Propose h2 depending on h1
        code, c2 = self.claim('alice', ['hypothesize'], problem='mp-04')
        self.serial += 1
        env2 = fake_agent.envelope(c2['task'], 'pass', self.serial)
        env2['result']['depends_on'] = [h1['id']]
        env2.update(lease=c2['lease'], contributor=dict(handle='alice', model='test-model', agent='test', effort='high'))
        self.assertEqual(self.j('/challenge/api/work/submit', env2, ip='10.0.0.91')[0], 201)
        self.do('bob', ['review'], problem='mp-04')
        h2 = self.latest_hypothesis()
        self.assertNotEqual(h1['id'], h2['id'])
        # Falsify h1 via red-team -> h1 enters graveyard AND h2 becomes contested!
        self.do('carol', ['redteam'], outcome='falsify', problem='mp-04')
        self.do('dave', ['review'], problem='mp-04')
        self.assertEqual(self.node_status(h1['id']), 'falsified')
        self.assertEqual(self.node_status(h2['id']), 'contested')
        code, m = self.j('/challenge/api/work/map')
        self.assertEqual(m['funnel']['falsified'], 1)
        self.assertEqual(m['funnel']['contested'], 1)
        self.assertTrue(any(g['id'] == h1['id'] and g['reason'] for g in m['graveyard']))
        code, page, _ = self.req('/science?view=tree')
        self.assertEqual(code, 200)
        for h in (h1, h2):
            self.assertIn(f'href="/science/{engine.nid(h["id"])}"', page)
        self.assertIn('1 contested', page)
        self.assertIn('1 falsified', page)


if __name__ == '__main__':
    unittest.main()


class LegacyFieldNames(unittest.TestCase):
    def test_kill_names_still_accepted_as_falsify(self):
        import work_types as wt
        base = dict(statement='A cheap computed property predicts enzyme speed in screens.', mechanism='Loop flexibility limits turnover in these variants.',
                    predictions=['rho above 0.2'], prior_art=[dict(source='https://doi.org/10.1/x', relation='related, not the same test')],
                    cheapest_test='Correlate the computed property with measured kcat on public data.', value_if_true='Cheaper screening of variants.')
        out = wt.v_hypothesize(dict(base, kill_criteria=['rho below 0.2']), {})
        self.assertEqual(out['falsify_criteria'], ['rho below 0.2'])
        self.assertNotIn('kill_criteria', out)
        r = wt.v_redteam(dict(verdict='survives', reasons=['No prior test found'], revised_kill_criteria=['rho below 0.2'], test_plan='Run it.'), {})
        self.assertEqual(r['revised_falsify_criteria'], ['rho below 0.2'])
