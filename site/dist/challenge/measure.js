// Only send numeric fields. The server owns the path and session for each view.
(() => {
  const initial = document.currentScript.dataset.view;
  if (navigator.webdriver || !initial || navigator.doNotTrack === '1' || navigator.globalPrivacyControl) return;
  function post(data) {
    return fetch('/challenge/api/visit', {
      method: 'POST', credentials: 'omit', keepalive: true, referrerPolicy: 'no-referrer',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
    });
  }
  function confirm() {
    if (document.visibilityState !== 'visible') return;
    document.removeEventListener('visibilitychange', confirm);
    post({event: '$pageview', view: initial}).catch(() => {});
  }
  document.addEventListener('visibilitychange', confirm);
  confirm();
  let current = Promise.resolve(initial);
  let start = 0;
  let depth;
  function sample() {
    const root = document.scrollingElement;
    if (!current || !root || !root.clientHeight) return;
    const viewport = root.clientHeight;
    const height = Math.max(viewport, root.scrollHeight);
    const limit = height - viewport;
    const y = Math.max(0, Math.min(limit, Math.ceil(root.scrollTop)));
    depth = [y, Math.min(limit, Math.max(y, depth?.[1] || 0)), viewport, height];
  }
  window.addEventListener('scroll', sample, {passive: true});
  window.addEventListener('resize', sample);
  window.addEventListener('load', sample);
  sample();
  function leave() {
    const snapshot = depth;
    depth = undefined;
    const duration = (performance.now() - start) / 1000;
    current?.then(view => view && post({event: '$pageleave', view, duration, depth: snapshot})).catch(() => {});
    current = null;
  }
  window.commonsNavigation = choice => {
    // The old DOM has already been replaced. Use its saved measurements.
    leave();
    queueMicrotask(sample);
    start = performance.now();
    current = post({event: 'commons_view', choice})
      .then(response => response.json()).then(data => data.view).catch(() => null);
  };
  window.addEventListener('pagehide', () => { sample(); leave(); }, {once: true});

  // Web Vitals describe the original document, including its in-page interactions.
  const metrics = {};
  for (const name of ['LCP', 'INP', 'CLS', 'FCP', 'TTFB']) {
    window.webVitals?.['on' + name]?.(metric => { metrics[name] = metric.value; });
  }
  let sent = false;
  function flush() {
    if (sent || !Object.keys(metrics).length) return;
    sent = true;
    post({event: '$web_vitals', view: initial, metrics}).catch(() => {});
  }
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush();
  });
  // pagehide can precede the library's visibilitychange calculation for CLS and INP.
})();
