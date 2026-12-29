"""Review advice and explicit, independent adjudication authority.

Engine owns transactions and scientific effects. This module only records authority
and resolution state; rolling routing back never abandons pending cases.
"""

INSTRUCTIONS = (' Evidence that is unavailable is not contradictory evidence. Record a scoped note and locator, '
                'set evidence_status="unavailable", verdict="changes_requested" and source_supported=false, '
                'and escalate for independent adjudication. Advisory reviews record an opinion without changing '
                'the target or completing this task. Pending opinions require a qualified independent adjudicator.')


def outstanding(c, target_id):
    return c.execute('SELECT * FROM review_opinions WHERE target_id=? AND resolution_id IS NULL ORDER BY submission_id', (target_id,)).fetchall()


def eligible(c, task, account_id, model, handle=None):
    import engine
    import model_policy as mp
    if not account_id:
        return False
    target = engine.submission(c, task['target_submission'])
    if not target or not mp.qualified(c, account_id, model, target['type']):
        return False
    if engine.same_person(handle, account_id, target['handle'], target['account_id']):
        return False
    import handoffs
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='attempts'").fetchone() and account_id in handoffs.branch_accounts(c, target['id']):
        return False
    for opinion in outstanding(c, target['id']):
        author = engine.submission(c, opinion['submission_id'])
        if engine.same_person(handle, account_id, author['handle'], opinion['account_id']):
            return False
    return True


def classify(c, task, lease, account_id, model, result):
    import model_policy as mp
    pending = outstanding(c, task['target_submission'])
    pilot = bool(lease['routing_pilot']) or mp.routing_mode() == 'pilot'
    unavailable = result.get('evidence_status') == 'unavailable'
    if (pilot or unavailable) and (task['status'] != 'open' or task['accepted']):
        return 'already-settled', 'A decision has already settled this case.'
    history = c.execute('SELECT 1 FROM review_opinions WHERE task_id=? LIMIT 1', (task['id'],)).fetchone()
    settled_here = c.execute('SELECT 1 FROM review_opinions WHERE task_id=? AND resolution_id IS NOT NULL LIMIT 1', (task['id'],)).fetchone()
    if history and (not pending or (settled_here and task['status'] != 'open')):
        return 'already-settled', 'An independent or human decision has already settled this case.'
    identity_matches = (account_id is not None and account_id == lease['account_id']
                        and mp.canonical_model(model) == mp.canonical_model(lease['model']))
    target_type = mp.review_target_type(c, dict(task))
    authority = identity_matches and eligible(c, task, account_id, model, lease['handle'])
    if unavailable:
        return 'advisory', 'Evidence unavailable; scoped advice awaits independent adjudication.'
    if pending:
        if authority:
            return 'decisive', 'Qualified independent adjudication.'
        return 'advisory', 'Pending opinions require an independent grant and matching authenticated claim identity.'
    if pilot and (mp.is_spark(model) or mp.is_spark(lease['model'])):
        if not authority:
            return 'advisory', 'Pilot Spark opinion requires a qualified independent adjudicator.'
    # A grant never upgrades a mismatched identity in the pilot.
    if pilot and mp.qualified(c, lease['account_id'], lease['model'], target_type) and not identity_matches:
        return 'advisory', 'Claim and authenticated submission identity do not match.'
    return 'decisive', 'Ordinary independent review.'


def record(c, submission_id, target_id, task_id, account_id, model, reason):
    import engine
    c.execute('INSERT INTO review_opinions(submission_id,target_id,task_id,account_id,model,reason,created_at) VALUES(?,?,?,?,?,?,?)',
              (submission_id, target_id, task_id, account_id, model, reason, engine.now()))


def resolve(c, target_id, review_id):
    if outstanding(c, target_id):
        import engine
        decision_task = c.execute('SELECT s.task_id FROM work_reviews r JOIN work_submissions s ON s.id=r.review_submission WHERE r.id=?', (review_id,)).fetchone()
        c.execute("UPDATE work_tasks SET status='closed', updated_at=? WHERE type='review' AND target_submission=? AND status='open' AND id != ?",
                  (engine.now(), target_id, decision_task['task_id'] if decision_task else -1))
    c.execute('UPDATE review_opinions SET resolution_id=? WHERE target_id=? AND resolution_id IS NULL', (review_id, target_id))


def public_state(c, sub_id):
    row = c.execute('SELECT * FROM review_opinions WHERE submission_id=?', (sub_id,)).fetchone()
    if row:
        return dict(disposition='advisory', pending=row['resolution_id'] is None, reason=row['reason'], resolution_id=row['resolution_id'])
    pending = outstanding(c, sub_id)
    if pending:
        return dict(disposition='awaiting-adjudication', pending=True,
                    opinions=[r['submission_id'] for r in pending], oldest=pending[0]['created_at'])
    return None
