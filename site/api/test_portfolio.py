import json
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import accounts
import engine
import handoffs
import knowledge as kb
import mission_events
import missions as ms
import portfolio_views as pv
import work_views


def setup_db():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    engine.migrate(c)
    accounts.migrate(c)
    ms.migrate(c)
    handoffs.migrate(c)
    pv.migrate(c)
    for pid, n, title in (('mp-02', 2, 'Cryopreservation'), ('aging', None, 'Aging biology')):
        c.execute('INSERT INTO problems(id,number,title,summary,created_at) VALUES(?,?,?,?,?)', (pid, n, title, title, engine.now()))
    for prog, pid in (('mp-02-frontier', 'mp-02'), ('aging-interventions', 'aging')):
        c.execute('INSERT INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)', (prog, pid, 'Program ' + prog, 'Goal', engine.now()))
    return c


def account(c, handle, anonymous=0, role='contributor'):
    return c.execute('INSERT INTO accounts(handle,anonymous,role,created_at) VALUES(?,?,?,?)', (handle, anonymous, role, engine.now())).lastrowid


def attempt(c, task_id, account_id, seconds, chosen=False, state='active', mission=True):
    task = c.execute('SELECT * FROM work_tasks WHERE id=?', (task_id,)).fetchone()
    lease = engine.token_hash(f'lease-{task_id}-{account_id}-{seconds}')
    c.execute('INSERT INTO leases(token_hash,task_id,handle,created_at,expires_at,account_id) VALUES(?,?,?,?,?,?)',
              (lease, task_id, 'x', engine.now(), engine.later(600), account_id))
    a = handoffs.start_attempt(c, lease, task, account_id, 'model', choice={'kind': 'mission', 'id': 'x'} if chosen else None)
    c.execute('UPDATE attempts SET state=? WHERE id=?', (state, a))
    c.execute('''INSERT INTO attempt_intervals(attempt_id,account_id,task_id,mission_id,program_id,chosen,model,started_at,ended_at,seconds)
                 VALUES(?,?,?,?,?,?,?,?,?,?)''', (a, account_id, task_id, task['mission_id'] if mission else None, task['program_id'], int(chosen),
                                                 'model', engine.ago(minutes=30), engine.now(), seconds))
    return a


