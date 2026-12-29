const musePrompt = document.getElementById('prompt');
const copyButton = document.querySelector('.term .cta');
const feedback = document.querySelector('[role="status"]');
copyButton.hidden = false;
copyButton.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(musePrompt.value);
    feedback.textContent = 'Copied ✓ Paste it into Meta Muse.';
    reportCopy();
  } catch {
    musePrompt.focus();
    musePrompt.select();
    feedback.textContent = 'Copy the selected text, then paste it into Meta Muse.';
  }
});

// Count the copy with the source of this page view. The server adds data-view only when tracking is allowed.
function reportCopy() {
  const view = document.querySelector('script[data-view]')?.dataset.view;
  if (!view) return;
  fetch('/challenge/api/visit', {
    method: 'POST', credentials: 'omit', keepalive: true, referrerPolicy: 'no-referrer',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({event: 'prompt_copied', choice: 'muse', view}),
  }).catch(() => {});
}

// Carry public link labels into a signup started here.
const labels = new URLSearchParams();
const arrived = new URLSearchParams(location.search);
for (const key of ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']) {
  if (arrived.has(key)) labels.set(key, arrived.get(key));
}
const code = (arrived.get('s') || '').toLowerCase();
if (!labels.has('utm_source') && /^[xit][0-9]{0,4}$/.test(code)) {
  labels.set('utm_source', {x: 'x', i: 'instagram', t: 'telegram'}[code[0]]);
  if (code.length > 1 && !labels.has('utm_content')) labels.set('utm_content', code);
}
if (labels.toString()) {
  document.querySelectorAll('a[href="/challenge/account"]').forEach(link => link.setAttribute('href', '/challenge/account?' + labels));
}
