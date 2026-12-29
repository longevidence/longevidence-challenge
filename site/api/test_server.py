import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
import accounts
import engine
import server
import review_store


class ResponseWrites(unittest.TestCase):
    def test_disconnect_releases_knowledge_and_request_slots(self):
        from unittest.mock import MagicMock, patch
        api = server.knowledge_api
        for failure in ([BrokenPipeError], [None, ConnectionResetError]):
            h = object.__new__(server.Handler)
            h.command, h.path, h.headers = 'GET', '/api/kb/stats', {}
            h.client_address = ('127.0.0.1', 1)
            h.request_version, h.requestline = 'HTTP/1.1', 'GET /api/kb/stats HTTP/1.1'
            h.wfile = MagicMock()
            h.wfile.write.side_effect = failure
            with patch.object(api.kb, 'DSN', 'test'), patch.object(api.kb, 'connect') as db, \
                    patch.object(api, 'query', return_value={}), patch.object(api, 'SLOTS') as slots, \
                    patch.object(server.ratelimit, 'inflight') as inflight, patch.object(h, 'log_message') as log, \
                    self.assertNoLogs():
                h.do_GET()
            self.assertTrue(h.close_connection)
            self.assertEqual(h.wfile.write.call_count, len(failure))
            log.assert_called_once()
            db.return_value.__exit__.assert_called_once_with(None, None, None)
            slots.release.assert_called_once()
            inflight.release.assert_called_once()

    def test_query_error_is_still_logged_and_answered(self):
        from unittest.mock import Mock, patch
        api = server.knowledge_api
        h = Mock(headers={})
        with patch.object(api.kb, 'DSN', 'test'), patch.object(api.kb, 'connect'), \
                patch.object(api, 'query', side_effect=ConnectionResetError), self.assertLogs(level='ERROR'):
            api.handle(h, '/api/kb/stats', {}, '', None)
        h.send.assert_called_once_with(503, {'error': 'Knowledge temporarily unavailable'})


