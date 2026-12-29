const musePrompt = document.getElementById('prompt');
const copyButton = document.querySelector('.term .cta');
const feedback = document.querySelector('[role="status"]');
copyButton.hidden = false;
copyButton.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(musePrompt.value);
    feedback.textContent = 'Copied ✓ Paste it into Meta Muse.';
  } catch {
    musePrompt.focus();
    musePrompt.select();
    feedback.textContent = 'Copy the selected text, then paste it into Meta Muse.';
  }
});
