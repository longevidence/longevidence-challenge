"""Director API and people over real HTTP: roles (admin, steward in and out of scope, researcher, contributor, research
API keys, anonymous), revoked and demoted sign-ins, forged ids, stale previews, idempotent apply, undo, the desk using the
same command service, the Activity log and per-person history, the old admins table folding into accounts, and the GitHub
device flow against a fake GitHub."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import accounts
import director_auth
import engine
import mission_events
import goals
import server

HERE = Path(__file__).resolve().parent


class FakeGitHub(BaseHTTPRequestHandler):
    users = {'tok-founder': {'id': 1222380, 'login': 'danduma'}, 'tok-sci': {'id': 777, 'login': 'cryo-sci'}}
    approved = {}          # device_code -> token
    slow = set()

    def log_message(self, *a):
        pass

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode()).items()}
        if form.get('client_id') != 'cid':
            return self.reply({'error': 'incorrect_client_credentials'})
        if self.path == '/login/device/code':
            FakeGitHub.n = getattr(FakeGitHub, 'n', 0) + 1
            return self.reply({'device_code': f'dev-{FakeGitHub.n}', 'user_code': f'ABCD-{FakeGitHub.n:04d}', 'verification_uri': 'https://github.com/login/device',
                               'interval': 1, 'expires_in': 900})
        assert self.path == '/login/oauth/access_token' and form['grant_type'] == director_auth.GRANT
        code = form['device_code']
        if code in self.slow:
            self.slow.discard(code)
            return self.reply({'error': 'slow_down'})
        if code in self.approved:
            tok = self.approved.pop(code)
            return self.reply({'access_token': tok} if tok else {'error': 'access_denied'})
        self.reply({'error': 'authorization_pending'})

    def do_GET(self):
        self.reply(self.users[self.headers['Authorization'].removeprefix('Bearer ')])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


MISSION = dict(slug='cpa-sim-value', program_id='mp-02-frontier', title='Does simulation beat the mixture model?',
               objective='Find out whether molecular simulation adds predictive value over the published cryoprotectant mixture model.',
               priority='P1', milestones=[dict(key='audit', title='Audit the workbook')])
RUBISCO = dict(slug='rubisco-kinetics', program_id='mp-04-frontier', title='Rubisco kinetics atlas',
               objective='Collect measured Rubisco kinetics with assay conditions.', priority='P2')


class Director(unittest.TestCase):
    def setUp(self):
        server.ratelimit.buckets = server.ratelimit.Buckets()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        server.DB_PATH = str(Path(self.tmp.name) / 'director.db')
        server.TASKS_DIR = HERE.parent / 'dist/challenge/tasks'
        server.init_db()
        self.gh = ThreadingHTTPServer(('127.0.0.1', 0), FakeGitHub)
        threading.Thread(target=self.gh.serve_forever, daemon=True).start()
        gh = f'http://127.0.0.1:{self.gh.server_port}'
        for k, v in dict(GITHUB_CLIENT_ID='cid', GITHUB_CLIENT_SECRET='shh', GITHUB_OAUTH=gh, GITHUB_API=gh).items():
            self.addCleanup(setattr, accounts, k, getattr(accounts, k))
            setattr(accounts, k, v)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(self.stop)
        self.ids = {}
        self.cred = {}
        for handle, role, areas in (('founder', 'admin', []), ('cryo', 'steward', ['mp-02']), ('rubi', 'steward', ['mp-04']),
                                    ('rita', 'researcher', []), ('carl', 'contributor', [])):
            with server.db() as c:
                aid = c.execute('INSERT INTO accounts(handle,github_login,role,seeder,created_at) VALUES(?,?,?,?,?)',
                                (handle, handle, role, int(role != 'contributor'), engine.now())).lastrowid
                for pb in areas:
                    c.execute('INSERT INTO account_areas(account_id,problem_id,created_at) VALUES(?,?,?)', (aid, pb, engine.now()))
                self.ids[handle] = aid
                self.cred[handle] = director_auth.issue(c, aid, 'test')
        self.cpa = self.apply('founder', [dict(op='create_mission', mission=MISSION)], 'Start the flagship question.')['changes'][0]
        self.rub = self.apply('founder', [dict(op='create_mission', mission=RUBISCO)], 'Rubisco kinetics.')['changes'][0]

    def stop(self):
        for s in (self.http, self.gh):
            s.shutdown()
            s.server_close()

    # ---- helpers ----
    def req(self, path, data=None, form=None, cookie=None, auth=None, method=None):
        headers = {'X-Forwarded-For': '10.3.0.1'}
        raw = None
        if data is not None:
            raw, headers['Content-Type'] = json.dumps(data).encode(), 'application/json'
        if form is not None:
            raw, headers['Content-Type'] = urllib.parse.urlencode(form, doseq=True).encode(), 'application/x-www-form-urlencoded'
        if cookie:
            headers['Cookie'] = cookie
        if auth:
            headers['Authorization'] = 'Bearer ' + auth
        try:
            with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(self.base + path, data=raw, headers=headers, method=method)) as r:
                body = r.read().decode()
                return r.status, (json.loads(body) if 'json' in r.headers.get('Content-Type', '') else body), r.headers
        except urllib.error.HTTPError as e:
            with e:
                body = e.read().decode()
                return e.code, (json.loads(body) if 'json' in e.headers.get('Content-Type', '') else body), e.headers

    def api(self, who, path, data=None):
        code, body, _ = self.req('/challenge/admin/api/' + path, data, auth=self.cred.get(who, who))
        return code, body

    def apply(self, who, ops, reason='Testing the director.', key=None, base=None, expect=200):
        self.n = getattr(self, 'n', 0) + 1
        code, body = self.api(who, 'apply', dict(operations=ops, reason=reason, idempotency_key=key or f'key-{self.n:06d}', base_revisions=base or {}))
        self.assertEqual(code, expect, body)
        return body

    def mission(self, slug):
        with server.db() as c:
            return dict(c.execute('SELECT * FROM missions WHERE slug=?', (slug,)).fetchone())

    def session(self, who):
        with server.db() as c:
            return 'lc_user=' + accounts.new_session(c, self.ids[who])

    def desk(self, who, form, page='/challenge/admin'):
        cookie = self.session(who)
        html = self.req(page, cookie=cookie)[1]
        csrf = html.split('name="csrf" value="')[1].split('"')[0]
        return self.req('/challenge/admin/action', form=dict(form, csrf=csrf), cookie=cookie)

    def audit(self, **where):
        with server.db() as c:
            q = ' AND '.join(f'{k}=?' for k in where) or '1'
            return [dict(r) for r in c.execute(f'SELECT * FROM audit_events WHERE {q} ORDER BY id', tuple(where.values()))]

    # ---- tests ----
    def test_steward_requests(self):
        with server.db() as c:
            aid = c.execute("INSERT INTO accounts(handle,github_login,role,created_at) VALUES('vitri','vitri','contributor',?)", (engine.now(),)).lastrowid
            self.cred['vitri'] = director_auth.issue(c, aid, 'test')
        port = self.api('vitri', 'portfolio')[1]
        self.assertIn('mp-02', [p['id'] for p in port['problems']])
        self.assertNotIn('waiting', port['steward_requests'])
        ask = dict(op='request_steward', problem='mp-02', note='I run vitrification experiments and want to steer the simulation work.')
        r = self.apply('vitri', [ask], reason='Asking to help with cryopreservation')
        rid = r['changes'][0]['entity'][1]
        self.apply('vitri', [ask], expect=409)                                                         # one pending request per area
        self.apply('vitri', [dict(op='request_steward', problem='nope', note='Ten characters at least.')], expect=404)
        self.apply('cryo', [dict(op='request_steward', problem='mp-02', note='I already look after this one.')], expect=409)
        # still no powers until an admin decides
        self.apply('vitri', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], expect=403)
        self.assertEqual(self.api('vitri', 'portfolio')[1]['steward_requests']['mine'][0]['status'], 'pending')
        self.assertEqual([w['id'] for w in self.api('founder', 'portfolio')[1]['steward_requests']['waiting']], [rid])
        # stewards can't decide; admins can, from the skill or the desk
        self.apply('cryo', [dict(op='decide_steward_request', request=rid, approve=True)], expect=403)
        code, page, _ = self.req('/challenge/admin', cookie=self.session('founder'))
        self.assertIn('Steward requests (1)', page)
        self.assertIn('I run vitrification experiments', page)
        code, _, _ = self.desk('founder', dict(do='command', op='decide_steward_request', request=str(rid), approve='true', note='Welcome'))
        self.assertEqual(code, 303)
        with server.db() as c:
            self.assertEqual(accounts.areas(c, aid), ['mp-02'])
            self.assertEqual(c.execute('SELECT role FROM accounts WHERE id=?', (aid,)).fetchone()[0], 'steward')
        self.apply('vitri', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')])
        self.apply('founder', [dict(op='decide_steward_request', request=rid, approve=True)], expect=409)   # already decided
        # a declined request grants nothing
        with server.db() as c:
            other = c.execute("INSERT INTO accounts(handle,github_login,role,created_at) VALUES('rubifan','rubifan','contributor',?)", (engine.now(),)).lastrowid
            self.cred['rubifan'] = director_auth.issue(c, other, 'test')
        r2 = self.apply('rubifan', [dict(op='request_steward', problem='mp-04', note='I want to help with Rubisco kinetics.')])
        self.apply('founder', [dict(op='decide_steward_request', request=r2['changes'][0]['entity'][1], approve=False, note='Not yet')])
        with server.db() as c:
            self.assertEqual(accounts.areas(c, other), [])
        # all of it is in the public direction log
        types = [e['type'] for e in self.req('/challenge/api/direction?action=steward.')[1]['events']]
        self.assertEqual(sorted(types), ['steward.approved', 'steward.declined', 'steward.requested', 'steward.requested'])
        self.assertIn('asked to steward', self.req('/challenge/activity?type=direction')[1])

    def test_anyone_can_start_a_problem_area_and_steer_it(self):
        with server.db() as c:
            aid = c.execute("INSERT INTO accounts(handle,github_login,role,created_at) VALUES('sysbio','sysbio','contributor',?)", (engine.now(),)).lastrowid
            self.cred['sysbio'] = director_auth.issue(c, aid, 'test')
        r = self.apply('sysbio', [
            dict(op='create_problem', id='systems-bio', title='Systems biology of aging interventions',
                 summary='Find overlooked connections between intervention papers through shared networks.'),
            dict(op='create_mission', mission=dict(slug='overlooked-links', program_id='systems-bio-frontier', title='Overlooked links',
                                                   objective='Find intervention pairs that act through the same network and test them.')),
            dict(op='link_goal', target_type='mission', target_id='overlooked-links', goal='Test treatments')],
            reason='Start the systems biology area')
        self.assertTrue(r['links']['log'].endswith(f'/challenge/activity?type=direction&request={r["request_id"]}'))
        with server.db() as c:
            acct = c.execute('SELECT role FROM accounts WHERE id=?', (aid,)).fetchone()
            self.assertEqual(acct['role'], 'steward')
            self.assertEqual(accounts.areas(c, aid), ['systems-bio'])
            self.assertEqual(c.execute("SELECT problem_id FROM programs WHERE id='systems-bio-frontier'").fetchone()[0], 'systems-bio')
        port = self.api('sysbio', 'portfolio')[1]
        self.assertEqual(port['who']['areas'], ['systems-bio'])
        self.assertIn('overlooked-links', [m['slug'] for m in port['missions']])
        # their area only
        self.apply('sysbio', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], expect=403)
        self.apply('sysbio', [dict(op='set_priority', mission='overlooked-links', priority='P0')])
        # a contributor with no areas gets pointed at create_problem
        r = self.api('carl', 'apply', dict(operations=[dict(op='set_priority', mission='cpa-sim-value', priority='P0')], reason='Try it',
                                           idempotency_key='carl-try-0001', base_revisions={}))
        self.assertEqual(r[0], 403)
        self.assertIn('create_problem', r[1]['error'])
        # a taken id is refused
        self.apply('carl', [dict(op='create_problem', id='systems-bio', title='Again', summary='Twenty characters of summary text.')], expect=400)

    def test_public_direction_log(self):
        with server.db() as c:   # donor machine events share the table and stay private
            mission_events.record(c, 'checkpoint.saved', 'cryo', scope='mp-02', entity=('attempt', 1), after=dict(checkpoint_id=1))
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0'),
                            dict(op='link_goal', target_type='mission', target_id='cpa-sim-value', goal='Test treatments')],
                   reason='Make it the flagship')
        with server.db() as c:
            c.execute("UPDATE accounts SET anonymous=1 WHERE handle='rubi'")
        self.apply('rubi', [dict(op='set_priority', mission='rubisco-kinetics', priority='P1')], reason='Quietly bump it')
        code, page, _ = self.req('/challenge/activity?type=direction')
        self.assertEqual(code, 200)
        self.assertIn('Direction log', page)
        self.assertIn('Make it the flagship', page)
        self.assertIn('created the mission', page)
        self.assertIn('set the goals of', page)
        self.assertIn('Quietly bump it', page)
        self.assertNotIn('>rubi<', page)
        self.assertNotIn('lcd_', page)
        self.assertNotIn('director.signin', page)
        code, body, _ = self.req('/challenge/api/direction')
        self.assertEqual(code, 200)
        types = {e['type'] for e in body['events']}
        self.assertIn('mission.steered', types)
        self.assertFalse(types & {'director.signin', 'director.revoked', 'checkpoint.saved'})
        self.assertNotIn('lcd_', json.dumps(body))
        self.assertIn('anonymous', {e['who'] for e in body['events']})
        flagship = next(e for e in body['events'] if e['reason'] == 'Make it the flagship' and e['type'] == 'mission.steered')
        self.assertEqual(flagship['who'], 'cryo')
        # filters
        only = self.req('/challenge/api/direction?person=cryo')[1]['events']
        self.assertTrue(only and all(e['who'] == 'cryo' or e['target'] == 'cryo' for e in only))
        self.assertEqual(self.req('/challenge/api/direction?person=rubi')[1]['events'], [])   # anonymous people can't be looked up
        goals_only = self.req('/challenge/api/direction?action=goals.')[1]['events']
        self.assertEqual({e['type'] for e in goals_only}, {'goals.set'})
        page = self.req(f'/challenge/activity?type=direction&request={flagship["request"]}')[1]
        self.assertIn('Make it the flagship', page)
        self.assertNotIn('Quietly bump it', page)
        self.assertIn('>Direction</a>', self.req('/challenge/activity')[1])

    def test_goals(self):
        with server.db() as c:
            titles = {g['title']: g['id'] for g in goals.goals(c)}
            q = engine.create_node(c, 'mp-02-frontier', 'question', 'Which mixtures are least toxic?', 'open', {})
            c.execute("INSERT INTO mission_links(mission_id,target_type,target_id,relation,created_at) VALUES(?,?,?,?,?)",
                      (self.mission('cpa-sim-value')['id'], 'question', str(q), 'evidence', engine.now()))
        self.assertIn('Test treatments', titles)
        port = self.api('cryo', 'portfolio')[1]
        self.assertIn('Test treatments', [g['title'] for g in port['goals']])
        # a steward attaches goals inside their area, by title or id
        r = self.apply('cryo', [dict(op='link_goal', target_type='mission', target_id='cpa-sim-value', goal='test treatments'),
                                dict(op='link_goal', target_type='mission', target_id='cpa-sim-value', goal=titles['Repair damage'])])
        with server.db() as c:
            self.assertEqual(set(goals.linked(c, 'mission', 'cpa-sim-value')), {titles['Test treatments'], titles['Repair damage']})
            self.assertEqual(set(goals.question_goals(c)[q]), {titles['Test treatments'], titles['Repair damage']})
        self.assertEqual(set(self.api('cryo', 'missions/cpa-sim-value')[1]['goals']), {titles['Test treatments'], titles['Repair damage']})
        self.apply('cryo', [dict(op='unlink_goal', target_type='mission', target_id='cpa-sim-value', goal='Repair damage')])
        with server.db() as c:
            self.assertEqual(goals.linked(c, 'mission', 'cpa-sim-value'), [titles['Test treatments']])
        # undo restores the earlier list; set_goals replaces it
        self.apply('cryo', [dict(op='undo', receipt=r['receipt_id'])])
        with server.db() as c:
            self.assertEqual(goals.linked(c, 'mission', 'cpa-sim-value'), [])
        self.apply('cryo', [dict(op='set_goals', target_type='program', target_id='mp-02-frontier', goals=['Repair damage'])])
        self.apply('cryo', [dict(op='set_goals', target_type='question', target_id=q, goals=['Find causes'])])
        with server.db() as c:
            self.assertEqual(goals.question_goals(c)[q], [titles['Find causes']])
        # scopes: other areas, areas themselves, unknown goals
        self.apply('cryo', [dict(op='link_goal', target_type='mission', target_id='rubisco-kinetics', goal='Find causes')], expect=403)
        self.apply('rita', [dict(op='link_goal', target_type='mission', target_id='cpa-sim-value', goal='Find causes')], expect=403)
        self.apply('founder', [dict(op='create_area', id='systems-bio', title='Systems biology of interventions')])
        self.apply('cryo', [dict(op='link_goal', target_type='area', target_id='systems-bio', goal='Find causes')], expect=403)
        self.apply('founder', [dict(op='link_goal', target_type='area', target_id='systems-bio', goal='Test treatments')])
        with server.db() as c:
            self.assertEqual(goals.linked(c, 'area', 'systems-bio'), [titles['Test treatments']])
        self.apply('cryo', [dict(op='link_goal', target_type='mission', target_id='cpa-sim-value', goal='Cure everything')], expect=404)
        events = self.api('cryo', 'events?after=0&type=goals.')[1]['events']
        self.assertTrue(events)

    def test_findings(self):
        with server.db() as c:
            ids = {}
            for slug, prog, text in (('cpa-sim-value', 'mp-02-frontier', 'Glycerol toxicity tracks membrane permeability.'),
                                     ('rubisco-kinetics', 'mp-04-frontier', 'Rubisco turnover is limited by assay temperature.')):
                m = c.execute('SELECT id FROM missions WHERE slug=?', (slug,)).fetchone()[0]
                task = engine.create_task(c, 'hypothesize', prog, 'Connect the papers', 'Find overlooked links.')
                c.execute('UPDATE work_tasks SET mission_id=? WHERE id=?', (m, task))
                ids[slug] = c.execute('''INSERT INTO work_submissions(task_id,type,program_id,result_json,report_md,digest,status,created_at,updated_at)
                                          VALUES(?,?,?,?,?,?,?,?,?)''', (task, 'hypothesize', prog, json.dumps(dict(statement=text, cheapest_test='Rerun it.')),
                                                                         '', 'd-' + slug, 'unreviewed', engine.now(), engine.now())).lastrowid
        self.assertEqual(self.req('/challenge/admin/api/findings')[0], 401)
        self.assertEqual(self.api('rita', 'findings')[1]['items'], [])                          # no areas: nothing to read
        code, body = self.api('cryo', 'findings')
        self.assertEqual(code, 200, body)
        self.assertEqual([f['id'] for f in body['items']], [ids['cpa-sim-value']])
        self.assertEqual(body['items'][0]['detail'], 'How to test: Rerun it.')
        self.assertTrue(body['items'][0]['url'].endswith(f'/science/W-{ids["cpa-sim-value"]:06d}'))
        self.assertEqual(body['counts']['waiting'], 1)
        self.assertEqual(self.api('cryo', 'findings?mission=rubisco-kinetics')[0], 403)
        self.assertEqual(self.api('cryo', 'findings?show=bogus')[0], 400)
        code, body = self.api('founder', 'findings?mission=rubisco-kinetics')
        self.assertEqual([f['id'] for f in body['items']], [ids['rubisco-kinetics']])
        self.assertEqual(len(self.api('founder', 'findings')[1]['items']), 2)

    def test_roles_and_scopes(self):
        self.assertEqual(self.req('/challenge/admin/api/portfolio')[0], 401)                     # anonymous
        with server.db() as c:
            key = accounts.new_key(c, self.ids['cryo'])
        code, body = self.api(key, 'portfolio')                                                  # research API keys never steer
        self.assertEqual(code, 403)
        self.assertIn('can’t steer', body['error'])
        for who in ('rita', 'carl'):
            code, port = self.api(who, 'portfolio')                                             # anyone signed in reads their own (empty) areas
            self.assertEqual((code, port['missions'], port['who']['areas']), (200, [], []))
            self.apply(who, [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], expect=403)
        code, port = self.api('cryo', 'portfolio')
        self.assertEqual(code, 200)
        self.assertEqual(port['who'], dict(handle='cryo', role='steward', areas=['mp-02']))
        self.assertIsNone(self.api('founder', 'portfolio')[1]['who']['areas'])
        # steward inside their area: steer, pause, resume, checks, decisions
        r = self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0'),
                                dict(op='steer', mission='cpa-sim-value', changes=dict(brief='Audit first, then compare.')),
                                dict(op='pause', mission='cpa-sim-value'), dict(op='resume', mission='cpa-sim-value'),
                                dict(op='schedule_check', mission='cpa-sim-value', type='audit', title='Reproduce the held-out R2 of 0.928',
                                     instructions='Recompute the held-out R2 from the published workbook and say exactly which rows were used.'),
                                dict(op='record_decision', mission='cpa-sim-value', decision='Simulation waits for the baseline audit.',
                                     next_decision='Is the baseline reproducible?'),
                                dict(op='set_program_weight', program='mp-02-frontier', weight=1.5)])
        m = self.mission('cpa-sim-value')
        self.assertEqual((m['priority'], m['status'], m['next_decision'], m['revision']), ('P0', 'active', 'Is the baseline reproducible?', 6))
        task = r['changes'][4]['entity'][1]
        with server.db() as c:
            self.assertEqual(c.execute('SELECT mission_id FROM work_tasks WHERE id=?', (task,)).fetchone()[0], m['id'])
        # steward outside their area, and admin-only operations
        self.apply('cryo', [dict(op='set_priority', mission='rubisco-kinetics', priority='P0')], expect=403)
        self.apply('rubi', [dict(op='pause', mission='cpa-sim-value')], expect=403)
        self.apply('cryo', [dict(op='set_program_weight', program='mp-04-frontier', weight=0)], expect=403)
        self.apply('cryo', [dict(op='set_problem_weight', problem='mp-02', weight=5)], expect=403)
        self.apply('cryo', [dict(op='create_area', id='enabling', title='Enabling biotechnology')], expect=403)
        self.assertEqual(self.api('cryo', 'missions/rubisco-kinetics')[0], 403)
        self.assertEqual(self.api('cryo', 'missions/cpa-sim-value')[0], 200)
        self.assertEqual(self.mission('rubisco-kinetics')['priority'], 'P2')
        # stewards only see events in their areas
        events = self.api('cryo', 'events?after=0')[1]['events']
        self.assertTrue(events)
        self.assertTrue(all(e['scope'] in ('mp-02', None) for e in events))
        self.assertFalse([e for e in events if e['entity_type'] == 'mission' and e['entity_id'] == str(self.rub['entity'][1])])

    def test_steward_cannot_move_agent_time_between_areas(self):
        self.apply('cryo', [dict(op='set_share', mission='cpa-sim-value', target_share=0.2)], expect=403)
        self.apply('cryo', [dict(op='steer', mission='cpa-sim-value', changes=dict(target_share=0.2))], expect=403)
        self.apply('cryo', [dict(op='steer', mission='cpa-sim-value', changes=dict(protected=[dict(what='ITP', kind='program', id='mp-02-frontier', min_share=0.1)]))], expect=403)
        self.apply('cryo', [dict(op='create_mission', mission=dict(MISSION, slug='cpa-two', target_share=0.3))], expect=403)
        # protecting a commitment without a share is the steward's call
        self.apply('cryo', [dict(op='steer', mission='cpa-sim-value', changes=dict(protected=[dict(what='ITP', kind='program', id='mp-02-frontier')]))])
        self.apply('founder', [dict(op='set_share', mission='cpa-sim-value', target_share=0.2)])
        self.assertEqual(self.mission('cpa-sim-value')['target_share'], 0.2)
        with server.db() as c:
            refused = c.execute("SELECT COUNT(*) FROM rejected_actions WHERE actor='cryo'").fetchone()[0]
        self.assertEqual(refused, 4)

    def test_forged_and_unknown_ids(self):
        self.apply('cryo', [dict(op='schedule_check', mission='cpa-sim-value', program='mp-04-frontier', type='audit', title='A check in the wrong place',
                                 instructions='This check names a mission in one area and a program in another one, which must fail.')], expect=400)
        self.apply('founder', [dict(op='steer', mission='99999', changes=dict(priority='P0'))], expect=404)
        self.apply('founder', [dict(op='set_program_weight', program='no-such-program', weight=1)], expect=404)
        self.apply('founder', [dict(op='nuke_everything')], expect=400)
        self.apply('founder', [dict(op='steer', mission='cpa-sim-value', changes=dict(program_id='mp-04-frontier'))], expect=400)
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], base={'rubisco-kinetics': 1}, expect=403)
        self.apply('cryo', [dict(op='request_review', submission=424242)], expect=404)
        self.apply('cryo', [dict(op='set_question_status', question=424242, status='pinned', note='Pin the main question.')], expect=404)
        # a failed batch leaves nothing behind
        before = self.mission('cpa-sim-value')
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0'), dict(op='set_priority', mission='rubisco-kinetics', priority='P0')], expect=403)
        self.assertEqual(self.mission('cpa-sim-value'), before)

    def test_preview_writes_nothing_and_stale_bases_return_the_diff(self):
        events = len(self.audit())
        code, prev = self.api('cryo', 'preview', dict(operations=[dict(op='set_priority', mission='cpa-sim-value', priority='P0')], base_revisions={'cpa-sim-value': 1}))
        self.assertEqual(code, 200, prev)
        self.assertTrue(prev['preview'])
        self.assertEqual(prev['changes'][0]['after'], {'priority': 'P0'})
        for k in ('before', 'after', 'displaced', 'protected', 'unmet', 'displaced_without_protection'):
            self.assertIn(k, prev)
        self.assertEqual(self.mission('cpa-sim-value')['priority'], 'P1')
        self.assertEqual(len(self.audit()), events)
        self.apply('founder', [dict(op='set_priority', mission='cpa-sim-value', priority='P2')], base={'cpa-sim-value': 1})
        code, body = self.api('cryo', 'preview', dict(operations=[dict(op='set_priority', mission='cpa-sim-value', priority='P0')], base_revisions={'cpa-sim-value': 1}))
        self.assertEqual(code, 409)
        self.assertEqual(body['current_revision'], 2)
        self.assertEqual(body['diff']['priority'], ['P1', 'P2'])
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], base={'cpa-sim-value': 1}, expect=409)
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], base={'cpa-sim-value': 2})

    def test_idempotency_and_undo(self):
        ops = [dict(op='set_priority', mission='cpa-sim-value', priority='P0')]
        first = self.apply('cryo', ops, key='protect-itp-0001')
        again = self.apply('cryo', ops, key='protect-itp-0001')
        self.assertTrue(again['replayed'])
        self.assertEqual(again['receipt_id'], first['receipt_id'])
        self.assertEqual(self.mission('cpa-sim-value')['revision'], 2)
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P2')], key='protect-itp-0001', expect=409)
        self.assertTrue(first['events'])
        self.assertIn('/challenge/admin/activity?request=receipt-', first['links']['activity'])
        undo = self.apply('cryo', [first['undo']], 'That was premature.')
        m = self.mission('cpa-sim-value')
        self.assertEqual((m['priority'], m['revision']), ('P1', 3))
        self.apply('cryo', [first['undo']], expect=409)                        # already undone
        self.assertIn('undid receipt', undo['changes'][0]['summary'])

    def test_revoked_and_demoted_holders_lose_access_at_once(self):
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], key='demote-test-01')
        # demote mid-session: the same credential is refused, and so is a replay of an earlier request
        self.assertEqual(self.desk('founder', dict(do='set_role', handle='cryo', role='contributor', reason='Stepping back.'))[0], 303)
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P1')], expect=403)
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], key='demote-test-01', expect=403)
        self.assertEqual(self.api('cryo', 'portfolio')[1]['missions'], [])
        self.desk('founder', dict(do='set_role', handle='cryo', role='steward'))
        self.assertEqual(self.api('cryo', 'portfolio')[0], 200)
        # an admin revokes the sign-in from the People page
        with server.db() as c:
            cred_id = c.execute('SELECT id FROM director_credentials WHERE account_id=?', (self.ids['cryo'],)).fetchone()[0]
        code, page, _ = self.req(f'/challenge/admin/people/{self.ids["cryo"]}', cookie=self.session('founder'))
        self.assertIn('Research director sign-ins', page)
        self.assertEqual(self.desk('founder', dict(do='revoke_director', credential=cred_id, reason='Lost laptop.'), f'/challenge/admin/people/{self.ids["cryo"]}')[0], 303)
        code, body = self.api('cryo', 'portfolio')
        self.assertEqual(code, 401)
        self.assertIn('revoked', body['error'])
        # stewards can't revoke other people's sign-ins; holders sign out themselves
        self.assertEqual(self.desk('rubi', dict(do='revoke_director', credential=cred_id))[0], 403)
        self.assertEqual(self.api('rubi', 'logout', {})[0], 200)
        self.assertEqual(self.api('rubi', 'portfolio')[0], 401)

    def test_desk_uses_the_same_command_service(self):
        code, _, h = self.desk('cryo', {'do': 'command', 'op': 'pause', 'mission': 'cpa-sim-value', 'reason': 'Waiting for the audit.'})
        self.assertEqual(code, 303, h)
        self.assertEqual(self.mission('cpa-sim-value')['status'], 'paused')
        code, _, _ = self.desk('cryo', {'do': 'command', 'op': 'steer', 'mission': 'cpa-sim-value', 'changes.brief': 'Audit, then compare.'})
        self.assertEqual(self.mission('cpa-sim-value')['brief'], 'Audit, then compare.')
        self.assertEqual(self.desk('cryo', {'do': 'command', 'op': 'pause', 'mission': 'rubisco-kinetics'})[0], 403)
        self.assertEqual(self.desk('cryo', {'do': 'set_program_weight', 'program': 'mp-02-frontier', 'weight': '2'})[0], 303)
        paused = self.audit(type='mission.paused')
        self.assertEqual((paused[0]['channel'], paused[0]['actor'], paused[0]['reason']), ('web', 'cryo', 'Waiting for the audit.'))
        self.assertEqual(self.audit(type='program.weight')[0]['channel'], 'web')
        with server.db() as c:
            self.assertEqual(c.execute("SELECT channel FROM rejected_actions WHERE actor='cryo'").fetchone()[0], 'web')

    def test_every_step_shows_in_the_activity_log_and_history(self):
        self.apply('cryo', [dict(op='set_priority', mission='cpa-sim-value', priority='P0')], 'Make it the flagship.')
        self.apply('cryo', [dict(op='set_priority', mission='rubisco-kinetics', priority='P0')], expect=403)
        self.desk('founder', dict(do='set_role', handle='rita', role='steward', reason='Runs the Rubisco work.'))
        self.desk('founder', dict(do='set_areas', account=self.ids['rita'], area=['mp-04'], reason='Rubisco.'))
        self.assertEqual(self.api('rita', 'missions/rubisco-kinetics')[0], 200)
        with server.db() as c:
            cred = c.execute('SELECT id FROM director_credentials WHERE account_id=?', (self.ids['carl'],)).fetchone()[0]
        self.desk('founder', dict(do='revoke_director', credential=cred, reason='Not needed.'))
        types = {e['type'] for e in self.audit()}
        self.assertTrue({'mission.created', 'mission.steered', 'account.role', 'account.areas', 'director.signin', 'director.revoked'} <= types)
        steer = self.audit(type='mission.steered')[0]
        self.assertEqual((steer['channel'], steer['actor_account_id'], steer['reason'], steer['scope']), ('skill', self.ids['cryo'], 'Make it the flagship.', 'mp-02'))
        self.assertEqual(json.loads(steer['before_json']), {'priority': 'P1'})
        admin = self.session('founder')
        code, page, _ = self.req('/challenge/admin/activity', cookie=admin)
        self.assertEqual(code, 200)
        for text in ('Activity log', 'mission.steered', 'account.areas', 'director.revoked', 'Make it the flagship.', 'Refused', 'outside your areas'):
            self.assertIn(text, page)
        page = self.req('/challenge/admin/activity?person=cryo', cookie=admin)[1]
        self.assertIn('mission.steered', page)
        self.assertNotIn('account.areas', page)
        page = self.req('/challenge/admin/activity?area=mp-04&type=mission.', cookie=admin)[1]
        self.assertIn('mission.created', page)
        self.assertNotIn('Make it the flagship.', page)
        page = self.req(f'/challenge/admin/people/{self.ids["rita"]}', cookie=admin)[1]
        for text in ('account.role', 'account.areas', 'Runs the Rubisco work.', 'mp-04'):
            self.assertIn(text, page)
        page = self.req('/challenge/admin/people?q=ri', cookie=admin)[1]
        self.assertIn('rita', page)
        self.assertNotIn('>founder<', page)
        self.assertEqual(self.req('/challenge/admin/activity', cookie=self.session('cryo'))[0], 403)
        self.assertIn('sign-in', self.req('/challenge/admin/people', cookie=self.session('carl'))[1])
        self.assertNotIn(self.cred['cryo'], json.dumps(self.audit()))

    def test_old_admins_table_folds_into_accounts(self):
        with server.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS admins(handle TEXT PRIMARY KEY, role TEXT NOT NULL, scopes_json TEXT NOT NULL DEFAULT \'[]\', token_hash TEXT UNIQUE NOT NULL, created_by TEXT, created_at TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0)')
            for h, role, scopes in (('rita', 'steward', ['mp-04']), ('carl', 'owner', ['*']), ('ghost', 'steward', ['mp-01'])):
                c.execute('INSERT INTO admins VALUES(?,?,?,?,?,?,0)', (h, role, json.dumps(scopes), 'hash-' + h, 'cli', engine.now()))
            accounts.migrate(c)
            roles = dict(c.execute("SELECT handle, role FROM accounts WHERE handle IN ('rita','carl')").fetchall())
            self.assertEqual(roles, {'rita': 'steward', 'carl': 'admin'})
            self.assertEqual(accounts.areas(c, self.ids['rita']), ['mp-04'])
            self.assertEqual([r['handle'] for r in accounts.legacy_admins(c)], ['ghost'])
            accounts.migrate(c)   # repeat startup changes nothing
            self.assertEqual(accounts.areas(c, self.ids['rita']), ['mp-04'])
        self.assertIn('ghost', self.req('/challenge/admin/people', cookie=self.session('founder'))[1])
        self.assertEqual(self.api('rita', 'missions/rubisco-kinetics')[0], 200)

    def test_device_flow_signs_in_against_github(self):
        code, start, _ = self.req('/challenge/auth/device/start', dict(label='laptop · Claude Code'))
        self.assertEqual(code, 200, start)
        self.assertTrue(start['user_code'].startswith('ABCD-'))
        self.assertEqual(start['verification_uri'], 'https://github.com/login/device')
        self.assertNotIn('dev-', json.dumps(start))                           # GitHub's device code stays on the server
        poll = lambda: self.req('/challenge/auth/device/poll', dict(device_id=start['device_id']))
        self.assertEqual(poll()[:2], (202, dict(status='pending', interval=1)))
        dev = f'dev-{FakeGitHub.n}'
        FakeGitHub.slow.add(dev)
        self.assertEqual(poll()[1]['interval'], 6)
        FakeGitHub.approved[dev] = 'tok-founder'
        code, done, _ = poll()
        self.assertEqual(code, 200, done)
        self.assertTrue(done['credential'].startswith('lcd_'))
        self.assertEqual((done['handle'], done['role']), ('danduma', 'admin'))   # LC_ADMIN_GITHUB_IDS
        self.assertEqual(poll()[0], 410)                                        # used once
        code, port = self.api(done['credential'], 'portfolio')
        self.assertEqual(code, 200)
        with server.db() as c:
            row = c.execute("SELECT * FROM director_credentials WHERE label='laptop · Claude Code'").fetchone()
            self.assertNotEqual(row['token_hash'], done['credential'])
            self.assertIsNotNone(row['last_used_at'])
        self.assertNotIn(done['credential'], json.dumps(self.audit()))
        # a new GitHub user gets a contributor account: signed in, but steering is refused until an admin gives a role
        code, start, _ = self.req('/challenge/auth/device/start', {})
        FakeGitHub.approved[f'dev-{FakeGitHub.n}'] = 'tok-sci'
        code, done, _ = self.req('/challenge/auth/device/poll', dict(device_id=start['device_id']))
        self.assertEqual((code, done['role']), (200, 'contributor'))
        self.assertEqual(self.api(done['credential'], 'portfolio')[0], 200)
        # declined on GitHub
        code, start, _ = self.req('/challenge/auth/device/start', {})
        FakeGitHub.approved[f'dev-{FakeGitHub.n}'] = None
        self.assertEqual(self.req('/challenge/auth/device/poll', dict(device_id=start['device_id']))[0], 403)
        self.assertEqual(self.req('/challenge/auth/device/poll', dict(device_id='x' * 30))[0], 410)
        # the credential only works on the director API
        self.assertEqual(self.req('/challenge/api/work/me', auth=done['credential'])[0], 401)

    def test_account_page_revoke_route(self):
        with server.db() as c:
            sess = accounts.session(c, self.session('cryo').split('=', 1)[1])
            html = director_auth.account_section(c, sess)
            cred = c.execute('SELECT id FROM director_credentials WHERE account_id=?', (self.ids['cryo'],)).fetchone()[0]
            other = c.execute('SELECT id FROM director_credentials WHERE account_id=?', (self.ids['rubi'],)).fetchone()[0]
        self.assertIn('Research director sign-ins', html)
        cookie = 'lc_user=' + self.session('cryo').split('=', 1)[1]
        with server.db() as c:
            csrf = accounts.session(c, cookie.split('=', 1)[1])['csrf']
        self.assertEqual(self.req('/challenge/account/director/revoke', form=dict(csrf=csrf, credential=other), cookie=cookie)[0], 303)
        self.assertEqual(self.api('rubi', 'portfolio')[0], 200)                 # not theirs to revoke
        self.req('/challenge/account/director/revoke', form=dict(csrf=csrf, credential=cred), cookie=cookie)
        self.assertEqual(self.api('cryo', 'portfolio')[0], 401)


if __name__ == '__main__':
    unittest.main()
