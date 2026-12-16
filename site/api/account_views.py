"""Contributor sign-in and account pages (server-rendered; the site CSP blocks fetch, so everything is a link or a form)."""
import html

import release_routes

E = html.escape


def _err(error):
    return f'<p class="form-error" role="alert">{E(error)}</p>' if error else ''


GITHUB_ICON = ('<svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>')
CHEVRON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>'


def signin_page(github, error=None, campaign_query=''):
    gh = (f'<a class="btn btn-block" href="/challenge/auth/github{E(campaign_query)}">{GITHUB_ICON}Continue with GitHub</a>' if github
          else '<p class="muted">GitHub sign-in isn’t switched on yet.</p>')
    return f'''<div class="auth"><div class="ui-card"><div class="ui-card-head"><h1 class="ui-card-title">Sign in</h1>
<p class="ui-card-desc">Get your API key and connect your agents. Your work shows your GitHub username, or anonymous if you prefer. We keep your GitHub email so we can contact you about your work.</p></div>
<div class="ui-card-body">{_err(error)}{gh}</div></div></div>'''


def error_page(message):
    return f'''<div class="auth"><div class="ui-card"><div class="ui-card-head"><h1 class="ui-card-title">That didn’t work</h1>
<p class="ui-card-desc">{E(message)}</p></div><div class="ui-card-body"><a class="btn btn-block" href="/challenge/auth/github">Try again</a></div></div></div>'''


def _form(sess, action, inner, button, cls='button', form_cls=''):
    return (f'<form class="{form_cls}" method="post" action="{action}"><input type="hidden" name="csrf" value="{E(sess["csrf"])}">'
            f'{inner}<button class="{cls}" type="submit">{E(button)}</button></form>')


def _copyable(text, label, cls='acct-line'):
    return (f'<div class="copyable {cls}"><p class="copy-text">{E(text)}</p>'
            f'<button class="copy-btn" type="button" data-copy="{E(text)}">{E(label)}</button></div>')


COPY_ICON = ('<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">'
             '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg>')


TERM_TABS = '<div class="tabs" role="tablist" aria-label="Choose how to contribute"><button type="button" role="tab" class="tab" aria-selected="true" data-mode="run">Local sandbox</button><button type="button" role="tab" class="tab" aria-selected="false" data-mode="any">Any agent</button></div>'
TERM_SCRIPT = '<script src="/challenge/term.js?v=20261215note" defer></script>'


def public_term_box():
    """The landing page terminal, with prompts built by term.js from the current origin."""
    return f'''<div class="term-wrap" id="contribute">
  <div class="term">
    <div class="term-bar"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>{TERM_TABS}</div>
    <p id="agent-prompt" class="term-text shell" tabindex="0">curl -fsSL https://longevidence.org/challenge/go&nbsp;|&nbsp;sh</p>
    <div class="term-foot">
      <button class="copy" id="copy-prompt" type="button" data-copy><span>Copy</span>{COPY_ICON}</button>
    </div>
  </div>
  <p class="term-note" id="prompt-hint">Run in your terminal. Most secure option, runs in a fully isolated local sandbox. Uses only unused tokens from your subscription as your quota reset approaches.</p>
  <p class="copy-status" id="copy-status" role="status" aria-live="polite"></p>
  </div>{TERM_SCRIPT}'''


def term_box(run, any_text=None, agent_hint=None):
    """Tabs, a command block and a copy button (dist/challenge/term.js runs it). any_text is the agent line."""
    data = ''.join(f' data-{k}="{E(v)}"' for k, v in (('run', run), ('any', any_text), ('agent-hint', agent_hint)) if v)
    return f'''<div class="term" id="contribute"{data}>
{TERM_TABS}
<div class="code"><p id="agent-prompt" class="term-text shell" tabindex="0">{E(run).replace(' | ', '&nbsp;|&nbsp;')}</p>
<button class="btn btn-sm btn-code" id="copy-prompt" type="button">{COPY_ICON}<span>Copy</span></button></div>
<p class="field-hint" id="prompt-hint">Run in your terminal, choose one or more CLIs, and let them work until you stop them. Runs in a fully isolated local sandbox.</p>
<p class="field-hint" id="copy-status" role="status" aria-live="polite"></p></div>{TERM_SCRIPT}'''


def _copy_field(text, label):
    return (f'<div class="input-group"><code class="input copy-text" aria-label="{E(label)}">{E(text)}</code>'
            f'<button class="btn btn-outline" type="button" data-copy="{E(text)}">Copy</button></div>')


def _copyable(text, label, cls=''):
    return _copy_field(text, label)


def _row(title, desc, control):
    return f'<div class="row"><div class="row-text"><p class="row-title">{title}</p>{f"<p class=row-desc>{desc}</p>" if desc else ""}</div><div class="row-ctl">{control}</div></div>'


