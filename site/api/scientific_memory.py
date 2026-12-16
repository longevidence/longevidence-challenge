"""Append-only mission observations. Only an explicit structured publication crosses task boundaries."""
import json
import re


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS mission_records(
        checkpoint INTEGER PRIMARY KEY, mission INTEGER NOT NULL, revision INTEGER NOT NULL,
        task INTEGER NOT NULL, attempt INTEGER NOT NULL, digest TEXT NOT NULL, data TEXT NOT NULL,
        priority INTEGER, UNIQUE(mission,revision,task,digest))""")
    c.execute("CREATE INDEX IF NOT EXISTS records_by_mission ON mission_records(mission,checkpoint)")


def active(c, mid, rev):
    import handoffs
    return c.execute("""SELECT id,task_id FROM attempts WHERE mission_id=? AND mission_revision=?
        AND state='active' AND last_contact_at>=? ORDER BY id""", (mid, rev, handoffs.ago(minutes=6))).fetchall()


def publish(c, a, cid, files, rev):
    import handoffs
    mid = a['mission_id']
    f = next((f for f in files if f['path'] == 'MISSION.json'), None)
    if not mid or rev is None or not f or f['size'] > 8192 or rev != a['mission_revision']:
        return
    try:
        data = json.loads(handoffs._object(c, f['sha256']).read_bytes())
    except (ValueError, OSError, RecursionError):
        return
    keys = ('decision', 'evidence', 'uncertainty', 'objection', 'next_test')
    if (not isinstance(data, dict) or data.get('share') is not True or data.get('version') != 1
            or data.get('revision') != rev or data.get('attempt') != a['id']):
        return
    fields = {k: data.get(k, '') for k in keys}
    if any(not isinstance(s, str) or len(s) > 600 or any(0xd800 <= ord(ch) <= 0xdfff for ch in s) or re.search(
            r'(?i)\b(?:lc[kad]_|bbk_|ghp_|github_pat_|sk-|bearer )|/(?:Users|home)/', s)
           for s in fields.values()) or not all(fields[k].strip() for k in keys if k != 'objection'):
        return
    team = active(c, mid, rev)
    target = data.get('next_task')
    if (not team or team[0]['id'] != a['id'] or type(target) is not int or not 0 < target < 2**63 or
            not c.execute("""SELECT 1 FROM work_tasks t JOIN missions m ON m.id=t.mission_id
                WHERE t.id=? AND m.id=? AND m.revision=? AND t.status='open'""", (target, mid, rev)).fetchone()):
        target = None
    c.execute("""INSERT OR IGNORE INTO mission_records VALUES(?,?,?,?,?,?,?,?)""",
              (cid, mid, rev, a['task_id'], a['id'], f['sha256'], json.dumps(fields), target))


def brief(c, a):
    mid = a['mission_id']
    if not mid:
        return None
    mission = c.execute('SELECT revision FROM missions WHERE id=?', (mid,)).fetchone()
    if not mission:
        return None
    rev = mission[0]
    team = active(c, mid, rev)
    records = []
    for r in c.execute("""SELECT * FROM mission_records WHERE mission=? ORDER BY checkpoint DESC LIMIT 6""", (mid,)):
        records.append(dict(json.loads(r['data']), checkpoint=r['checkpoint'], task=r['task'],
                            revision=r['revision'], stale=r['revision'] != rev, sha256=r['digest']))
    objections = [dict(r) for r in c.execute("""SELECT checkpoint,revision,json_extract(data,'$.objection') AS objection
        FROM mission_records WHERE mission=? AND json_extract(data,'$.objection')!=''
        ORDER BY checkpoint DESC LIMIT 20""", (mid,))]
    return dict(revision=rev, attempt=a['id'], coordinator=bool(team and team[0]['id'] == a['id']),
                active_tasks=[r['task_id'] for r in team], provisional=records, objections=objections,
                open_tasks=[dict(r) for r in c.execute("""SELECT id,title FROM work_tasks
                    WHERE mission_id=? AND status='open' ORDER BY id LIMIT 24""", (mid,))])
