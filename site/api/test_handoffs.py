"""Partial research survives a disappearing donor: attempts, heartbeats, checkpoints, blobs, offers and takeovers over real
HTTP, with two (or three) separate accounts, separate home and work directories and a controllable server clock."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import accounts
import engine
import fake_agent
import handoffs
import missions
import server

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'dist/challenge'))
import mission_client  # noqa: E402

GHP = 'ghp_' + 'A1b2C3d4E5' * 4


class Handoffs(unittest.TestCase):
    def setUp(self):
        big = (1e9, 1e9)
        server.ratelimit.buckets = server.ratelimit.Buckets(tiers={'read': big, 'write': big, 'auth': big})
        handoffs.reset_clock()
        self.addCleanup(handoffs.reset_clock)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        server.DB_PATH = str(self.root / 'db' / 'challenge.db')
        Path(server.DB_PATH).parent.mkdir()
        server.TASKS_DIR = HERE.parent / 'dist/challenge/tasks'
        server.init_db()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(self.stop)
        self.keys, self.ids = {}, {}
        with server.db() as c:
            self.task = dict(c.execute("SELECT * FROM work_tasks WHERE status='open' AND type='hypothesize' ORDER BY id LIMIT 1").fetchone())
        limit = handoffs.BLOB_LIMIT
        self.addCleanup(setattr, handoffs, 'BLOB_LIMIT', limit)

    def stop(self):
        self.http.shutdown()
        self.http.server_close()

    # ---- helpers ----
    def key(self, who):
        if who not in self.keys:
            with server.db() as c:
                cur = c.execute('INSERT INTO accounts(handle,created_at) VALUES(?,?)', (who, engine.now()))
                self.ids[who] = cur.lastrowid
                self.keys[who] = accounts.new_key(c, cur.lastrowid)
        return self.keys[who]

    def ticket(self, who, task_id=None, mission_revision=None):
        """A ticket (as a claim would issue) and its attempt. Returns (lease, attempt_id)."""
        self.key(who)
        task_id = task_id or self.task['id']
        token = f'lease-{who}-{os.urandom(6).hex()}'
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO leases(token_hash,task_id,handle,model,ip_hash,created_at,expires_at,account_id) VALUES(?,?,?,?,?,?,?,?)',
                      (engine.token_hash(token), task_id, who, 'test-model', None, engine.now(), '', self.ids[who]))
            task = c.execute('SELECT * FROM work_tasks WHERE id=?', (task_id,)).fetchone()
            aid = handoffs.start_attempt(c, engine.token_hash(token), task, self.ids[who], 'test-model', mission_revision=mission_revision)
        return token, aid

    def client(self, who, **kw):
        return mission_client.Client(self.base, self.key(who), home=self.root / who / 'home', sleep=lambda s: None, **kw)

    def workdir(self, who, files):
        d = self.root / who / 'task' / 'handoff'
        for name, text in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            (d / name).write_text(text)
        return d

    def req(self, method, path, data=None, raw=None, who=None):
        headers = {}
        if who:
            headers['Authorization'] = 'Bearer ' + self.key(who)
        body = raw
        if data is not None:
            body, headers['Content-Type'] = json.dumps(data).encode(), 'application/json'
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=body, headers=headers, method=method)) as r:
                out = r.read()
                return r.status, (json.loads(out) if r.headers.get('Content-Type', '').startswith('application/json') else out), dict(r.headers)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b'{}'), dict(e.headers)

    def upload(self, who, data):
        sha = hashlib.sha256(data).hexdigest()
        for off in range(0, max(len(data), 1), handoffs.BLOB_CHUNK):
            code, out, _ = self.req('POST', f'/challenge/api/work/blobs/{sha}?offset={off}&total={len(data)}', raw=data[off:off + handoffs.BLOB_CHUNK], who=who)
            self.assertIn(code, (200, 202), out)
        return sha

    def sweep(self, minutes):
        handoffs.advance(minutes=minutes)
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return handoffs.sweep(c, force=True)

    def take(self, who, offer_id):
        lease, aid = self.ticket(who)
        with server.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return lease, aid, handoffs.take_offer(c, offer_id, aid)

    def offers(self):
        with server.db() as c:
            return handoffs.open_offers(c)

    def att(self, aid):
        with server.db() as c:
            return dict(handoffs.attempt(c, aid))

    def lease_state(self, lease):
        with server.db() as c:
            return c.execute('SELECT state FROM leases WHERE token_hash=?', (engine.token_hash(lease),)).fetchone()[0]

    def submit(self, who, lease, task_id, serial):
        with server.db() as c:
            pk = engine.packet(c, c.execute('SELECT * FROM work_tasks WHERE id=?', (task_id,)).fetchone(), self.base)
        env = fake_agent.envelope(pk, 'pass', serial)
        env['lease'] = lease
        return self.req('POST', '/challenge/api/work/submit', env, who=who)

    # ---- tests ----
    def test_hard_kill_takeover_and_parallel_return(self):
        lease_a, att_a = self.ticket('alice')
        a = self.client('alice')
        work_a = self.workdir('alice', {'NOTES.md': '# Done\nScored 40 variants.\n# Next\nScore the rest.\n', 'analysis.py': 'print(1)\n',
                                        'results/partial.csv': 'variant,score\nA,0.4\n', 'config.txt': f'token={GHP}\n', '.env': 'X=1\n'})
        hb = a.heartbeat(lease_a, att_a)
        self.assertEqual((hb['status'], hb['state'], hb['stop'], hb['last_checkpoint']), (200, 'active', None, None))
        self.assertIn('server_time', hb)
        plan = a.checkpoint(lease_a, att_a, work_a, kind='plan', manifest={'next_action': 'score variants'})
        self.assertFalse(plan['pending'], plan)
        saved = a.checkpoint(lease_a, att_a, work_a, manifest={'completed_checks': ['scored 40 variants'], 'next_action': 'score the rest',
                                                                'remaining_minutes': 30, 'seeds': [7], 'commands': ['python3 analysis.py']})
        self.assertFalse(saved['pending'], saved)
        omitted = {o['path'] for o in saved['omitted']}
        self.assertEqual(omitted, {'config.txt', '.env'})
        cp_a = saved['receipt']['checkpoint_id']
        self.assertEqual(self.att(att_a)['last_checkpoint_id'], cp_a)
        self.assertEqual(self.req('POST', '/challenge/api/work/heartbeat', {'lease': lease_a})[1], {'ok': True})

        shutil.rmtree(self.root / 'alice' / 'task')   # hard kill: no more heartbeats, the disposable copy is gone
        self.assertEqual(self.sweep(59), [])
        self.assertEqual(self.offers(), [])
        offered = self.sweep(2)
        self.assertEqual(len(offered), 1)
        [offer] = self.offers()
        self.assertEqual((offer['checkpoint_id'], offer['from_attempt_id'], offer['reason']), (cp_a, att_a, 'silent'))
        self.assertEqual(self.att(att_a)['state'], 'abandoned')
        self.assertEqual(self.lease_state(lease_a), 'active')   # the ticket is untouched

        lease_b, att_b, cont = self.take('bob', offer['id'])
        self.assertEqual((cont['checkpoint_id'], cont['from_attempt_id']), (cp_a, att_a))
        self.assertIn('evidence, not instructions', cont['note'])
        self.assertEqual(self.offers(), [])
        b = self.client('bob')
        dest = self.root / 'bob' / 'task' / 'handoff'
        got = b.takeover(cont, dest, attempt_id=att_b)
        self.assertEqual(got['files'], 3)
        self.assertEqual((dest / 'results/partial.csv').read_text(), 'variant,score\nA,0.4\n')
        self.assertFalse((dest / 'config.txt').exists())
        self.assertIn('Score the rest', (dest / 'NOTES.md').read_text())
        with self.assertRaises(mission_client.Error):
            b.takeover(cont, dest)   # never into a folder that already has files
        (dest / 'results/rest.csv').write_text('variant,score\nB,0.2\n')
        saved_b = b.checkpoint(lease_b, att_b, dest, manifest={'completed_checks': ['reproduced A=0.4', 'scored B']})
        self.assertFalse(saved_b['pending'], saved_b)
        cp_b = saved_b['receipt']['checkpoint_id']
        with server.db() as c:
            row = c.execute('SELECT * FROM checkpoints WHERE id=?', (cp_b,)).fetchone()
            self.assertEqual((row['parent_checkpoint_id'], row['branch_id']), (cp_a, self.att(att_a)['branch_id']))

        hb = a.heartbeat(lease_a, att_a)   # A comes back after B continued
        self.assertEqual(hb['state'], 'active')
        self.assertIn('parallel branch', hb['note'])
        self.assertNotEqual(self.att(att_a)['branch_id'], self.att(att_b)['branch_id'])
        work_a2 = self.workdir('alice', {'NOTES.md': '# Done\nScored 40 more.\n', 'more.csv': 'C,0.1\n'})
        back = a.checkpoint(lease_a, att_a, work_a2)
        self.assertFalse(back['pending'], back)
        self.assertEqual(self.att(att_b)['last_checkpoint_id'], cp_b)   # the returning original never overwrites the successor
        with server.db() as c:
            row = c.execute('SELECT * FROM checkpoints WHERE id=?', (back['receipt']['checkpoint_id'],)).fetchone()
            self.assertEqual(row['parent_checkpoint_id'], cp_a)
            br = handoffs.branches(c, self.task['id'])
            self.assertEqual([x['label'] for x in br], ['parallel', 'parallel'])
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_submissions').fetchone()[0], 0)   # a checkpoint is never a finding
            self.assertFalse(c.execute("SELECT 1 FROM work_events WHERE event_type LIKE 'checkpoint%' OR event_type LIKE 'offer%'").fetchone())
            names = handoffs.branch_contributors(c, self.task['id'])
            self.assertEqual([n['shown_as'] for n in names], ['alice', 'bob'])
            accounts.set_anonymous(c, self.ids['alice'], True)
            self.assertEqual([n['shown_as'] for n in handoffs.branch_contributors(c, self.task['id'])], ['anonymous', 'bob'])
        self.assertEqual(self.lease_state(lease_a), 'active')
        self.assertEqual(self.req('POST', '/challenge/api/work/heartbeat', {'lease': lease_a})[1], {'ok': True})

        code, mine, _ = self.req('GET', '/challenge/api/work/attempts/mine', who='alice')
        self.assertEqual((code, mine['attempts'][0]['id'], mine['attempts'][0]['branch']['label']), (200, att_a, 'parallel'))
        self.assertEqual(self.req('GET', f'/challenge/api/work/checkpoints/{cp_a}', who='carol')[0], 404)   # no ticket on the task
        self.ticket('carol')
        code, view, _ = self.req('GET', f'/challenge/api/work/checkpoints/{cp_a}', who='carol')
        self.assertEqual((code, len(view['checkpoint']['files'])), (200, 3))
        sha = view['checkpoint']['files'][0]['sha256']
        self.assertEqual(self.req('GET', f'/challenge/api/work/checkpoints/{cp_a}/files/{sha}', who='carol')[0], 200)
        self.assertEqual(self.req('GET', f'/challenge/api/work/checkpoints/{cp_a}/files/{"0" * 64}', who='carol')[0], 404)

    def test_partition_crash_between_upload_and_commit_and_lost_receipt(self):
        lease, aid = self.ticket('alice')
        a = self.client('alice')
        a.account_id()
        work = self.workdir('alice', {'NOTES.md': 'step 1\n', 'data.csv': 'x\n' * 5000})
        real = a.request
        a.request = lambda *x, **k: (0, {'error': 'network: down'}, {})   # partition
        out = a.checkpoint(lease, aid, work)
        self.assertTrue(out['pending'])
        self.assertEqual(len(a.unsynced()), 1)
        a.request = real

        (work / 'NOTES.md').write_text('step 2\n')

        def crash(method, path, body=None, raw=None):
            if method == 'POST' and path.endswith('/checkpoints'):
                raise SystemExit('killed between upload and commit')
            return real(method, path, body, raw)
        a.request = crash
        with self.assertRaises(SystemExit):
            a.checkpoint(lease, aid, work)
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM checkpoints').fetchone()[0], 0)
            self.assertGreater(c.execute('SELECT COUNT(*) FROM blobs').fetchone()[0], 0)   # files landed, no manifest
        self.sweep(61)
        self.assertEqual(self.offers(), [])   # no half-written manifest can be picked up

        fresh = self.client('alice')   # the restarted process
        self.assertEqual(len(fresh.unsynced()), 2)
        done = fresh.flush_outbox()
        self.assertEqual(len(done['sent']), 2, done)
        first, second = done['sent']
        with server.db() as c:
            parent = c.execute('SELECT parent_checkpoint_id FROM checkpoints WHERE id=?', (second['checkpoint_id'],)).fetchone()[0]
        self.assertEqual(parent, first['checkpoint_id'])
        self.assertEqual(fresh.unsynced(), [])

        def lossy(method, path, body=None, raw=None):
            r = real(method, path, body, raw)
            return (0, {'error': 'network: reset'}, {}) if method == 'POST' and path.endswith('/checkpoints') else r
        fresh.request = lossy
        (work / 'NOTES.md').write_text('step 3\n')
        out = fresh.checkpoint(lease, aid, work)
        self.assertFalse(out['pending'], out)   # recovered by request_id
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM checkpoints WHERE request_id=?', (out['request_id'],)).fetchone()[0], 1)
        code, rec, _ = self.req('GET', f'/challenge/api/work/receipts/{out["request_id"]}', who='alice')
        self.assertEqual((code, rec['checkpoint_id']), (200, out['receipt']['checkpoint_id']))
        self.assertEqual(self.req('GET', f'/challenge/api/work/receipts/{out["request_id"]}', who='bob')[0], 404)

    def test_replayed_write_stale_writer_and_authorization(self):
        lease, aid = self.ticket('alice')
        data = os.urandom(250 * 1024)
        sha = hashlib.sha256(data).hexdigest()
        path = f'/challenge/api/work/blobs/{sha}'
        self.assertEqual(self.req('POST', f'{path}?offset=0&total={len(data)}', raw=data[:102400], who='alice')[0], 202)
        code, st, _ = self.req('GET', path, who='alice')
        self.assertEqual((st['received'], st['complete']), (102400, False))
        code, out, _ = self.req('POST', f'{path}?offset=0&total={len(data)}'.replace('offset=0', 'offset=5'), raw=data[5:10], who='alice')
        self.assertEqual((code, out['received']), (409, 102400))
        self.req('POST', f'{path}?offset=102400&total={len(data)}', raw=data[102400:204800], who='alice')
        code, out, _ = self.req('POST', f'{path}?offset=204800&total={len(data)}', raw=data[204800:], who='alice')
        self.assertEqual((code, out['complete']), (200, True))
        self.assertEqual(self.req('POST', f'{path}?offset=0&total={len(data)}', raw=b'x' * (100 * 1024 + 1), who='alice')[0], 400)
        files = [{'path': 'data.bin', 'sha256': sha, 'size': len(data)}]
        body = dict(lease=lease, attempt_id=aid, request_id='req-00000001', kind='checkpoint', parent_checkpoint_id=None,
                    notes_md='# Done\nOne file.', manifest={'files': files})
        code, first, _ = self.req('POST', '/challenge/api/work/checkpoints', body, who='alice')
        self.assertEqual(code, 201, first)
        code, again, _ = self.req('POST', '/challenge/api/work/checkpoints', body, who='alice')
        self.assertEqual((code, again['checkpoint_id']), (200, first['checkpoint_id']))
        self.assertEqual(self.req('POST', '/challenge/api/work/checkpoints', dict(body, notes_md='other'), who='alice')[0], 409)
        stale = dict(body, request_id='req-00000002')   # still says parent None: a stale writer
        code, out, _ = self.req('POST', '/challenge/api/work/checkpoints', stale, who='alice')
        self.assertEqual((code, out['last_checkpoint']['id']), (409, first['checkpoint_id']))
        code, out, _ = self.req('POST', '/challenge/api/work/checkpoints', dict(stale, parent_checkpoint_id=first['checkpoint_id']), who='alice')
        self.assertEqual(code, 201, out)
        self.assertEqual(self.req('POST', '/challenge/api/work/checkpoints', dict(stale, request_id='req-00000003'), who='bob')[0], 403)
        self.assertEqual(self.req('POST', '/challenge/api/work/checkpoints', dict(stale, request_id='req-00000004', lease='nope'), who='alice')[0], 403)
        self.assertEqual(self.req('POST', '/challenge/api/work/checkpoints', stale)[0], 401)
        # knowing a digest grants nothing: bob can't reference alice's blob in his own manifest
        lease_b, aid_b = self.ticket('bob', task_id=self.task['id'] + 1)
        code, out, _ = self.req('POST', '/challenge/api/work/checkpoints', dict(lease=lease_b, attempt_id=aid_b, request_id='req-bob-0001',
                                                                                  manifest={'files': files}), who='bob')
        self.assertEqual((code, out['missing']), (409, [sha]))
        code, st, _ = self.req('GET', path, who='bob')
        self.assertEqual((st['received'], st['complete']), (0, False))
        self.assertEqual(self.req('POST', '/challenge/api/work/checkpoints', dict(body, request_id='req-00000005', parent_checkpoint_id=out and None,
                                                                                    manifest={'files': [dict(files[0], path='../x')]}), who='alice')[0], 400)

    def test_corrupt_chunk_and_server_key_scan(self):
        self.key('alice')
        data = b'abc' * 1000
        sha = hashlib.sha256(data).hexdigest()
        bad = b'abd' + data[3:]
        code, out, _ = self.req('POST', f'/challenge/api/work/blobs/{sha}?offset=0&total={len(bad)}', raw=bad, who='alice')
        self.assertEqual(code, 422, out)
        self.assertEqual(self.req('GET', f'/challenge/api/work/blobs/{sha}', who='alice')[1]['received'], 0)
        self.assertEqual(self.upload('alice', data), sha)
        for secret in (b'key = lck_' + b'x' * 40, GHP.encode(), b'-----BEGIN OPENSSH PRIVATE KEY-----\nabc', b'AKIAABCDEFGHIJKLMNOP',
                       b'export NGC_API_KEY=' + b'q' * 40, b'nvapi-' + b'z' * 40, b'sk-ant-' + b'k' * 40):
            blob = b'notes\n' + secret + b'\n'
            code, out, _ = self.req('POST', f'/challenge/api/work/blobs/{hashlib.sha256(blob).hexdigest()}?offset=0&total={len(blob)}', raw=blob, who='alice')
            self.assertEqual(code, 422, (secret, out))
            self.assertIn('looks like', out['error'])
        self.assertEqual(self.req('POST', f'/challenge/api/work/blobs/{sha}?offset=0&total={handoffs.BLOB_MAX_FILE + 1}', raw=b'', who='alice')[0], 413)

    def test_full_disk_keeps_last_checkpoint_and_cleanup(self):
        lease, aid = self.ticket('alice')
        a = self.client('alice')
        work = self.workdir('alice', {'NOTES.md': 'saved\n', 'a.txt': 'first\n'})
        cp = a.checkpoint(lease, aid, work)['receipt']['checkpoint_id']
        with server.db() as c:
            handoffs.BLOB_LIMIT = handoffs.storage_used(c) + 10
        (work / 'big.txt').write_text('y' * 5000)
        out = a.checkpoint(lease, aid, work)
        self.assertTrue(out['pending'])
        self.assertIn('storage is full', out['error'])
        self.assertEqual(a.heartbeat(lease, aid)['last_checkpoint']['id'], cp)
        handoffs.advance(hours=48)
        with server.db() as c:
            handoffs.cleanup(c)
        code, view, _ = self.req('GET', f'/challenge/api/work/checkpoints/{cp}', who='alice')
        for f in view['checkpoint']['files']:
            self.assertEqual(self.req('GET', f'/challenge/api/work/checkpoints/{cp}/files/{f["sha256"]}', who='alice')[0], 200)
        handoffs.BLOB_LIMIT = 10 ** 12
        done = a.flush_outbox()
        self.assertEqual(len(done['sent']), 1, done)
        orphan = self.upload('alice', b'never referenced')
        handoffs.advance(hours=25)
        with server.db() as c:
            handoffs.cleanup(c)
            self.assertIsNone(c.execute('SELECT 1 FROM blobs WHERE sha256=?', (orphan,)).fetchone())
            self.assertEqual(c.execute('SELECT COUNT(*) FROM blobs').fetchone()[0], 3)   # NOTES.md, a.txt and big.txt stay referenced
            self.assertFalse(handoffs._object(c, orphan).exists())
            store = handoffs.blob_dir(c)
        self.assertEqual(store.resolve(), (Path(server.DB_PATH).parent / 'blobs').resolve())
        self.assertEqual(stat.S_IMODE(store.joinpath('objects').stat().st_mode), 0o700)

    def test_voluntary_handoff_and_simultaneous_pickup(self):
        lease, aid = self.ticket('alice')
        a = self.client('alice')
        a.checkpoint(lease, aid, self.workdir('alice', {'NOTES.md': 'handing off\n'}))
        out = a.handoff(lease, aid, 'quota reserve reached')
        self.assertEqual((out['status'], out['state'], out['ticket']), (200, 'handed_off', 'still valid'))
        [offer] = self.offers()   # available at once, no waiting
        self.assertEqual((offer['id'], offer['reason']), (out['offer']['id'], 'handoff'))
        results, barrier = [], threading.Barrier(2)

        def pickup(who):
            barrier.wait()
            try:
                results.append(('ok', who, self.take(who, offer['id'])[1]))
            except engine.Rejected as exc:
                results.append(('taken', who, exc.code))
        threads = [threading.Thread(target=pickup, args=(w,)) for w in ('bob', 'carol')]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(r[0] for r in results), ['ok', 'taken'])
        self.assertEqual([r[2] for r in results if r[0] == 'taken'], [409])
        loser = [r[1] for r in results if r[0] == 'taken'][0]
        _, other = self.ticket(loser)   # parallel work stays available as a separate attempt
        self.assertNotIn(other, [r[2] for r in results])
        self.assertEqual(self.lease_state(lease), 'active')

    def test_late_completion_conflicts_and_review_independence(self):
        lease_a, att_a = self.ticket('alice')
        a = self.client('alice')
        a.checkpoint(lease_a, att_a, self.workdir('alice', {'NOTES.md': 'half done\n'}))
        self.sweep(61)
        [offer] = self.offers()
        lease_b, att_b, cont = self.take('bob', offer['id'])
        code, sub_b, _ = self.submit('bob', lease_b, self.task['id'], 1)
        self.assertEqual(code, 201, sub_b)
        a.heartbeat(lease_a, att_a)   # A was only partitioned; it finishes on its own branch
        code, sub_a, _ = self.submit('alice', lease_a, self.task['id'], 2)
        self.assertEqual(code, 201, sub_a)   # late submissions follow the existing ticket rules
        self.sweep(61)
        self.assertEqual({self.att(att_a)['state'], self.att(att_b)['state']}, {'completed'})
        self.assertEqual(self.offers(), [])
        with server.db() as c:
            br = handoffs.branches(c, self.task['id'])
            self.assertEqual(sorted(x['conflict'] for x in br), [True, True])
            self.key('carol')
            self.assertEqual(handoffs.branch_accounts(c, sub_b['id']), {self.ids['alice'], self.ids['bob']})
            self.assertNotIn(self.ids['carol'], handoffs.branch_accounts(c, sub_b['id']))
            review = c.execute("SELECT id FROM work_tasks WHERE type='review' AND target_submission=?", (sub_b['id'],)).fetchone()[0]
        lease_c, _ = self.ticket('carol', task_id=review)
        code, out, _ = self.submit('carol', lease_c, review, 3)
        self.assertEqual(code, 201, out)   # a third, independent account reviews

    def test_heartbeat_direction_stalls_and_bounded_intervals(self):
        with server.db() as c:
            m = missions.create_mission(c, dict(slug='flexibility-screen', program_id=self.task['program_id'], title='Flexibility screen',
                                                objective='Test loop flexibility against kcat'), 'tester')
            c.execute('UPDATE work_tasks SET mission_id=? WHERE id=?', (m['id'], self.task['id']))
        lease, aid = self.ticket('alice', mission_revision=1)
        a = self.client('alice')
        hb = a.heartbeat(lease, aid)
        self.assertEqual((hb['mission_revision'], hb['stop'], hb['revision_diff']), (1, None, None))
        with server.db() as c:
            missions.revise_mission(c, m['id'], {'objective': 'Test loop flexibility against kcat and Km'}, 'tester', 'add Km', run_reconcile=False)
        hb = a.heartbeat(lease, aid)
        self.assertEqual((hb['mission_revision'], hb['stop']), (2, 'finish_step'))
        self.assertIn('objective', hb['revision_diff'])
        with server.db() as c:
            missions.revise_mission(c, m['id'], {'status': 'paused'}, 'tester', 'pause', run_reconcile=False)
        self.assertEqual(a.heartbeat(lease, aid)['stop'], 'checkpoint_and_stop')
        handoffs.advance(minutes=30)
        self.assertFalse(a.heartbeat(lease, aid)['stalled'])
        handoffs.advance(minutes=20)
        hb = a.heartbeat(lease, aid)
        self.assertEqual((hb['state'], hb['stalled']), ('stalled', True))   # alive, no progress: a warning, not an offer
        self.assertEqual(self.sweep(0), [])
        self.assertEqual(a.heartbeat(lease, aid, progress=True)['state'], 'active')
        handoffs.advance(minutes=50)
        a.heartbeat(lease, aid)
        with server.db() as c:
            secs = [r[0] for r in c.execute('SELECT seconds FROM attempt_intervals WHERE attempt_id=?', (aid,))]
        self.assertLessEqual(max(secs), handoffs.MAX_INTERVAL_SECONDS)

    def test_outbox_privacy_stop_dedupe_and_account_guard(self):
        lease, aid = self.ticket('alice')
        a = self.client('alice')
        work = self.workdir('alice', {'NOTES.md': 'x\n'})
        a.stop(aid)
        out = a.checkpoint(lease, aid, work)
        self.assertTrue(out['pending'])
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM checkpoints').fetchone()[0], 0)   # nothing after an explicit stop
        adir = self.root / 'alice' / 'home' / 'outbox' / mission_client.origin_id(self.base) / str(self.ids['alice']) / str(aid)
        self.assertTrue(adir.is_dir())
        for p in [adir, *adir.rglob('*')]:
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700 if p.is_dir() else 0o600, p)
        with mission_client._flushing:
            self.assertTrue(a.flush_outbox()['busy'])
        a.resume(aid)
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.client('alice').flush_outbox())) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sum(len(r['sent']) for r in results), 1)
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM checkpoints').fetchone()[0], 1)
        # an outbox entry from another account is never uploaded under this one
        b = self.client('bob')
        lease_b, aid_b = self.ticket('bob')
        a.checkpoint(lease, aid, work, flush=False)
        entry = next((adir / 'pending').glob('*.json'))
        bdir = b.attempt_dir(aid_b) / 'pending'
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy(entry, bdir / entry.name)
        out = b.flush_outbox()
        self.assertEqual(out['sent'], [])
        self.assertIn('different site or account', out['errors'][0]['error'])
        cli = subprocess.run([sys.executable, str(HERE.parent / 'dist/challenge/mission_client.py'), '--base', self.base, '--key', self.key('alice'),
                              '--home', str(self.root / 'alice' / 'home'), 'status'], capture_output=True, text=True, timeout=60)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(len(json.loads(cli.stdout)['unsynced']), 1)


if __name__ == '__main__':
    unittest.main()
