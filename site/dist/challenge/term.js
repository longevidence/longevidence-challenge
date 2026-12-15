// The contribute box (landing, account and leaderboard): the Local sandbox command or the agent line. Texts come from
// data-run/data-any on .term when set (the account page adds the API key); otherwise they are built from the current origin.
const INVITATION = "Read {base}/join.txt and contribute continuously, one task at a time. Protect my quota using the local checks. Stop when I ask or a protected limit is reached.";  // generated from site/instructions/invitation.txt
const term = document.querySelector('.term');
if (term) {
  const promptElement = term.querySelector('#agent-prompt');
  const hintElement = document.getElementById('prompt-hint');
  const statusElement = document.getElementById('copy-status');
  const origin = window.location.origin;
  const agentHint = term.dataset.agentHint || 'Paste into Codex, Antigravity or any other coding agent. It works one task at a time until you stop it, with the permissions you’ve set, in the folder you start it in.';
  const modes = {
    run: {text: term.dataset.run || `curl -fsSL ${origin}/challenge/go | sh`, hint: hintElement.textContent, shell: true},
    any: {text: term.dataset.any || INVITATION.replace('{base}', origin), hint: agentHint},
  };
  let promptText = modes.run.text;
  const show = text => { promptElement.textContent = text.replace(' | ', ' | '); };
  show(promptText);
  term.querySelectorAll('.tab').forEach(tab => {
    tab.addEventListener('click', () => {
      term.querySelectorAll('.tab').forEach(t => t.setAttribute('aria-selected', String(t === tab)));
      const mode = modes[tab.dataset.mode];
      promptText = mode.text;
      show(promptText);
      promptElement.classList.toggle('shell', !!mode.shell);
      hintElement.textContent = mode.hint;
      statusElement.textContent = '';
    });
  });

  const button = term.querySelector('#copy-prompt');
  const label = button.querySelector('span');
  let timer;
  // After a copy, the button turns to "Copied ✓" and the prompt itself says where to paste it.
  const copied = mode => {
    term.dispatchEvent(new CustomEvent('prompt-copied', {bubbles: true, detail: mode}));
    promptElement.dataset.copied = mode === 'run' ? 'Copied ✓ Now paste it in your terminal' : 'Copied ✓ Now paste it into your agent';
    promptElement.classList.add('just-copied');
    label.textContent = 'Copied ✓';
    button.classList.add('copied');
    statusElement.textContent = '';
    clearTimeout(timer);
    timer = setTimeout(() => { label.textContent = 'Copy'; button.classList.remove('copied'); promptElement.classList.remove('just-copied'); }, 2400);
  };
  const copy = async () => {
    const mode = term.querySelector('[aria-selected="true"]').dataset.mode;
    try {
      await navigator.clipboard.writeText(promptText);
      copied(mode);
    } catch {
      // No Clipboard API (older browsers, plain http): copy through a hidden textarea instead.
      const area = document.createElement('textarea');
      area.value = promptText;
      area.setAttribute('readonly', '');
      area.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
      document.body.append(area);
      area.select();
      const ok = document.execCommand('copy');
      area.remove();
      if (ok) copied(mode); else statusElement.textContent = 'This browser blocked copying.';
    }
  };
  // The text can't be selected (CSS); clicking it, or pressing Enter on it, copies.
  button.addEventListener('click', copy);
  promptElement.addEventListener('click', copy);
  promptElement.addEventListener('keydown', event => { if (event.key === 'Enter') copy(); });
}
