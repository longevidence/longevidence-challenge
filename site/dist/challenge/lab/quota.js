// Only the Docker viewer and same-owner gateway expose this endpoint.
;(() => {
  const native = window.pocketDesktop && window.webkit?.messageHandlers?.lab;
  if (native ? !window.pocketRemote : !location.search.includes('rooms') || location.pathname.includes('/view/')) return;
  let serial = 0;
  const pending = new Map();
  if (native) {
    // lab.js shares this native reply channel for workers and contributions.
    const previous = window.labQuotaReply;
    window.labQuotaReply = (id, status, body) => pending.has(id) ? pending.get(id)({ status, body }) : previous?.(id, status, body);
  }
  async function request(values) {
    let reply;
    if (native) {
      const id = String(++serial);
      reply = await new Promise(resolve => {
        const timer = setTimeout(() => { pending.delete(id); resolve({status: 0}); }, 8000);
        pending.set(id, response => { clearTimeout(timer); pending.delete(id); resolve(response); });
        native.postMessage({ action:'quota', id, body:values ? JSON.stringify(values) : '' });
      });
    } else {
      const response = await fetch('/quota', {
        method: values ? 'POST' : 'GET', cache:'no-store', redirect:'error',
        signal: AbortSignal.timeout(8000),
        ...(values && { headers:{'Content-Type':'application/json','X-Lab-Settings':'1'}, body:JSON.stringify(values) }),
      });
      reply = {status: response.status, body: await response.text()};
    }
    if (reply.status !== 200) throw new Error(String(reply.status));
    const data = JSON.parse(reply.body);
    if (!['immediate','paced'].includes(data.mode) || !/^[a-f0-9]{64}$/.test(data.revision)
      || ![data.weekly,data.short].every(n => Number.isInteger(n) && n >= 0 && n <= 100)) throw new Error('Invalid settings');
    return data;
  }

  const button = document.createElement('button');
  button.id = 'quotaButton';
  button.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M3 7h5m5 0h8M3 17h10m5 0h3"/><circle cx="10.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/></svg>Usage';
  button.setAttribute('aria-haspopup','dialog');
  const panel = document.createElement('dialog');
  panel.id = 'quotaPanel';
  panel.setAttribute('aria-labelledby','quotaTitle');
  panel.innerHTML = `
    <form>
      <div class="qHead"><h2 id="quotaTitle">Usage</h2><button type="button" aria-label="Close settings">×</button></div>
      <div class="qPanes">
        <button type="button" id="showUsage">Usage</button>
        <button type="button" id="showWorkers" hidden>Workers</button>
        <button type="button" id="showSettings">Settings</button>
      </div>
      <div class="qUsage"></div>
      <div class="qWorkers" hidden></div>
      <div class="qBody">
        <p>Applies to all research agents on this computer.</p>
        <fieldset><legend>When to work</legend>
          <label><input type="radio" name="mode" value="immediate"><span><b>Use subscription quota straight away</b><small>Work now until you reach your reserve.</small></span></label>
          <label><input type="radio" name="mode" value="paced"><span><b>Pace the quota usage</b><small>Spread work out and speed up near each reset.</small></span></label>
        </fieldset>
        <h3>Keep for yourself</h3>
        ${[['weekly','Weekly'],['short','Five-hour']].map(([key,title]) => `
          <div class="qLimit"><label for="q-${key}">${title}</label>
            <output for="q-${key}"></output>
            <input id="q-${key}" name="${key}" type="range" min="0" max="100" step="1">
          </div>`).join('')}
        <p>The five-hour reserve applies only when your provider reports that limit.</p>
        <div class="qSummary"></div>
        <label class="qConfirm" hidden><input type="checkbox">Allow work without checking limits set to 0%.</label>
      </div>
      <div class="qFoot"><span role="status"></span><button type="submit">Save changes</button></div>
    </form>`;
  const form = panel.querySelector('form');
  const save = form.querySelector('[type=submit]');
  const note = form.querySelector('[role=status]');
  const confirm = form.querySelector('[type=checkbox]');
  const sliders = [...form.querySelectorAll('[type=range]')];
  const usage = form.querySelector('.qUsage');
  let selected, reports = [], refresh;
  const stamp = at => new Date(at * 1000).toLocaleString(undefined,
    {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
  const fmt = n => n.toLocaleString(undefined,{maximumFractionDigits:4});
  const names = {weekly:'Weekly','5h':'Five-hour'};
  function add(parent,tag,text,cls) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  }
  function showUsage(data) {
    reports = data.usage || [];
    const open = new Set([...usage.querySelectorAll('details[open]')].map(d=>d.dataset.id));
    const report = reports.find(r=>r.cli===selected) || reports[0];
    usage.replaceChildren();
    if (!report) return add(usage,'p','Waiting for a connected CLI.');
    selected = report.cli;
    const tabs = add(usage,'div',null,'qProviders');
    for (const r of reports) {
      const tab = add(tabs,'button',r.cli);
      tab.type = 'button';
      tab.setAttribute('aria-pressed',String(r===report));
      tab.onclick = () => { selected = r.cli; showUsage(data); };
    }
    if (report.plan) add(usage,'small','Plan · '+({prolite:'Pro Lite',pro:'Pro',plus:'Plus'}[report.plan] || report.plan),'qPlan');
    const now = Date.now()/1000;
    for (const [key,[left,reset]] of Object.entries(report.windows)) {
      const card = add(usage,'section',null,'qWindow');
      const line = add(card,'div',null,'qLine');
      add(line,'b',names[key]);
      if (left == null || (reset && reset <= now)) {
        add(line,'b','Awaiting reading');
        continue;
      }
      add(line,'strong',fmt(left)+'% left');
      const bar = add(card,'div',null,'qBar');
      add(bar,'i').style.width = left+'%';
      const info = add(card,'div',null,'qLine');
      add(info,'small',fmt(100-left)+'% used');
      add(info,'small',reset ? 'Resets '+stamp(reset) : 'Reset time unavailable');
    }
    if (!Object.keys(report.windows).length) add(usage,'p','No quota reading yet.');
    if (report.at) add(usage,'p',(now-report.at>120?'Last known · ':'Checked ')+stamp(report.at),'qTime');
    const rates = report.calibration || {};
    const percent = n => n < 0.01 ? '<0.01%' : '≈'+fmt(+n.toFixed(2))+'%';
    function shares(rows) {
      return Object.keys(rates).flatMap(key => {
        const measured = rows.filter(r=>r.tokens);
        if (!measured.length || measured.some(r=>!r.estimate?.[key])) return [];
        const part = measured.reduce((sum,r)=>sum+r.estimate[key],0);
        return [percent(part)+' '+(key==='weekly'?'weekly':'of 5h')];
      }).join(' · ');
    }
    const basis = Object.entries(rates).map(([k,r])=>names[k]+' · '+fmt(r.points)+' percentage points across '+r.runs+(r.runs===1?' run':' runs'));
    if (basis.length) {
      const help = add(usage,'details',null,'qBasis');
      add(help,'summary','How estimates work');
      for (const line of basis) add(help,'small',line);
      add(help,'p','Each agent gets a share of the observed quota change proportional to its reported tokens. Cached tokens count equally. Other account activity, caching, model differences and rounding can skew estimates. Each reset starts a new sample.');
    } else add(usage,'p','Learning your rate. Estimates appear after completed runs move the quota meter.','qHelp');
    add(usage,'h3','Recent tasks');
    const groups = new Map();
    for (const row of report.runs) {
      const id = row.slot + '/' + row.parent;
      if (!groups.has(id)) groups.set(id,[]);
      groups.get(id).push(row);
    }
    if (!groups.size) add(usage,'p','Task usage appears once a worker starts tracking a run.');
    for (const [id,rows] of groups) {
      const lead = rows.find(r=>!r.assistant) || rows[0];
      const details = add(usage,'details');
      details.dataset.id = report.cli + id;
      details.open = open.has(details.dataset.id);
      const summary = add(details,'summary');
      const title = add(summary,'span',null,'qLine');
      add(title,'b',lead.task);
      const total = rows.reduce((a,r)=>a+(r.tokens||0),0);
      const partial = rows.some(r=>r.partial || !r.tokens || !r.end);
      const share = shares(rows);
      add(title,'b',share || (!lead.end ? 'In progress' : total ? fmt(total)+' tokens' : 'Unreported'),share?'qEstimate':'');
      if (share) add(summary,'small',(partial?'So far · ':'')+fmt(total)+' tokens');
      if (lead.title) add(summary,'small',lead.title,'qTaskTitle');
      add(summary,'small',stamp(lead.start)+' · '+rows.length+(rows.length===1?' agent':' agents'));
      for (const row of rows.sort((a,b)=>a.assistant-b.assistant)) {
        const item = add(details,'div',null,'qAgent');
        const line = add(item,'div',null,'qLine');
        add(line,'b',row.assistant?'Assistant '+row.assistant:'Researcher '+row.slot);
        const portion = shares([row]);
        add(line,'b',portion || (row.tokens ? fmt(row.tokens)+' tokens' : row.end?'Unreported':'In progress'),portion?'qEstimate':'');
        if (portion) add(item,'small',fmt(row.tokens)+' tokens'+(!row.end?' so far':''));
        if (row.cached) add(item,'small',fmt(row.cached)+' cached');
      }
    }
    if (groups.size) add(usage,'p','Estimates use your full subscription limit for each window. Task totals include the agents listed inside. Tokens include cached reads.','qHelp');
  }
  // Usage, Workers (from lab.js) and Settings share one panel.
  const workers = form.querySelector('.qWorkers');
  form.querySelector('#showWorkers').hidden = !window.mountWorkers;
  function switchPane(pane) {
    usage.hidden = pane !== 'usage';
    workers.hidden = pane !== 'workers';
    form.querySelector('.qBody').hidden = form.querySelector('.qFoot').hidden = pane !== 'settings';
    for (const name of ['usage','workers','settings'])
      form.querySelector('#show' + name[0].toUpperCase() + name.slice(1)).setAttribute('aria-pressed',String(pane === name));
    if (pane === 'workers') window.mountWorkers(workers, () => panel.open && !workers.hidden);
    panel.scrollTop = 0;
  }
  form.querySelector('#showUsage').onclick = () => switchPane('usage');
  form.querySelector('#showWorkers').onclick = () => switchPane('workers');
  form.querySelector('#showSettings').onclick = () => switchPane('settings');
  panel.addEventListener('close',()=>clearInterval(refresh));
  let original;
  const values = () => ({mode:form.elements.mode.value,weekly:+sliders[0].value,short:+sliders[1].value,revision:original.revision});
  function preview() {
    const data = values();
    for (const slider of sliders) {
      slider.previousElementSibling.textContent = slider.value + '%';
      slider.setAttribute('aria-valuetext', slider.value + '% reserved');
      slider.style.setProperty('--keep',slider.value+'%');
    }
    const zero = sliders.some(input => +input.value === 0);
    confirm.parentElement.hidden = !zero;
    const summary = panel.querySelector('.qSummary');
    summary.textContent = zero ? '0% disables protection for that limit.' :
      data.weekly === 100 || data.short === 100 ? '100% pauses work whenever that limit applies.' :
      'Agents can use up to '+(100-data.weekly)+'% of your weekly quota. Your own use counts too.';
    summary.classList.toggle('qWarn',zero);
    save.disabled = (zero && !confirm.checked) || ['mode','weekly','short'].every(k => data[k] === original[k]);
  }
  function load(data) {
    original = data;
    showUsage(data);
    form.elements.mode.value = data.mode;
    sliders[0].value = data.weekly;
    sliders[1].value = data.short;
    confirm.checked = false;
    preview();
  }
  form.oninput = e => {
    note.textContent = '';
    if (e.target !== confirm) confirm.checked = false;
    preview();
  };
  panel.querySelector('.qHead button').onclick = () => panel.close();
  panel.onclick = e => { if (e.target === panel) panel.close(); };
  form.onsubmit = async e => {
    e.preventDefault();
    if (save.disabled) return;
    const policy = values();
    form.querySelectorAll('input,button').forEach(el => el.disabled = true);
    note.textContent = 'Saving…';
    try {
      load(await request(policy));
      note.textContent = 'Saved. Agents check within 30 seconds.';
    } catch (error) {
      note.textContent = error.message === '409' ? 'Settings changed elsewhere. Reopen to review.' : 'Could not save. Reopen to retry.';
    } finally {
      form.querySelectorAll('input,button:not([type=submit])').forEach(el => el.disabled = false);
    }
  };
  let cached;
  button.onclick = async () => {
    if (cached) {
      load(cached);
      note.textContent = 'Changes apply while agents run.';
      switchPane('usage');
      panel.showModal();
      panel.scrollTop = 0;
    }
    button.disabled = !cached;
    try {
      const fresh = cached = await request();
      if (!panel.open) {
        load(fresh);
        note.textContent = 'Changes apply while agents run.';
        switchPane('usage');
        panel.showModal();
      } else if (save.disabled) load(fresh);
      else showUsage(fresh);
      clearInterval(refresh);
      refresh = setInterval(async () => {
        if (document.hidden || usage.hidden) return;
        try { showUsage(await request()); }
        catch { const time = usage.querySelector('.qTime'); if (time) time.textContent = 'Disconnected · '+stamp(reports.find(r=>r.cli===selected).at); }
      },30000);
    } catch {
      if (!panel.open) window.alert('Could not read usage. Check the connection and try again.');
    } finally { button.disabled = false; }
  };
  async function connect() {
    try {
      cached = await request();
      document.body.append(panel);
      document.getElementById('menuButton').before(button);
    } catch (error) {
      if (!['403','404'].includes(error.message)) setTimeout(connect,10000);
    }
  }
  connect();
})();
