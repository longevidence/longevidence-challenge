// Map checks. Usage: node site/docs/check-map.mjs [origin] [landscape|commons|all]
//   landscape  the research tree at /science: whole tree, goal filter, views, keyboard, search, history, iPad and phone layouts
//   commons    the Research Commons network at /science?view=network (frame timings depend on the machine; compare at the same size)
// SHOTS=<dir> saves screenshots of the landscape at desktop, iPad (834px) and phone widths.
import assert from 'node:assert/strict';
const {chromium} = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const origin = process.argv[2] || 'https://longevidence.org';
const mode = process.argv[3] || 'all';
const shots = process.env.SHOTS;
const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});

async function landscape() {
  for (const [width, height, name] of [[1440, 900, 'desktop'], [834, 1112, 'ipad'], [390, 844, 'phone']]) {
    const phone = width < 500;
    const page = await browser.newPage({viewport: {width, height}, deviceScaleFactor: 2, isMobile: phone, hasTouch: phone});
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const res = await page.goto(new URL('/science', origin).href);
    assert.equal(res.status(), 200);
    await page.waitForSelector('#landscape .lz-chart .lz-node');
    await page.evaluate(() => document.fonts.ready);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name + ': no sideways scroll');
    const count = await page.locator('#landscape .lz-node').count();
    assert.ok(count > 0, 'branches drawn');
    const labels = await page.locator('#landscape .lz-node .lz-label').evaluateAll(ts => ts.map(t => t.getBBox().width));
    assert.ok(labels.every(w => w > 0), 'every label has width');
    if (shots) await page.screenshot({path: `${shots}/map-${name}.png`, fullPage: false});

    // Select the first branch that has children, then go into it with the keyboard.
    const parent = page.locator('#landscape .lz-node[aria-expanded]').first();
    const id = await parent.getAttribute('data-id');
    await parent.click();
    await page.waitForURL(u => new URL(u).searchParams.get('focus') === id);
    assert.match(await page.locator('.lz-crumbs').textContent(), /All branches/);
    await page.locator(`#landscape .lz-node[data-id="${id}"]`).focus();
    await page.keyboard.press('ArrowRight');
    const child = await page.evaluate(() => new URL(location.href).searchParams.get('focus'));
    assert.notEqual(child, id, 'ArrowRight moves into the branch');
    assert.equal(await page.evaluate(() => document.activeElement.dataset.id), child, 'focus follows the active branch');
    // ArrowLeft closes an open branch first, then moves up to the parent.
    for (let i = 0; i < 2 && await page.evaluate(() => new URL(location.href).searchParams.get('focus')) !== id; i++) await page.keyboard.press('ArrowLeft');
    assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('focus')), id, 'ArrowLeft goes back up');
    await page.locator('.lz-fold button[data-fold="all"]').click();   // reopen anything ArrowLeft closed

    // The whole tree is drawn at once: every area, program, mission and question has a node.
    const branches = await page.evaluate(() => JSON.parse(document.getElementById('lz-data').textContent).nodes.filter(n => n.type !== 'record').length);
    assert.equal(await page.locator('#landscape .lz-node').count(), branches, 'every branch is visible');
    await page.locator('.lz-fold button[data-fold="areas"]').click();
    const roots = await page.evaluate(() => JSON.parse(document.getElementById('lz-data').textContent).nodes.filter(n => !n.parent).length);
    assert.equal(await page.locator('#landscape .lz-node').count(), roots, 'Collapse all leaves the top-level areas');
    await page.locator('.lz-fold button[data-fold="all"]').click();
    assert.equal(await page.locator('#landscape .lz-node').count(), branches, 'Expand all shows everything again');

    // Goals filter the tree: picking one dims what lies outside it and shows the goal in the panel; picking it again clears it.
    const goal = page.locator('.lz-goals a[data-goal]').first();
    if (await goal.count()) {
      const key = await goal.getAttribute('data-goal');
      await goal.click();
      assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('goal')), key);
      assert.equal(await goal.getAttribute('aria-pressed'), 'true');
      assert.ok(await page.locator('#landscape .lz-node.mine').count() > 0, 'goal questions highlighted');
      assert.match(await page.locator('.lz-detail .lz-kind').first().textContent(), /Goal/);
      await goal.click();
      assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('goal')), null);
      await page.locator(`#landscape .lz-node[data-id="${id}"]`).click();
    }

    // Views share the same ids; each one says what its marks mean.
    for (const view of ['priorities', 'activity', 'evidence', 'opportunities', 'experiments', 'landscape']) {
      await page.locator(`.lz-views a[data-view="${view}"]`).click();
      assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('lens') || 'landscape'), view);
      assert.equal(await page.locator(`.lz-legend[data-view="${view}"]`).isVisible(), true);
      assert.equal(await page.locator(`#landscape .lz-node[data-id="${id}"]`).count(), 1, 'same branch in every view');
    }
    await page.locator('.lz-views a[data-view="activity"]').click();
    if (shots && name !== 'phone') await page.screenshot({path: `${shots}/map-activity-${name}.png`});

    // Search jumps to a branch; history goes back to the previous one.
    const target = await page.evaluate(() => JSON.parse(document.getElementById('lz-data').textContent).nodes.find(n => n.type === 'mission' || n.type === 'question'));
    if (target) {
      await page.locator('.lz-search input').fill(target.title.split(' ').slice(0, 3).join(' '));
      await page.locator('.lz-results button').first().click();
      await page.waitForURL(u => new URL(u).searchParams.get('focus') !== id);
      const found = await page.evaluate(() => new URL(location.href).searchParams.get('focus'));
      if (target.type === 'mission') assert.match(await page.locator('.lz-join').getAttribute('href'), /\?mission=/);
      await page.goBack();
      assert.notEqual(await page.evaluate(() => new URL(location.href).searchParams.get('focus')), found, 'back restores the previous branch');
    }
    if (phone) {
      const sheet = page.locator('.lz-detail');
      assert.equal(await sheet.evaluate(e => getComputedStyle(e).position), 'fixed', 'bottom detail sheet');
      await page.locator('.lz-sheet').click();
      assert.equal(await sheet.evaluate(e => e.classList.contains('open')), true);
      if (shots) await page.screenshot({path: `${shots}/map-phone-sheet.png`});
    }
    // Hypotheses are listed under the tree.
    assert.equal(await page.locator('#hypotheses').count(), 1);

    // The other views load in place: no full page load between tabs.
    let loads = 0;
    page.on('load', () => loads++);
    for (const [tab, selector] of [['Questions', '.kb-home'], ['Library', '.kb-directory'], ['Tree', '#landscape .lz-node']]) {
      if (phone && tab !== 'Tree') continue;
      await page.locator('.kb-nav a', {hasText: tab}).first().click();
      await page.waitForSelector(selector);
    }
    assert.equal(loads, 0, 'views switch without reloading');
    assert.deepEqual(errors, []);
    await page.close();
  }
  console.log('Landscape: whole tree, collapse controls, goals, drawer, views, keyboard, search, history and phone sheet passed.');
}

