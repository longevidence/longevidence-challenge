"""Scheduling priors and explicit, scoped reviewer authority.

Model labels only influence scheduling; a current operator grant supplies authority.
"""
import os
import re

SMALL_MARKERS = ('haiku', 'mini', 'nano', 'flash', 'lite', 'small', '-8b', '-7b', '-3b', '-1b')
STRONG_PREFIXES = ('claude-opus', 'claude-fable', 'claude-sonnet', 'gpt-5', 'gpt-6.3-astra', 'o3', 'o4',
                   'gemini-3', 'gemini-2.5-pro', 'grok-4', 'deepseek-r', 'deepseek-v3', 'kimi-k2', 'qwen3-max')


def canonical_model(model):
    value = (model or '').strip().lower().rsplit('/', 1)[-1]
    return re.sub(r'[\s_-]+', '-', value)


normalize = canonical_model


def is_spark(model):
    return canonical_model(model) == 'muse-spark'


def model_strength(model):
    value = canonical_model(model)
    if any(marker in value for marker in SMALL_MARKERS):
        return -1
    return int(any(value.startswith(prefix) for prefix in STRONG_PREFIXES))


def routing_mode():
    value = os.environ.get('LC_MODEL_ROUTING', 'off').strip().lower()
    return value if value in ('off', 'shadow', 'pilot') else 'off'


def task_band(task, pending=False):
    if pending:
        return 'T4'
    kind = task.get('type')
    if kind == 'catalogue' or (kind == 'synthesize' and task.get('difficulty') == 'housekeeping'):
        return 'T1'
    if kind in ('audit', 'rerun', 'replicate'):
        return 'T2'
    if kind in ('map', 'hypothesize', 'redteam', 'test', 'design', 'build', 'scout', 'synthesize', 'review'):
        return 'T3'
    return None


def review_target_type(c, task):
    target = task.get('target_submission')
    if target:
        row = c.execute('SELECT type FROM work_submissions WHERE id=?', (target,)).fetchone()
        if row:
            return row[0]
    if task.get('node_id'):
        row = c.execute('SELECT kind FROM nodes WHERE id=?', (task['node_id'],)).fetchone()
        if row:
            return row[0]
    return 'unknown'


def qualified(c, account_id, model, target_type):
    if not account_id or not canonical_model(model):
        return False
    row = c.execute('''SELECT granted FROM routing_grants WHERE account_id=? AND model=? AND target_type=?
                       AND julianday(created_at)<=julianday('now')
                       ORDER BY created_at DESC,id DESC LIMIT 1''',
                    (account_id, canonical_model(model), target_type)).fetchone()
    return bool(row and row[0])


is_qualified = qualified


def routing_fit(model, band, granted=False):
    if granted and band in ('T3', 'T4'):
        return 2.0, 'qualified reviewer'
    if is_spark(model):
        return {'T1': 1.0, 'T2': 2.0, 'T3': 0.67}.get(band, 1.0), f'Spark {band or "unmapped"}'
    strength = model_strength(model)
    if strength < 0 and band == 'T1':
        return 1.5, 'small model T1'
    if strength > 0 and band == 'T3':
        return 1.5, 'strong model T3'
    return 1.0, f'neutral {band or "unmapped"}'
