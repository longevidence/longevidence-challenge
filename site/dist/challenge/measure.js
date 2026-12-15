// Only send numeric fields. The server owns the path and session for each view.
(() => {
  const initial = document.currentScript.dataset.view;
  if (!initial || navigator.doNotTrack === '1' || navigator.globalPrivacyControl) return;
  function post(data) {
    return fetch('/challenge/api/visit', {
      method: 'POST', credentials: 'omit', keepalive: true, referrerPolicy: 'no-referrer',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
    });
  }
  let current = Promise.resolve(initial);
  let start = 0;
  function leave() {
    const duration = (performance.now() - start) / 1000;
    current?.then(view => view && post({event: '$pageleave', view, duration})).catch(() => {});
    current = null;
  }
  window.commonsNavigation = choice => {
    leave();
    start = performance.now();
    current = post({event: 'commons_view', choice})
      .then(response => response.json()).then(data => data.view).catch(() => null);
  };
  window.addEventListener('pagehide', leave, {once: true});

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
