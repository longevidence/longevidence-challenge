"""Additive schema shared by routing, review and offline calibration."""
def migrate(c):
    columns = {r[1] for r in c.execute('PRAGMA table_info(leases)')}
    if 'routing_caps_json' not in columns:
        c.execute('ALTER TABLE leases ADD COLUMN routing_caps_json TEXT')
    if 'routing_pilot' not in columns:
        c.execute('ALTER TABLE leases ADD COLUMN routing_pilot INTEGER NOT NULL DEFAULT 0')
    for sql in (
        '''CREATE TABLE IF NOT EXISTS routing_attempts(
            submission_id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS review_opinions(
            submission_id INTEGER PRIMARY KEY, target_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
            account_id INTEGER, model TEXT, reason TEXT NOT NULL, created_at TEXT NOT NULL,
            resolution_id INTEGER REFERENCES work_reviews(id))''',
        'CREATE INDEX IF NOT EXISTS pending_opinions ON review_opinions(target_id, resolution_id)',
        '''CREATE TABLE IF NOT EXISTS routing_grants(
            id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, model TEXT NOT NULL,
            target_type TEXT NOT NULL, granted INTEGER NOT NULL, operator TEXT NOT NULL,
            evidence TEXT NOT NULL, created_at TEXT NOT NULL)''',
        '''CREATE INDEX IF NOT EXISTS routing_scope ON routing_grants(
            account_id, model, target_type, created_at DESC, id DESC)''',
        '''CREATE TABLE IF NOT EXISTS routing_assessments(
            submission_id INTEGER NOT NULL, assessor TEXT NOT NULL, verdict TEXT NOT NULL,
            useful INTEGER, locator TEXT NOT NULL, error_category TEXT NOT NULL, created_at TEXT NOT NULL,
            sample_kind TEXT NOT NULL DEFAULT 'historical', blinded INTEGER NOT NULL DEFAULT 1,
            independent INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(submission_id, assessor))''',
    ):
        c.execute(sql)