class PublicWorkflow(unittest.TestCase):
    def setUp(self):
        server.ratelimit.buckets = server.ratelimit.Buckets()   # every test talks from 127.0.0.1
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        server.DB_PATH=str(Path(self.tmp.name)/'cards.db')
        server.TASKS_DIR=Path(__file__).resolve().parents[1]/'dist/challenge/tasks'
        server.init_db()
        self.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.base=f'http://127.0.0.1:{self.http.server_port}'
        self.addCleanup(self.stop)
        task=server.load_tasks()['LC-001']
        self.card=dict(task_id='LC-001',verdict='not_established',source=dict(doi=task['source']['doi']),
          summary='A test of a specific source-based conclusion.',fields=[dict(field=f,answer='Unknown',location='Methods') for f in task['fields']],
          contributor=dict(handle='alice',model='test-agent'),card_markdown='Source-linked evidence draft. '*15)
        with server.db() as c:
            self.key=accounts.new_key(c,c.execute("INSERT INTO accounts(handle,created_at) VALUES('alice',?)",(engine.now(),)).lastrowid)
    def stop(self):
        self.http.shutdown();self.http.server_close();self.thread.join()
    def request(self,path,data=None,key=True):
        raw=None if data is None else json.dumps(data).encode()
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+self.key} if key else {})}
        req=urllib.request.Request(self.base+path,data=raw,headers=headers)
        try:
            with urllib.request.urlopen(req) as r:return r.status,r.read().decode()
        except urllib.error.HTTPError as e:
            with e: return e.code,e.read().decode()
    def test_submit_review_and_readback_use_real_public_event_contract(self):
        self.assertEqual(self.request('/challenge/api/submit',self.card,key=False)[0],401)
        status,body=self.request('/challenge/api/submit',self.card);self.assertEqual(status,201)
        card=json.loads(self.request('/challenge/api/submissions/1')[1])
        self.assertEqual(card['status'],'unreviewed');self.assertEqual(card['review_version'],0)
        with server.db() as c:self.assertEqual(server.counts(),{})
        result=review_store.record_review(server.db,1,'accepted','bob','human','I checked the primary source and its limits.',review_store.REPOSITORY+'/issues/1',0,card['content_sha256'])
        card=json.loads(self.request('/challenge/api/submissions/1')[1])
        self.assertEqual(card['status'],'accepted');self.assertEqual(card['review_version'],result['id'])
        self.assertEqual(card['reviews'][0]['reviewer'],'bob')
        self.assertEqual(server.counts()['LC-001']['not_established'],1)
        feed=json.loads(self.request('/challenge/api/activity')[1]);self.assertEqual([r['event_type'] for r in feed['events']],['submission.created','review.recorded'])
        self.assertNotIn('ip_hash',json.dumps(feed));self.assertNotIn('salt',json.dumps(card))
        html=self.request('/challenge/c/1')[1];self.assertIn('bob',html);self.assertIn('Review and corrections',html)
    def test_duplicate_and_invalid_cards_do_not_create_extra_events(self):
        self.assertEqual(self.request('/challenge/api/submit',self.card)[0],201)
        self.assertEqual(self.request('/challenge/api/submit',self.card)[0],409)
        self.assertEqual(self.request('/challenge/api/submit',{})[0],400)
        self.assertEqual(len(json.loads(self.request('/challenge/api/activity')[1])['events']),1)
    def test_public_review_writes_are_not_authorized(self):
        self.assertEqual(self.request('/challenge/api/review',dict(status='accepted'))[0],404)
    def test_empty_pages_and_bad_cursor_have_clear_responses(self):
        for path in ['/challenge/review','/challenge/activity','/challenge/activity?who=nobody']:
            code,body=self.request(path);self.assertEqual(code,200);self.assertIn('<h1>',body)
        self.assertIn('<h1>Leaderboard</h1>',self.request('/challenge/credits')[1])
        self.assertEqual(self.request('/challenge/api/activity?after=bad')[0],400)
    def test_public_total_does_not_confuse_recent_list_limit_with_all_contributions(self):
        self.request('/challenge/api/submit',self.card)
        with server.db() as c:
            original=c.execute('SELECT * FROM submissions WHERE id=1').fetchone()
            for i in range(2,202):
                c.execute("INSERT INTO submissions(task_id,verdict,card_json,card_md,digest,via,created_at) VALUES(?,?,?,?,?,?,?)",('LC-001','not_established',original['card_json'],original['card_md'],str(i),'test',original['created_at']))
        code,html=self.request('/challenge/contributions')
        self.assertEqual(code,200)
        self.assertTrue('201 cards so far' in html, 'Public total must include cards beyond the 200-item recent list.')

    def test_routing_protocol_one(self):
        self.routing_roundtrip(1)

    def test_routing_protocol_two(self):
        self.routing_roundtrip(2)

    def routing_roundtrip(self, protocol):
        import os
        from unittest.mock import patch
        import fake_agent

        def claim(kind, model, status=201):
            payload = dict(protocol=protocol, caps=['web','exec'], types=[kind],
                           program='aging-interventions', model=model)
            code, body = self.request('/challenge/api/work/claim', payload)
            self.assertEqual(code, status, body)
            return json.loads(body)

        def submit(ticket, model, n):
            payload = fake_agent.envelope(ticket['task'], serial=n)
            payload.update(lease=ticket['lease'])
            payload['contributor']['model'] = model
            code, body = self.request('/challenge/api/work/submit', payload)
            self.assertEqual(code, 201, body)
            return json.loads(body)['id']

        def worker(handle):
            with server.db() as c:
                uid = c.execute("INSERT INTO accounts(handle,created_at) VALUES(?,?)",
                                (handle, engine.now())).lastrowid
                self.key = accounts.new_key(c, uid)
                return uid

        def scalar(sql):
            with server.db() as c:
                return c.execute(sql, (target,)).fetchone()[0]

        with patch.dict(os.environ, LC_MODEL_ROUTING='pilot'):
            target = submit(claim('audit','gpt-6.3-astra'), 'gpt-6.3-astra', 1)
            spark = worker('sparkuser')
            ticket = claim('review', 'Muse Spark')
            self.assertEqual(ticket['task']['target_submission']['id'], target)
            opinion = submit(ticket, 'muse-spark', 2)
            self.assertEqual(scalar('SELECT status FROM work_submissions WHERE id=?'), 'unreviewed')
            self.assertEqual(scalar('SELECT COUNT(*) FROM work_reviews WHERE submission_id=?'), 0)
            self.assertEqual(scalar('SELECT COUNT(*) FROM nodes WHERE origin_submission=?'), 0)
            self.assertEqual(scalar('SELECT COUNT(*) FROM routing_attempts WHERE submission_id=?'), protocol - 1)
            self.assertEqual(scalar('SELECT submission_id FROM review_opinions WHERE target_id=?'), opinion)
            self.assertEqual(scalar('SELECT accepted FROM work_tasks WHERE target_submission=?'), 0)

            import admin_views
            with server.db() as c:
                desk = admin_views.dashboard(c, dict(scopes=None, handle='admin', csrf='test'))
                self.assertIn('Needs adjudication', desk)
                self.assertIn('/science/' + engine.wid(opinion), desk)

        with patch.dict(os.environ, LC_MODEL_ROUTING='off'):
            server.init_db()
            # Even a new grant cannot make an opinion author independent.
            def grant(uid):
                with server.db() as c:
                    c.execute("""INSERT INTO routing_grants
                        (account_id,model,target_type,granted,operator,evidence,created_at)
                        VALUES(?, 'gpt-6.3-astra','audit',1,'operator','blinded assessment',?)""",
                        (uid, engine.now()))
            grant(spark)
            claim('review', 'gpt-6.3-astra', 404)
            judge = worker('judge')
            claim('review', 'gpt-6.3-astra', 404)
            grant(judge)
            decision = submit(claim('review','gpt-6.3-astra'), 'gpt-6.3-astra', 3)
            self.assertEqual(scalar('SELECT status FROM work_submissions WHERE id=?'), 'agent_accepted')
            self.assertEqual(scalar('SELECT COUNT(*) FROM nodes WHERE origin_submission=?'), 1)
            self.assertEqual(scalar('SELECT accepted FROM work_tasks WHERE target_submission=?'), 1)
            self.assertEqual(scalar("""SELECT review_submission FROM review_opinions o JOIN work_reviews r
                ON o.resolution_id=r.id WHERE o.target_id=?"""), decision)
            self.assertEqual(claim('audit','gpt-6.3-astra')['task']['type'], 'audit')

    def test_database_context_closes_connection_after_read(self):
        c=server.db()
        with c: c.execute('SELECT 1')
        import sqlite3
        with self.assertRaises(sqlite3.ProgrammingError): c.execute('SELECT 1')

    def test_wal_read_paths_still_work_while_another_writer_holds_lock(self):
        self.request('/challenge/api/submit',self.card)
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for path in ['/challenge/api/health','/challenge/api/tasks','/challenge/api/submissions/1','/challenge/api/activity']:
                self.assertEqual(self.request(path)[0],200)
            c.rollback()

    def test_full_content_fingerprint_includes_structured_answers(self):
        self.request('/challenge/api/submit',self.card)
        with server.db() as c:
            row=dict(c.execute('SELECT * FROM submissions').fetchone())
        original=review_store.digest(row)
        data=json.loads(row['card_json']);data['fields'][0]['answer']='Changed'
        row['card_json']=json.dumps(data)
        self.assertNotEqual(original,review_store.digest(row))

if __name__=='__main__':unittest.main()