async function commons() {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}, deviceScaleFactor: 2});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto(new URL('/science?view=network', origin).href);
  await page.waitForSelector('#layers label');
  await page.waitForTimeout(600);
  console.log(await page.locator('.totals').textContent());
  const canvas = page.locator('canvas');
  for (const step of [20, 36]) {
    const report = await canvas.evaluate(async (c, delta) => {
      const box = c.getBoundingClientRect();
      const next = () => new Promise(resolve => requestAnimationFrame(resolve));
      const stamps = [];
      for (let i = 0; i < 60; i++) {
        stamps.push(await next());
        c.dispatchEvent(new WheelEvent('wheel', {
          clientX: box.left + box.width * .34, clientY: box.top + box.height * .32,
          deltaY: i < 30 ? -delta : delta, cancelable: true, bubbles: true,
        }));
      }
      stamps.push(await next());
      stamps.push(await next());
      const gaps = stamps.slice(1).map((t, i) => t - stamps[i]).sort((a, b) => a - b);
      return {delta, medianMs: gaps[30].toFixed(1), p95Ms: gaps[57].toFixed(1),
        overTwoFramesAt60Hz: gaps.filter(t => t > 33.5).length};
    }, step);
    console.log(report);
    await page.waitForTimeout(350);
    assert.ok(await canvas.evaluate(c => Math.abs(c.width - c.clientWidth * 2) <= 1));
  }
  await page.locator('#relations [data-filter="paper"]').click();
  assert.notEqual(await page.locator('#edges').textContent(), '0');
  await page.locator('#reset').click();
  await page.getByRole('searchbox').fill('C-000006-4');
  await page.locator('#matches a').first().click();
  await page.locator('#preview.pinned a').click();
  await page.waitForURL(/\/science\/C-000006-4/);
  assert.deepEqual(errors, []);
  await page.close();
  console.log('Commons: full resolution restored, filters and record navigation passed.');
}

try {
  if (mode !== 'commons') await landscape();
  if (mode !== 'landscape') await commons();
} finally {
  await browser.close();
}
