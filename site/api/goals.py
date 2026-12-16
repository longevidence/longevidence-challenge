"""Research goals: named lenses over the map (Measure aging, Find causes, ...). Areas and programs stay the spine.

A goal is a row in `goals`; `goal_links` attach it to an area, program, mission or question. A question's goals are its
own links, else its parent question's, else those of a mission working on it, its program, or the nearest area that
contains the program. Goals can be added, renamed, reordered or relinked as data; nothing here names a goal.
"""
import json
from pathlib import Path

import engine

TARGETS = ('area', 'program', 'mission', 'question')
IMPORT = Path(__file__).with_name('roadmap_import.json')


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS goals(id TEXT PRIMARY KEY, title TEXT NOT NULL, aim TEXT NOT NULL DEFAULT '',
                 why TEXT NOT NULL DEFAULT '', decision TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 0,
                 example_node INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS goal_links(goal_id TEXT NOT NULL REFERENCES goals(id), target_type TEXT NOT NULL,
                 target_id TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(goal_id, target_type, target_id))''')
    c.execute('CREATE INDEX IF NOT EXISTS goal_target ON goal_links(target_type, target_id)')


def import_once(c, path=IMPORT):
    """Load the first goals, their links and the question notes (result, next step, reading) from the old roadmap.
    Runs once per database; afterwards the tables and node records are the only copy."""
    if (not path.exists() or not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'").fetchone()
            or c.execute("SELECT 1 FROM meta WHERE k='roadmap_import'").fetchone()):
        return False
    data = json.loads(path.read_text())
    now = engine.now()
    for g in data['goals']:
        c.execute('INSERT OR IGNORE INTO goals(id,title,aim,why,decision,position,example_node,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                  (g['id'], g['title'], g['aim'], g['why'], g['decision'], g['position'], g.get('example_node'), now, now))
    for l in data['links']:
        c.execute('INSERT OR IGNORE INTO goal_links VALUES(?,?,?,?)', (l['goal'], l['target_type'], l['target_id'], now))
    linked = {int(l['target_id']) for l in data['links'] if l['target_type'] == 'question'}
    programs = {l['target_id'] for l in data['links'] if l['target_type'] == 'program'}
    for r in c.execute("SELECT id, program_id, body_json FROM nodes WHERE kind='question'").fetchall():
        body = json.loads(r['body_json'] or '{}')
        goal = data['layer_goals'].get(body.get('layer'))
        if goal and r['id'] not in linked and r['program_id'] not in programs:
            c.execute('INSERT OR IGNORE INTO goal_links VALUES(?,?,?,?)', (goal, 'question', str(r['id']), now))
        notes = data['nodes'].get(str(r['id']))
        if notes and any(k not in body for k in notes):
            body.update({k: v for k, v in notes.items() if k not in body})
            c.execute('UPDATE nodes SET body_json=? WHERE id=?', (json.dumps(body, ensure_ascii=False), r['id']))
    c.execute("INSERT OR REPLACE INTO meta VALUES('roadmap_import', ?)", (now,))
    return True


def goals(c):
    return [dict(r) for r in c.execute('SELECT id, title, aim, why, decision, position, example_node FROM goals ORDER BY position, title')]


def resolve(c, ref):
    """A goal by id or title (any case). Returns its id or None."""
    r = c.execute('SELECT id FROM goals WHERE id=? OR lower(title)=lower(?)', (str(ref or '').strip(),) * 2).fetchone()
    return r['id'] if r else None


def linked(c, target_type, target_id):
    """Goal ids linked directly to one area, program, mission (by slug) or question, in display order."""
    return [r['goal_id'] for r in c.execute('''SELECT l.goal_id FROM goal_links l JOIN goals g ON g.id=l.goal_id
                                               WHERE l.target_type=? AND l.target_id=? ORDER BY g.position, g.title''',
                                            (target_type, str(target_id)))]


def set_links(c, target_type, target_id, goal_ids):
    """Make goal_ids the target's direct goals. Returns (before, after)."""
    if target_type not in TARGETS:
        raise ValueError(f'target_type must be one of {", ".join(TARGETS)}')
    before = linked(c, target_type, target_id)
    c.execute('DELETE FROM goal_links WHERE target_type=? AND target_id=?', (target_type, str(target_id)))
    now = engine.now()
    for g in dict.fromkeys(goal_ids):
        c.execute('INSERT OR IGNORE INTO goal_links VALUES(?,?,?,?)', (g, target_type, str(target_id), now))
    return before, linked(c, target_type, target_id)


def question_goals(c):
    """{question node id: [goal ids]} by the precedence in the module docstring."""
    order = {g['id']: i for i, g in enumerate(goals(c))}
    direct = {}
    for l in c.execute('SELECT goal_id, target_type, target_id FROM goal_links'):
        if l['goal_id'] in order:
            direct.setdefault((l['target_type'], l['target_id']), []).append(l['goal_id'])
    for v in direct.values():
        v.sort(key=order.get)
    areas = {r['id']: r['parent_id'] for r in c.execute('SELECT id, parent_id FROM areas')}
    problem = {r['id']: r['problem_id'] for r in c.execute('SELECT id, problem_id FROM programs')}
    holders = {}
    for l in c.execute("SELECT area_id, target_type, target_id FROM area_links WHERE target_type IN ('program','problem') ORDER BY created_at"):
        holders.setdefault((l['target_type'], l['target_id']), []).append(l['area_id'])

    def area(a, seen=()):
        if not a or a in seen:
            return []
        return direct.get(('area', a)) or area(areas.get(a), seen + (a,))

    def program(p):
        if direct.get(('program', p)):
            return direct[('program', p)]
        for a in holders.get(('program', p), []) + holders.get(('problem', problem.get(p)), []):
            if area(a):
                return area(a)
        return []
    missions = {}
    for r in c.execute("""SELECT l.target_id, m.slug FROM mission_links l JOIN missions m ON m.id=l.mission_id
                          WHERE l.target_type IN ('question','node')"""):
        if direct.get(('mission', r['slug'])):
            missions.setdefault(r['target_id'], direct[('mission', r['slug'])])
    rows = {r['id']: r for r in c.execute("SELECT id, program_id, question_id FROM nodes WHERE kind='question'")}
    out = {}

    def question(i, seen=()):
        if i in out:
            return out[i]
        r = rows.get(i)
        if not r or i in seen:
            return []
        found = (direct.get(('question', str(i))) or (question(r['question_id'], seen + (i,)) if r['question_id'] in rows else [])
                 or missions.get(str(i)) or program(r['program_id']))
        out[i] = found
        return found
    for i in rows:
        question(i)
    return out