def submission(c, task_id, kind, result, status='unreviewed', account_id=None, handle=None, report='', created_at=None):
    t = c.execute('SELECT program_id FROM work_tasks WHERE id=?', (task_id,)).fetchone()
    at = created_at or engine.now()
    return c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,result_json,report_md,digest,status,created_at,updated_at,account_id)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?)''', (task_id, kind, t['program_id'], handle, json.dumps(result), report,
                                                         f'digest-{task_id}-{kind}-{json.dumps(result)}', status, at, at, account_id)).lastrowid


class Portfolio(unittest.TestCase):
    def setUp(self):
        self.c = c = setup_db()
        self.addCleanup(c.close)
        ms.create_area(c, 'biotech', 'Enabling biotechnology', 'admin')
        ms.create_area(c, 'cryobiology', 'Cryobiology', 'admin', parent_id='biotech')
        ms.create_area(c, 'organ-repair', 'Organ repair', 'admin')
        ms.create_area(c, 'empty-area', 'Nothing here yet', 'admin')
        ms.link_area(c, 'cryobiology', 'program', 'mp-02-frontier', 'admin')
        ms.link_area(c, 'organ-repair', 'program', 'mp-02-frontier', 'admin')   # cross-link: same program under two areas
        self.q = engine.create_node(c, 'mp-02-frontier', 'question', 'Which cryoprotectant mixtures protect tissue with the least toxicity?', 'pinned', {})
        self.q2 = engine.create_node(c, 'mp-02-frontier', 'question', 'Does simulation add predictive value?', 'open', {'depends_on': [self.q]})
        self.m = ms.create_mission(c, dict(slug='cryo-sim', program_id='mp-02-frontier', title='Computational cryoprotectant discovery',
                                           objective='Find out whether molecular simulation beats the mixture model.', priority='P0', target_share=0.2,
                                           next_decision='Which partition is held out?',
                                           milestones=[dict(key='audit', title='Audit the workbook', required_evidence='A rerunnable table')],
                                           links=[dict(target_type='question', target_id=self.q, relation='evidence')]), 'admin', reason='Flagship for organ banking')
        self.task = engine.create_task(c, 'map', 'mp-02-frontier', 'Audit the workbook units', 'Check units and ratios.', question_id=self.q2)
        c.execute('UPDATE work_tasks SET mission_id=? WHERE id=?', (self.m['id'], self.task))
        self.alice = account(c, 'alice', anonymous=1)
        self.bob = account(c, 'bob')
        attempt(c, self.task, self.alice, 1800, state='abandoned')           # predecessor, hands off
        attempt(c, self.task, self.bob, 3600, chosen=True)                     # successor, chose this mission
        mission_events.record(c, 'decision.needed', 'system', scope='mp-02', entity=('mission', self.m['id']), reason='Approve the held-out split')
        c.commit()

    def add_findings(self):
        c = self.c
        other = engine.create_task(c, 'hypothesize', 'aging-interventions', 'Connect intervention papers', 'Find overlooked links.')
        self.hyp = submission(c, self.task, 'hypothesize', dict(statement='Rapamycin and acarbose converge on the same hepatic network.',
                                                                cheapest_test='Compare ITP liver transcriptomes for both drugs.'),
                              status='agent_accepted', account_id=self.bob)
        self.falsified = submission(c, self.task, 'test', dict(outcome='falsified', decisive_result='The held-out R2 dropped to 0.41.'),
                                    account_id=self.alice)
        self.waiting = submission(c, self.task, 'map', dict(summary='Three datasets cover cryoprotectant toxicity.', open_questions=['Which is largest?']))
        self.old = submission(c, self.task, 'audit', dict(claim='An old claim.', verdict='supported'), status='human_accepted',
                              created_at=engine.ago(days=30))
        self.elsewhere = submission(c, other, 'hypothesize', dict(statement='A finding in another area.'), handle='dana')
        submission(c, self.task, 'review', dict(verdict='accept'), status='recorded')
        c.commit()

    def test_findings_newest_first_with_summaries_and_counts(self):
        self.add_findings()
        f = pv.findings(self.c)
        ids = [x['id'] for x in f['items']]
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertNotIn('review', [x['kind'] for x in f['items']])
        by = {x['id']: x for x in f['items']}
        self.assertEqual(by[self.hyp]['headline'], 'Rapamycin and acarbose converge on the same hepatic network.')
        self.assertEqual(by[self.hyp]['detail'], 'How to test: Compare ITP liver transcriptomes for both drugs.')
        self.assertEqual((by[self.hyp]['bucket'], by[self.hyp]['by']), ('checked', 'bob'))
        self.assertEqual((by[self.falsified]['bucket'], by[self.falsified]['by']), ('ruled_out', 'anonymous'))
        self.assertEqual(by[self.waiting]['bucket'], 'waiting')
        self.assertEqual(by[self.waiting]['mission']['slug'], 'cryo-sim')
        self.assertEqual(f['counts'], dict(new=4, checked=1, waiting=2, ruled_out=1))
        self.assertEqual([x['id'] for x in pv.findings(self.c, show='ruled_out')['items']], [self.falsified])

    def test_findings_respect_scopes_and_missions(self):
        self.add_findings()
        steward = {x['id'] for x in pv.findings(self.c, {'mp-02'})['items']}
        self.assertNotIn(self.elsewhere, steward)
        self.assertIn(self.hyp, steward)
        self.assertEqual(pv.findings(self.c, set())['items'], [])
        ms.add_link(self.c, self.m['id'], 'submission', str(self.elsewhere), 'evidence', 'admin')
        mission = {x['id'] for x in pv.findings(self.c, mission_id=self.m['id'])['items']}
        self.assertEqual(mission, {self.hyp, self.falsified, self.waiting, self.old, self.elsewhere})

    def test_findings_on_the_mission_page_and_portfolio(self):
        self.add_findings()
        ms.set_milestone_status(self.c, self.m['id'], 'audit', 'done', 'admin')
        page = pv.mission_page(self.c, 'cryo-sim')
        self.assertIn('Rapamycin and acarbose converge', page)
        self.assertIn('How to test: Compare ITP liver transcriptomes', page)
        self.assertIn('1 of 1', page)
        self.assertIn(f'/science/W-{self.falsified:06d}', page)
        admin = pv.admin_page(self.c, dict(handle='danduma'), None, {}, 'csrf')
        self.assertIn('id="findings"', admin)
        self.assertIn('A finding in another area.', admin)
        self.assertIn('1 of 1', admin)
        steward = pv.admin_page(self.c, dict(handle='cryo'), {'mp-02'}, {'findings': ['ruled_out']}, 'csrf')
        self.assertIn('The held-out R2 dropped to 0.41.', steward)
        self.assertNotIn('Rapamycin and acarbose converge', steward)
        self.assertNotIn('A finding in another area.', steward)

    def test_public_and_private_projections(self):
        private = pv.snapshot(self.c, fresh=True)
        public = pv.snapshot(self.c, public=True)
        m = private['missions'][0]
        self.assertEqual(m['stalled_attempts'] + m['active_attempts'], 2)
        self.assertEqual([d['text'] for d in m['decisions_needed']], ['Which partition is held out?', 'Approve the held-out split'])
        pm = public['missions'][0]
        for k in pv.PRIVATE:
            self.assertNotIn(k, pm)
        self.assertTrue(all('att' not in n for n in public['nodes']))
        blob = json.dumps(public)
        for secret in ('Approve the held-out split', 'lease', 'heartbeat', 'quota', 'lck_', 'token'):
            self.assertNotIn(secret, blob)
        self.assertEqual(pm['priority'], 'P0')
        self.assertEqual(pm['public_reason']['text'], 'Flagship for organ banking')

    def test_totals_match_intervals_and_cross_links_count_once(self):
        data = pv.snapshot(self.c, fresh=True)
        measured = self.c.execute('SELECT SUM(seconds) FROM attempt_intervals').fetchone()[0] / 3600
        t = data['totals']
        self.assertAlmostEqual(t['auto_hours'] + t['chosen_hours'], measured, 2)
        self.assertAlmostEqual(t['chosen_hours'], 1.0, 2)
        roots = [n for n in data['nodes'] if n['parent'] is None]
        self.assertAlmostEqual(sum(sum(n['h']) for n in roots), measured, 2)
        progs = [n for n in data['nodes'] if n['id'] == 'p:mp-02-frontier']
        self.assertEqual(len(progs), 1)
        self.assertEqual(progs[0]['parent'], 'a:cryobiology')
        organ = next(n for n in data['nodes'] if n['id'] == 'a:organ-repair')
        self.assertIn('p:mp-02-frontier', organ['cross'])
        self.assertEqual(organ['h'], [0, 0])
        m = data['missions'][0]
        self.assertAlmostEqual(m['auto_hours'] + m['chosen_hours'], measured, 2)
        self.assertEqual(m['open_tasks'], self.c.execute("SELECT COUNT(*) FROM work_tasks WHERE status='open' AND (mission_id=? OR question_id=?)",
                                                         (self.m['id'], self.q)).fetchone()[0])
        self.assertEqual(sum(n['open'] for n in roots), self.c.execute("SELECT COUNT(*) FROM work_tasks WHERE status='open'").fetchone()[0])
        # The linked question sits under the mission; its dependent stays under the program and links across.
        nodes = {n['id']: n for n in data['nodes']}
        self.assertEqual(nodes['q:%d' % self.q]['parent'], 'm:cryo-sim')
        self.assertEqual(nodes['q:%d' % self.q2]['deps'], ['q:%d' % self.q])

    def test_two_author_continuation_credits_both_once_and_keeps_anonymity(self):
        self.c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,result_json,report_md,digest,status,account_id,created_at,updated_at)
                          VALUES(?,'map','mp-02-frontier','bob','{}','r','d1','agent_accepted',?,?,?)''', (self.task, self.bob, engine.now(), engine.now()))
        self.c.commit()
        m = pv.snapshot(self.c, fresh=True, public=True)['missions'][0]
        self.assertEqual(m['contributors'], dict(named=['bob'], anonymous=1))
        page = pv.mission_page(self.c, 'cryo-sim')
        self.assertIn('bob, anonymous', page)
        self.assertNotIn('alice', page)
        self.assertIn('/challenge/account?mission=cryo-sim', page)
        self.assertIn('Flagship for organ banking', page)

    def test_goals_are_data_and_inherit_down_the_tree(self):
        import goals
        now = engine.now()
        for i, (gid, title) in enumerate((('repair', 'Repair damage'), ('measure', 'Measure aging'))):
            self.c.execute('INSERT INTO goals(id,title,aim,position,example_node,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
                           (gid, title, 'Aim ' + gid, i, self.q, now, now))
        self.c.execute("INSERT INTO goal_links VALUES('repair','area','cryobiology',?)", (now,))
        self.c.execute("INSERT INTO goal_links VALUES('measure','question',?,?)", (str(self.q2), now))
        body = json.dumps(dict(guide=dict(topic='Mixtures', result='Two mixtures beat the rest.', next_step='Test them on tissue.',
                                          anchor='N-%06d' % self.q, expected='pinned', steps=[])))
        self.c.execute('UPDATE nodes SET body_json=? WHERE id=?', (body, self.q))
        tags = goals.question_goals(self.c)
        self.assertEqual(tags[self.q], ['repair'])       # from the area holding its program
        self.assertEqual(tags[self.q2], ['measure'])     # its own link wins
        html = work_views.science_tree(self.c, goal='repair')
        data = json.loads(html.split('id="lz-data">')[1].split('</script>')[0])
        self.assertEqual([g['id'] for g in data['goals']], ['repair', 'measure'])
        self.assertEqual(data['goal'], 'repair')
        q = next(n for n in data['nodes'] if n['id'] == 'q:%d' % self.q)
        self.assertEqual(q['result']['next'], 'Test them on tissue.')
        self.assertIn('aria-pressed="true"', html.split('data-goal="repair"')[1][:40])
        self.c.execute("UPDATE goals SET title='Repair and replace' WHERE id='repair'")
        self.assertIn('Repair and replace', work_views.science_tree(self.c))

    def test_empty_area_and_no_work_are_visible(self):
        self.c.execute("UPDATE work_tasks SET status='closed'")
        self.c.execute("UPDATE attempts SET state='abandoned'")
        self.c.commit()
        data = pv.snapshot(self.c, fresh=True)
        empty = next(n for n in data['nodes'] if n['id'] == 'a:empty-area')
        self.assertEqual((empty['open'], empty['h'], empty['ev']), (0, [0, 0], [0, 0, 0, 0]))
        m = data['missions'][0]
        self.assertTrue(m['pinned_no_work'])
        q = next(n for n in data['nodes'] if n['id'] == 'q:%d' % self.q)
        self.assertEqual(q['op'][0]['kind'], 'pinned')
        html = work_views.science_tree(self.c, focus='a:empty-area', lens='opportunities')
        self.assertIn('Nothing here yet', html)
        self.assertIn('No work is queued for this mission.', html)
        self.assertIn('id="lz-data"', html)
        self.assertNotIn('</script><', html.split('id="lz-data">')[1].split('</script>')[0])

    def test_unknown_is_not_zero(self):
        task = engine.create_task(self.c, 'map', 'aging-interventions', 'Legacy claim', 'Old client.')
        self.c.execute('INSERT INTO leases(token_hash,task_id,handle,created_at,expires_at) VALUES(?,?,?,?,?)', ('legacy', task, 'x', engine.now(), engine.later(60)))
        self.c.commit()
        data = pv.snapshot(self.c, fresh=True)
        node = next(n for n in data['nodes'] if n['id'] == 'p:aging-interventions')
        self.assertEqual((node['h'], node['u']), ([0, 0], 1))
        self.assertEqual(work_views.map_value(node, 'activity'), 'unknown')
        empty = next(n for n in data['nodes'] if n['id'] == 'a:empty-area')
        self.assertEqual(work_views.map_value(empty, 'activity'), '0 h')

    def test_scopes_limit_a_steward(self):
        data = pv.snapshot(self.c, scopes={'aging'})
        self.assertEqual(data['missions'], [])
        self.assertTrue(all(n.get('problem') in (None, 'aging') or n['type'] == 'area' for n in data['nodes']))
        self.assertNotIn('p:mp-02-frontier', {n['id'] for n in data['nodes']})

    def test_stale_snapshot_is_reused_until_the_cursor_moves_and_survives_a_failed_read(self):
        first = pv.snapshot(self.c, fresh=True)
        self.c.execute("UPDATE missions SET title='Renamed quietly'")   # no event: cursor unchanged
        self.assertEqual(pv.snapshot(self.c)['missions'][0]['title'], first['missions'][0]['title'])
        ms.revise_mission(self.c, 'cryo-sim', {'priority': 'P1'}, 'admin', 'Second priority now')
        self.c.execute("UPDATE portfolio_snapshots SET built_at=?", (engine.ago(minutes=1),))
        again = pv.snapshot(self.c)
        self.assertEqual(again['missions'][0]['priority'], 'P1')
        self.assertEqual(again['missions'][0]['public_reason']['text'], 'Second priority now')
        original = pv.build

        def broken(c):
            raise sqlite3.OperationalError('database is locked')
        pv.build = broken
        self.addCleanup(setattr, pv, 'build', original)
        degraded = pv.snapshot(self.c, fresh=True)
        self.assertIn('database is locked', degraded['degraded'])
        self.assertEqual(degraded['missions'][0]['priority'], 'P1')

    def test_readers_get_the_last_snapshot_while_one_rebuilds(self):
        pv.snapshot(self.c, fresh=True)
        ms.revise_mission(self.c, 'cryo-sim', {'priority': 'P1'}, 'admin', 'Second priority now')
        self.c.execute("UPDATE portfolio_snapshots SET built_at=?", (engine.ago(minutes=1),))
        with pv._rebuild:   # another request is rebuilding: do not join in, do not wait
            self.assertNotEqual(pv.snapshot(self.c)['missions'][0]['priority'], 'P1')
        self.assertEqual(pv.snapshot(self.c)['missions'][0]['priority'], 'P1')

    def test_commons_links_back_to_missions(self):
        g = kb.Graph()
        g.challenge(self.c, 'https://example.org/challenge')
        self.assertEqual(g.records['M-cryo-sim'][0], 'mission')
        self.assertEqual(g.records['M-cryo-sim'][3], 'https://example.org/science/missions/cryo-sim')
        self.assertIn(('M-cryo-sim', 'mission_evidence', kb.ref('N', self.q)), g.edges)
        self.assertNotIn('Approve the held-out split', str(g.records))

    def test_operations_from_the_desk_form(self):
        batch = pv.operations({'mission': ['cryo-sim'], 'action': ['steer'], 'revision': ['1'], 'priority': ['P0'], 'target_share': ['25'],
                               'brief': ['b'], 'next_decision': [''], 'reason': ['Protect ITP']})
        self.assertEqual(batch['base_revisions'], {'cryo-sim': 1})
        self.assertEqual(batch['operations'][0]['changes']['target_share'], 0.25)
        self.assertIsNone(batch['operations'][0]['changes']['next_decision'])
        rows = pv._diff_rows({'results': [{'mission': 'cryo-sim', 'diff': {'priority': ['P1', 'P0']}}]})
        self.assertEqual(rows, [('cryo-sim', 'priority', 'P1', 'P0')])


