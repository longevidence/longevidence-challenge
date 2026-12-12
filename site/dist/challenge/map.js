(() => {
  const root = document.querySelector('.research-map');
  const chart = root.querySelector('#connections');
  const svg = chart.querySelector('svg');
  const tip = append(svg.parentElement, 'div', '', 'map-tip');
  tip.hidden = true;
  const panel = chart.querySelector('.map-detail');
  const filters = root.querySelector('.map-filters');
  const search = filters.querySelector('input');
  const area = filters.querySelector('select');
  const tabs = root.querySelectorAll('.map-nav a');

  function showSection(hash) {
    const results = hash === '#hypotheses' || hash === '#graveyard';
    tabs.forEach(link => {
      const current = (link.hash === '#hypotheses') === results;
      link.setAttribute('aria-current', String(current));
      root.querySelector(link.hash).hidden = !current;
    });
  }
  showSection(location.hash);
  window.addEventListener('hashchange', () => showSection(location.hash));
  tabs.forEach(link => link.addEventListener('click', event => {
    event.preventDefault();
    history.replaceState(null, '', link.hash);
    showSection(link.hash);
  }));

  // Use the server-rendered directory as the source for both views.
  const nodes = [...root.querySelectorAll('[data-node]')].map((row, index) => {
    const link = row.querySelector('.question-link');
    const ref = row.dataset.node;
    return {
      row, index, ref, link, area: row.dataset.area,
      label: row.querySelector('.map-area').textContent,
      stats: row.querySelector('.question-stats').textContent,
      search: [link.textContent, row.dataset.topic, ref].join(' ').toLowerCase(),
      parents: [], children: []
    };
  });
  if (!nodes.length) return;
  const byRef = new Map(nodes.map(node => [node.ref, node]));
  const edges = [];
  for (const node of nodes) {
    for (const link of node.row.querySelectorAll('.map-deps a')) {
      const parent = byRef.get(link.textContent);
      node.parents.push(parent || {link});
      if (parent) {
        edges.push({from: parent, to: node});
        parent.children.push(node);
      }
    }
  }

  function filter() {
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    let count = 0;
    for (const node of nodes) {
      node.row.hidden = (area.value && node.area !== area.value) || !terms.every(term => node.search.includes(term));
      if (!node.row.hidden) count++;
    }
    filters.querySelector('[role=status]').textContent = count + (count === 1 ? ' question' : ' questions');
    root.querySelector('#no-matches').hidden = count > 0;
  }
  search.addEventListener('input', filter);
  area.addEventListener('change', filter);
  root.querySelector('#no-matches button').onclick = () => {
    search.value = area.value = '';
    filter();
    search.focus();
  };
  filters.hidden = false;
  filter();

  function append(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    el.textContent = text;
    parent.append(el);
    return el;
  }

  function related(title, links) {
    if (!links.length) return;
    append(panel, 'h3', title + (links.length > 1 ? ' (' + links.length + ')' : ''));
    for (const other of links) {
      if (!other.ref) {
        panel.append(other.link.cloneNode(true));
        continue;
      }
      const button = append(panel, 'button', other.link.textContent, 'map-related');
      button.dataset.area = other.area;
      button.onclick = () => select(other, true);
    }
  }

  function select(node, focus = false) {
    tip.hidden = true;
    for (const n of nodes) {
      n.dot.setAttribute('aria-pressed', String(n === node));
      n.dot.setAttribute('tabindex', n === node ? '0' : '-1');
    }
    for (const edge of edges) {
      edge.path.classList.toggle('highlight', edge.from === node || edge.to === node);
    }
    panel.replaceChildren();
    const head = append(panel, 'div', '', 'map-detail-head');
    append(head, 'span', node.label, 'map-area').dataset.area = node.area;
    append(head, 'span', node.ref, 'mono');
    if (nodes.length > 1) {
      for (const step of [-1, 1]) {
        const button = append(head, 'button', step < 0 ? '←' : '→');
        button.setAttribute('aria-label', (step < 0 ? 'Previous' : 'Next') + ' question');
        button.onclick = () => {
          select(nodes[(node.index + step + nodes.length) % nodes.length]);
          panel.querySelectorAll('.map-detail-head button')[step < 0 ? 0 : 1].focus({preventScroll: true});
        };
      }
    }
    const title = append(panel, 'h2', node.link.textContent);
    title.tabIndex = -1;
    append(panel, 'p', node.stats, 'question-stats');
    append(panel, 'a', 'View question →', 'map-open').href = node.link.href;
    related('Builds on', node.parents);
    related('Leads to', node.children);
    panel.scrollTop = 0;
    if (focus) {
      title.focus({preventScroll: true});
      if (panel.getBoundingClientRect().top < 70) chart.scrollIntoView({block: 'start'});
    }
  }

  function shape(tag, attrs, parent = svg) {
    const el = document.createElementNS(svg.namespaceURI, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    parent.append(el);
    return el;
  }

  // Group by research area. Start on a spiral, then spread neighbours apart
  // and pull linked questions together. No animation or ongoing simulation.
  const groups = [...new Set(nodes.map(n => n.area))].map(key => nodes.filter(n => n.area === key));
  function layout() {
    const width = svg.clientWidth;
    const height = svg.clientHeight;
    if (!width || !height) return;
    const stretch = Math.max(1, width / height * .92);
    const spacing = Math.min(65, Math.sqrt(width * (height - 90) / stretch / nodes.length) * .88);
    groups.forEach((group, i) => {
      const left = i === 0 || i === 3;
      const top = i < 2;
      const cx = groups.length === 1 ? width / 2 : width * (left ? .26 : .74);
      const cy = groups.length <= 2 ? height / 2 : height * (top ? .29 : .71);
      group.label.setAttribute('x', cx);
      group.label.setAttribute('y', top ? 31 : height - 19);
      group.forEach((n, j) => {
        n.cx = cx;
        n.cy = cy;
        n.x = cx + Math.cos(j * 2.4 + i) * Math.sqrt(j) * spacing * .72 * stretch;
        n.y = cy + Math.sin(j * 2.4 + i) * Math.sqrt(j) * spacing * .55;
      });
    });
    for (let k = 0; k < 70; k++) {
      for (const n of nodes) {
        n.x += (n.cx - n.x) * .055;
        n.y += (n.cy - n.y) * .07;
      }
      for (const {from, to} of edges) {
        const pull = from.area === to.area ? .046 : .008;
        const dx = (to.x - from.x) * pull, dy = (to.y - from.y) * pull;
        from.x += dx;
        from.y += dy;
        to.x -= dx;
        to.y -= dy;
      }
      for (const n of nodes) {
        for (let j = 0; j < n.index; j++) {
          const other = nodes[j];
          const dx = (n.x - other.x) / stretch, dy = n.y - other.y;
          const d = Math.hypot(dx, dy) || .01;
          const push = Math.max(0, spacing - d) * .45 / d;
          n.x += dx * push * stretch;
          n.y += dy * push;
          other.x -= dx * push * stretch;
          other.y -= dy * push;
        }
        n.x = Math.max(24, Math.min(width - 24, n.x));
        n.y = Math.max(55, Math.min(height - 54, n.y));
      }
    }
    for (const n of nodes) n.dot.setAttribute('transform', `translate(${n.x} ${n.y})`);
    for (const {from: a, to: b, path} of edges) {
      const x = (a.x + b.x) / 2 + (b.y - a.y) * .13;
      const y = (a.y + b.y) / 2 + (a.x - b.x) * .13;
      path.setAttribute('d', `M${a.x},${a.y} Q${x},${y} ${b.x},${b.y}`);
    }
  }

  for (const group of groups) {
    group.label = shape('text', {'data-area': group[0].area, 'text-anchor': 'middle'});
    group.label.textContent = group[0].label;
  }
  for (const edge of edges) edge.path = shape('path', {'data-area': edge.from.area});
  for (const n of nodes) {
    const size = Math.min(15, 8 + n.children.length * 1.7);
    n.dot = shape('g', {role: 'button', 'data-area': n.area, 'aria-label': n.label + '. ' + n.link.textContent});
    n.dot.onpointerenter = event => {
      if (event.pointerType !== 'mouse') return;
      tip.textContent = n.row.dataset.topic || n.link.textContent;
      tip.hidden = false;
      const left = Math.min(svg.clientWidth - tip.offsetWidth - 8, n.x - tip.offsetWidth / 2);
      tip.style.left = Math.max(8, left) + 'px';
      tip.style.top = (n.y > tip.offsetHeight + 24 ? n.y - tip.offsetHeight - 22 : n.y + 22) + 'px';
    };
    n.dot.onpointerleave = () => { tip.hidden = true; };
    shape('circle', {r: 19, class: 'hit'}, n.dot);
    shape('circle', {r: size + 6, class: 'ring'}, n.dot);
    shape('circle', {r: size, class: 'point'}, n.dot);
    n.dot.onclick = () => select(n);
    n.dot.onkeydown = event => {
      const step = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[event.key];
      if (!step && event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      const next = nodes[(n.index + (step || 0) + nodes.length) % nodes.length];
      select(next);
      next.dot.focus({preventScroll: true});
    };
    const locate = n.row.querySelector('.locate');
    locate.hidden = false;
    locate.onclick = () => {
      select(n, true);
      chart.scrollIntoView({block: 'start'});
    };
  }
  chart.hidden = false;
  select(nodes.find(n => n.parents.length) || nodes[0]);
  new ResizeObserver(layout).observe(svg);
})();
