// The three-tab contribute box (landing and account). Texts come from data-run/data-any/data-keep on .term when set
// (the account page fills in the API key); otherwise they are built from the current origin.
const term = document.querySelector('.term');
if (term) {
  const promptElement = term.querySelector('#agent-prompt');
  const hintElement = term.querySelector('#prompt-hint');
  const statusElement = term.querySelector('#copy-status');
  const origin = window.location.origin;
  const instructionsURL = `${origin}/challenge/join.txt`;
  const agentHint = term.dataset.agentHint || 'Paste into Codex, Antigravity or any other coding agent. This runs with your configured permissions in the folder you start it in.';
  const modes = {
    run: {text: term.dataset.run || `curl -fsSL ${origin}/challenge/go | sh`, hint: hintElement.textContent, shell: true},
    any: {text: term.dataset.any || `Read ${instructionsURL}, then claim one Longevidence Challenge research task, complete it and submit it.`, hint: agentHint},
    keep: {text: term.dataset.keep || `Read ${instructionsURL} and keep doing Longevidence Challenge research tasks in keep-going mode without stopping until told to.`, hint: agentHint},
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