class Routes(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        server.ratelimit.buckets = server.ratelimit.Buckets()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_db = server.DB_PATH
        server.DB_PATH = str(Path(self.tmp.name) / 'p.db')
        self.addCleanup(setattr, server, 'DB_PATH', self.old_db)
        server.TASKS_DIR = Path(__file__).resolve().parents[1] / 'dist/challenge/tasks'
        server.init_db()
        with server.db() as c:
            ms.create_area(c, 'cryobiology', 'Cryobiology', 'admin')
            ms.link_area(c, 'cryobiology', 'problem', 'mp-02', 'admin')
            ms.create_mission(c, dict(slug='cryo-sim', program_id='mp-02-frontier', title='Computational cryoprotectant discovery',
                                      objective='Find out whether simulation helps.'), 'admin')
            admin = account(c, 'boss', role='admin')
            self.admin = accounts.new_session(c, admin)
            self.user = accounts.new_session(c, account(c, 'carol'))
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.http.shutdown(), self.http.server_close()))
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def get(self, path, sid=None):
        req = urllib.request.Request(self.base + path, headers={'Cookie': f'lc_user={sid}'} if sid else {})
        opener = urllib.request.build_opener(type('NoRedirect', (urllib.request.HTTPRedirectHandler,), {'redirect_request': lambda *a: None}))
        try:
            with opener.open(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_public_routes(self):
        code, page = self.get('/science?view=tree&focus=m:cryo-sim&lens=priorities')
        self.assertEqual(code, 200)
        self.assertIn('Computational cryoprotectant discovery', page)
        self.assertIn('"focus":"m:cryo-sim"', page)
        self.assertIn('data-fold="all"', page)
        self.assertNotIn('All branches as a list', page)
        self.assertIn('Live hypothesis pipeline', page)
        code, page = self.get('/science/missions/cryo-sim')
        self.assertEqual(code, 200)
        self.assertIn('Work on this mission', page)
        self.assertEqual(self.get('/science/missions/nope')[0], 404)
        code, body = self.get('/challenge/api/map/landscape?after=0')
        data = json.loads(body)
        self.assertEqual(code, 200)
        self.assertIn('mission.created', [e['type'] for e in data['events']])
        self.assertNotIn('decisions_needed', body)
        self.assertEqual(self.get('/challenge/api/map/landscape?after=x')[0], 400)

    def test_admin_portfolio_needs_an_admin_or_steward(self):
        self.assertEqual(self.get('/challenge/admin/portfolio')[0], 303)
        self.assertEqual(self.get('/challenge/admin/portfolio', self.user)[0], 403)
        code, page = self.get('/challenge/admin/portfolio?sort=hours&dir=desc', self.admin)
        self.assertEqual(code, 200)
        self.assertIn('No work queued', page)
        self.assertIn('/challenge/admin/live', page)
        code, page = self.get('/challenge/admin/portfolio?mission=cryo-sim', self.admin)
        self.assertIn('Preview change', page)

    def post(self, path, form, sid):
        import urllib.parse
        req = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(form).encode(), headers={'Cookie': f'lc_user={sid}'})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_desk_previews_then_applies_through_the_command_service(self):
        try:
            import director  # noqa: F401
        except ImportError:
            self.skipTest('command service not installed')
        with self.server.db() as c:
            csrf = accounts.session(c, self.admin)['csrf']
        form = dict(csrf=csrf, mission='cryo-sim', revision='1', action='steer', priority='P2', target_share='', brief='', next_decision='',
                    reason='Exploratory until the audit lands')
        self.assertEqual(self.post('/challenge/admin/portfolio/preview', dict(form, csrf='wrong'), self.admin)[0], 403)
        code, page = self.post('/challenge/admin/portfolio/preview', form, self.admin)
        self.assertEqual(code, 200, page)
        self.assertIn('Apply this change', page)
        with self.server.db() as c:
            self.assertEqual(ms.mission(c, 'cryo-sim')['priority'], 'P1')
        batch = __import__('html').unescape(page.split('name="batch" value="')[1].split('"')[0])
        code, page = self.post('/challenge/admin/portfolio/apply', dict(csrf=csrf, batch=batch), self.admin)
        self.assertEqual(code, 200)
        self.assertIn('Applied', page)
        with self.server.db() as c:
            self.assertEqual(ms.mission(c, 'cryo-sim')['priority'], 'P2')
        page = self.get('/science/missions/cryo-sim')[1]
        self.assertIn('Exploratory until the audit lands', page)

    def test_desk_sets_mission_goals(self):
        import goals
        with self.server.db() as c:
            if not goals.goals(c):
                for i, (gid, title) in enumerate((('treat', 'Test treatments'), ('repair', 'Repair damage'))):
                    c.execute('INSERT INTO goals(id,title,position,created_at,updated_at) VALUES(?,?,?,?,?)', (gid, title, i, engine.now(), engine.now()))
            ids = [g['id'] for g in goals.goals(c)][:2]
            csrf = accounts.session(c, self.admin)['csrf']
        page = self.get('/challenge/admin/portfolio?mission=cryo-sim', self.admin)[1]
        self.assertIn('Preview goals', page)
        self.assertIn(f'name="goal" value="{ids[0]}"', page)
        form = [('csrf', csrf), ('mission', 'cryo-sim'), ('revision', '1'), ('action', 'goals'), ('goal', ids[0]), ('goal', ids[1]),
                ('reason', 'Goals set from the portfolio')]
        code, page = self.post('/challenge/admin/portfolio/preview', form, self.admin)
        self.assertEqual(code, 200, page)
        with self.server.db() as c:
            self.assertEqual(goals.linked(c, 'mission', 'cryo-sim'), [])
        batch = __import__('html').unescape(page.split('name="batch" value="')[1].split('"')[0])
        code, page = self.post('/challenge/admin/portfolio/apply', dict(csrf=csrf, batch=batch), self.admin)
        self.assertIn('Applied', page)
        with self.server.db() as c:
            self.assertEqual(goals.linked(c, 'mission', 'cryo-sim'), ids)
        page = self.get('/challenge/admin/portfolio?mission=cryo-sim', self.admin)[1]
        self.assertIn(f'value="{ids[1]}" checked', page)


if __name__ == '__main__':
    unittest.main()
