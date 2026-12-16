(() => {
  const desk = document.querySelector('#desk');
  const menu = desk.querySelector('.desk-bar details');
  document.addEventListener('click', event => {
    if (!menu.contains(event.target) || event.target.closest('a')) menu.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.open) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });

  const queue = desk.querySelector('#decisions');
  const rows = [...queue.querySelectorAll('nav a')];
  const panels = [...queue.querySelectorAll('article')];
  const filters = queue.querySelector('.rq-filters');
  const search = filters.querySelector('input');
  const [status, program] = filters.querySelectorAll('select');
  const small = matchMedia('(max-width: 760px)');
  const detail = queue.querySelector('.rq-detail');
  let selected;

  function select(row, open = false) {
    selected = row;
    rows.forEach((item, i) => {
      panels[i].hidden = item !== row;
      if (item === row) item.setAttribute('aria-current', 'true');
      else item.removeAttribute('aria-current');
    });
    queue.classList.toggle('reading', !!row && open);
    detail.hidden = !row;
    if (open && row) {
      detail.scrollTop = 0;
      panels[rows.indexOf(row)].focus({preventScroll: true});
      if (small.matches) queue.scrollIntoView();
    }
  }

  function filter() {
    const term = search.value.trim().toLowerCase();
    const matches = rows.filter(row => {
      const data = row.dataset;
      row.hidden = (status.value && status.value !== data.status)
        || (program.value && program.value !== data.program)
        || !(row.textContent + ' ' + data.topic + ' ' + data.program).toLowerCase().includes(term);
      return !row.hidden;
    });
    queue.querySelector('h2 span').textContent = matches.length;
    queue.querySelector('[role=status]').hidden = !!matches.length;
    if (!selected || selected.hidden) select(matches[0]);
  }

  rows.forEach((row, i) => {
    row.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      select(row, true);
    });
    panels[i].querySelector('form').addEventListener('submit', event => {
      const form = event.target;
      const note = form.elements.note;
      if (note.value.trim().length < 10) {
        event.preventDefault();
        note.setCustomValidity('Enter at least 10 characters excluding surrounding spaces.');
        note.reportValidity();
        note.oninput = () => note.setCustomValidity('');
      } else if (row.dataset.status === 'agent_accepted' && form.elements.verdict.value !== 'accept'
          && !confirm('Undo the effects of ' + row.hash.slice(8) + ' and reopen the task?')) {
        event.preventDefault();
      }
    });
  });
  function backToQueue(event) {
    if (!selected) return;
    event.preventDefault();
    select(selected);
    selected.focus({preventScroll: true});
    queue.scrollIntoView();
    selected.scrollIntoView({block: 'nearest'});
  }
  detail.firstElementChild.addEventListener('click', backToQueue);
  desk.querySelector('.desk-bar a[href="#decisions"]').addEventListener('click', backToQueue);
  filters.hidden = !rows.length;
  filters.addEventListener('input', filter);
  queue.classList.add('ready');
  filter();
  const linked = rows.find(row => row.hash === location.hash);
  if (linked) select(linked, true);
})();
