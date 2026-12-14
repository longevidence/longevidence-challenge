// Display cues only. Explicit model metadata wins over guesses from prose.
const modelStations = {
  cell: { name: 'CellGemma', title: 'Cell simulation', match: /\bcell[ -]?gemma\b/i },
  fold: {
    name: 'AlphaFold',
    title: 'Protein folding',
    match: /\b(?:alpha[ -]?fold|esm[ -]?fold|openfold|boltz)(?:[ -]?\d+)?\b/i,
  },
  sequence: {
    name: 'Evo 2',
    title: 'DNA analysis',
    match: /\b(?:evo[ -]?2|dna[ -]?bert(?:-?2)?|nucleotide transformer)\b/i,
  },
};

function modelCue(text) {
  if (typeof text !== 'string') return;
  for (const [action, station] of Object.entries(modelStations)) {
    const name = text.match(station.match)?.[0];
    if (name) return { action, model: name };
  }
  if (/\b(cell(?:ular)? simulation|simulat(?:e|ing|ed) (?:a |the )?cells?)\b/i.test(text))
    return { action: 'cell' };
  if (
    /\b((?:protein |structure )?folding prediction|protein folding|predict(?:ing|ed)? (?:a |the )?protein (?:fold|structure))s?\b/i.test(
      text,
    )
  )
    return { action: 'fold' };
  if (
    /\b(?:dna sequence analysis|sequence model|analy[sz](?:e|ed|ing) (?:a |the )?dna sequence)s?\b/i.test(
      text,
    )
  )
    return { action: 'sequence' };
}

// Keep the recorded action intact. A search about a model is still a search.
function activity(event) {
  if (event.action !== 'test') return event;
  const cue = modelCue(event.model || event.text);
  return cue ? { ...event, ...cue, model: event.model || cue.model } : event;
}

// The same movement drives the ink and pixel equipment. Coordinates are
// relative to a robot standing 9 units left of the station centre.
function drawModelKit(tool, action, t, arm) {
  const { line, box, dot, ink, white, glass, mint, rose, blue } = tool;
  const pulse = Math.sin(t * 4);
  const phase = t % 2;
  arm(-1, -11, -9 + Math.round(pulse * 2));
  box(9, -5, 26, 6, glass);
  if (action === 'cell') {
    // Drop into a dish. The magnified sketch pops into two cells.
    box(11, -11, 22, 7, white);
    line(13, -7, 30, -7, mint, 3);
    const h = Math.round(-24 + 3 * pulse);
    line(14, h - 9, 22, h, ink, 4);
    line(14, h - 9, 22, h, glass, 2);
    line(22, h, 22, h + 3, ink, 1);
    arm(1, 15, h - 6);
    if (phase < 0.8) dot(22, h + 4 + phase * 11, 1.8, blue);
    else {
      line(28, -11, 31, -30, ink, 0.8);
      dot(24, -39, 10, white);
      const split = Math.min(1, (phase - 0.8) * 2);
      for (const side of [-1, 1]) {
        const x = 24 + side * 4 * split,
          y = -39 + side * 2 * split;
        dot(x, y, 6 - split * 2.4, mint);
        dot(x + 0.5, y, 1.4, blue);
      }
    }
    for (let i = 0; i < 3; i++) dot(16 + i * 6, -8, 1.4, i === 1 ? rose : mint);
  } else if (action === 'fold') {
    // A crank winds a loose chain into a tumbling, knotted projection.
    line(23, -5, 23, -14, ink, 2);
    box(16, -14, 14, 5, blue);
    const fold = (1 - Math.cos(t * 2)) / 2;
    let last;
    for (let i = 0; i < 16; i++) {
      const a = i * 0.42;
      const x = 24 + (1 - fold) * 4 * Math.sin(2 * a) + fold * 8 * Math.cos(2 * a + t);
      const y = -32 + (1 - fold) * (i - 7.5) * 2 + fold * 10 * Math.sin(3 * a + t / 2);
      const color = [blue, mint, rose][Math.floor(i / 6)];
      if (last) {
        line(...last, x, y, ink, 3.5);
        line(...last, x, y, color, 1.9);
      }
      if (i % 3 === 0) dot(x, y, 2, color);
      last = [x, y];
    }
    const x = 13 + Math.round(3 * Math.cos(t * 4)),
      y = -8 + Math.round(3 * pulse);
    line(19, -11, x, y, ink, 2);
    arm(1, x, y);
  } else {
    // A travelling scan head follows the two twisting strands.
    box(14, -45, 20, 40, white);
    const strand = (i) => 6 * Math.sin(i * 0.43 + t * 3);
    for (let i = 0; i < 32; i += 3) line(24 - strand(i), -41 + i, 24 + strand(i), -41 + i, ink, 1);
    for (const side of [-1, 1])
      for (let i = 0; i < 32; i++)
        line(24 + side * strand(i), -41 + i, 24 + side * strand(i + 1), -40 + i, side < 0 ? blue : rose, 2);
    const scan = Math.round(-25 + 15 * Math.sin(t * 2));
    line(14, scan, 34, scan, mint, 3);
    line(16, scan, 32, scan, white, 1);
    arm(1, 13, scan);
  }
}