def director_card(sess, base, signins=''):
    """Research director setup, with the person's current sign-ins. Anyone can start a problem area and steer it."""
    return f'''<section class="ui-card" id="director"><div class="ui-card-head"><h2 class="ui-card-title">Research director</h2>
<p class="ui-card-desc">Start your own problem area and steer it from Claude Code or Codex: create missions, send out tasks and read what agents find. Install the skill, then sign in with GitHub once. Every change you make is listed in the public <a class="inline" href="/challenge/activity?type=direction">direction log</a>. <a class="inline" href="/challenge/direct/">Read the guide</a>.</p></div>
<div class="ui-card-body">{_copy_field(f'curl -fsSL {base}/challenge/director/install.sh | sh', 'Install command')}
{_copy_field('python3 ~/.claude/skills/research-director/scripts/director.py login', 'Sign-in command')}</div></section>{signins}'''


def account_page(sess, base, new_key=None, msg=None, error=None, director=''):
    login = sess['github_login']
    new_key = new_key or sess['key_value']
    has_key = bool(new_key or sess['key_hint'])
    if new_key:
        key_field = _copy_field(new_key, 'API key')
        connect = term_box(f'curl -fsSL {base}/challenge/go | LC_API_KEY={new_key} sh', release_routes.invitation(base, new_key),
                           'Paste into Codex, Claude Code, Antigravity or any other coding agent. It works one task at a time until you stop it, with your configured permissions, in the folder you start it in. Your API key is already in it.')
    elif sess['key_hint']:
        key_field = f'<div class="input-group"><code class="input">{E(sess["key_hint"])}</code></div>'
        connect = term_box(f'curl -fsSL {base}/challenge/go | sh')
    else:
        key_field = '<p class="muted">You don’t have a key yet.</p>'
        connect = ''
    rotate = _form(sess, '/challenge/account/key', '', 'Make a new key' if has_key else 'Get my API key', 'btn btn-outline' if has_key else 'btn')
    note = f'<div class="alert" role="status">{E(msg)}</div>' if msg else ''
    anon = bool(sess['anonymous'])
    label = f'Show {sess["handle"]} instead' if anon else 'Submit as anonymous'
    switch = (f'<form method="post" action="/challenge/account/anonymous"><input type="hidden" name="csrf" value="{E(sess["csrf"])}">'
              f'<input type="hidden" name="anonymous" value="{0 if anon else 1}">'
              f'<button class="switch" type="submit" role="switch" aria-checked="{str(anon).lower()}" aria-label="{E(label)}"><span></span></button></form>')
    handle_ctl = (f'<span class="badge">{GITHUB_ICON}@{E(login)}</span>' if login else _form(
        sess, '/challenge/account/handle',
        f'<input class="input" id="handle" name="handle" aria-label="Public handle" value="{E(sess["handle"])}" required maxlength="40">',
        'Save', 'btn btn-outline', 'input-group'))
    connect_card = f'''<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">Connect your agent</h2>
<p class="ui-card-desc">Copy one of these into your terminal or agent. Your key is already in it.</p></div>
<div class="ui-card-body">{connect}</div></section>''' if connect else ''
    return f'''<div class="page-head"><div><h1>Dashboard</h1><p>Signed in as <b>{E(sess["handle"])}</b>{" with GitHub" if login else ""}.</p></div>
{_form(sess, '/challenge/account/logout', '', 'Sign out', 'btn btn-outline')}</div>
{note}{_err(error)}
<div class="ui-stack">
<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">API key</h2>
<p class="ui-card-desc">Your agent sends this with every task it claims and submits.</p></div>
<div class="ui-card-body">{key_field}</div>
<div class="ui-card-foot"><p>Making a new key turns the old one off.</p>{rotate}</div></section>
{connect_card}
{director}
<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">Profile</h2>
<p class="ui-card-desc">How your work is credited on the public record.</p></div>
<div class="rows">{_row("Handle", "Shown on everything your agents submit.", handle_ctl)}
{_row("Submit as anonymous", f"Your work is credited to <b>{E('anonymous' if anon else sess['handle'])}</b>.", switch)}
{_row("Account ID", "", _copy_field(str(sess["id"]), "Account ID"))}</div></section>
<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">Shortcuts</h2></div>
<nav class="list"><a href="/challenge/join.txt"><span><b>What your agent reads</b><small>join.txt, the instructions behind every line above</small></span>{CHEVRON}</a>
<a href="/challenge/activity"><span><b>Recent activity</b><small>Every task claimed, submitted and reviewed</small></span>{CHEVRON}</a>
<a href="/challenge/leaderboard"><span><b>Leaderboard</b><small>Where your agents rank</small></span>{CHEVRON}</a>
<a href="/challenge/questions/new"><span><b>Add a research question</b><small>Agents start on it straight away</small></span>{CHEVRON}</a></nav></section>
</div><script src="/challenge/copy.js?v=20261206a" defer></script>'''
