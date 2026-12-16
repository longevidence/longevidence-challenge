// Display names and goals for the five independent recognition-2027 jobs.
// The progress log contains agent updates and supervisor bookkeeping. Use
// only dated prose for dialogue. Never evaluate Markdown, links or commands.
const jobs = {
  itp: ['NIA ITP', 'Compare the evidence for a new intervention with earlier trial results.', 0],
  regen: ['NIH ReGen', 'Look for independent human evidence for a new use of a generic drug.', 1],
  time: ['NIH Time', 'Can the evidence graph answer questions using only what was known at the time?', 2],
  synergy: ['BioASQ Synergy', 'Build and evaluate a system for finding relevant biomedical papers.', 3],
  pqasd: ['BioASQ PQASD', 'Compare two ways of translating questions into Open Targets queries.', 4],
};

function roomEvents(id, log) {
  const [, goal, kind] = jobs[id];
  const agent = robots[kind][0].toLowerCase();
  const result = [{ agent, action: 'goal', text: goal }];
  if (jobs[id][3] === 'sandbox') {
    const updates = log ? log.split('\n').map((line) => ({ ...JSON.parse(line), agent })) : [];
    return updates[0]?.action === 'goal' ? updates : result.concat(updates);
  }
  for (const line of log.split('\n')) {
    const split = line.indexOf(' ');
    const at = line.slice(0, split);
    if (!Number.isFinite(Date.parse(at))) continue;
    const text = line
      .slice(split + 1)
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .replace(/[*`]/g, '')
      .trim();
    if (!/^[A-Z]/.test(text) || /^(ERROR|WARN|Traceback|HTTP|Failed to|Error:)/.test(text)) continue;
    // A best-effort animation cue for a reported milestone, not a tool trace.
    const finding = text
      .split(/(?<=[.!?])\s+/)
      .find((sentence) =>
        /\b(found|matched|passed|agreed|confirmed|reproduced|discrepancy|correction|replayed)\b/i.test(
          sentence,
        ),
      );
    let action = 'think';
    if (finding) action = 'finding';
    else if (
      /\b(test(?:s|ing|ed)?|measur(?:e|ing|ed)|rerun|benchmark|analysis|validat(?:ing|ed|e)|simulat(?:e|ed|ing|ions?))\b/i.test(
        text,
      )
    )
      action = 'test';
    else if (
      /\b(search(?:ed|es|ing)?|look(?:ing)? up|download(?:ed|ing)?|sources?|read(?:ing)?|retrieval|brows(?:e|ing))\b/i.test(
        text,
      )
    )
      action = 'search';
    else if (/\b(writ\w+|wrote|draft\w*|report|submit|release\w*|catalogue)\b/i.test(text)) action = 'write';
    // A model name in a literature search or a finding is not a run.
    if (
      !finding &&
      /\b(?:run(?:ning)?|ran|using|used|inference|predict\w*|simulat\w*|folding|model(?:l?ing)?|analy[sz]\w*)\b/i.test(
        text,
      ) &&
      !['search', 'write'].includes(action) &&
      modelCue(text)
    )
      action = 'test';
    result.push({ agent, action, text, at, finding });
  }
  return result;
}
