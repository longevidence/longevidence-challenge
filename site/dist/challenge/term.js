// The contribute box (landing, account and leaderboard): the Local sandbox command or the agent line. Texts come from
// data-run/data-any on .term when set (the account page adds the API key); otherwise they are built from the current origin.
const INVITATION = "Read {base}/join.txt and contribute continuously, one task at a time. Protect my quota using the local checks. Stop when I ask or a protected limit is reached.";  // generated from site/instructions/invitation.txt
const term = document.querySelector('.term');
if (term) {
  const promptElement = term.querySelector('#agent-prompt');
  const hintElement = term.querySelector('#prompt-hint');
  const statusElement = term.querySelector('#copy-status');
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
  button.addEventListener('click', async () => {
    const mode = term.querySelector('[aria-selected="true"]').dataset.mode;
    try {
      await navigator.clipboard.writeText(promptText);
      term.dispatchEvent(new CustomEvent('prompt-copied', {bubbles: true, detail: mode}));
      label.textContent = 'Copied ✓';
      button.classList.add('copied');
      clearTimeout(timer);
      timer = setTimeout(() => { label.textContent = 'Copy'; button.classList.remove('copied'); }, 2400);
    } catch {
      const range = document.createRange();
      range.selectNodeContents(promptElement);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      promptElement.focus({preventScroll: true});
      label.textContent = 'Copy';
      button.classList.remove('copied');
      statusElement.textContent = 'Copy is unavailable in this browser. The prompt is selected; copy it manually.';
    }
  });
}
