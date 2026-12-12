// Serve the actual landing assets under a simulated production origin. No network traffic leaves the browser.
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
const {chromium} = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
const origin = 'https://longevidence.org';
const events = [], errors = [];
try {
  const page = await browser.newPage({permissions: ['clipboard-read', 'clipboard-write'], reducedMotion: 'reduce'});
  await page.context().addCookies([{name: 'lc_user', value: 'secret', url: origin}]);
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (![origin, 'http://localhost:8767'].includes(url.origin)) {
      errors.push('Third-party request ' + url.origin);
      return route.abort();
    }
    if (url.pathname === '/challenge/api/visit') {
      if (await request.headerValue('cookie')) errors.push('Cookie sent to campaign endpoint');
      events.push(request.postDataJSON());
      if (request.headers().origin !== origin) errors.push('Unexpected request origin');
      return route.fulfill({status: 202});
    }
    if (url.pathname === '/challenge/auth/github') return route.fulfill({body: 'GitHub'});
    const path = fileURLToPath(new URL('../dist' + url.pathname.replace(/\/$/, '/index.html'), import.meta.url));
    return route.fulfill({path, headers: {'Content-Security-Policy': "default-src 'self'; connect-src 'self'; img-src 'self' data:"}});
  });
  for (const [code, source] of [['x', 'x'], ['i', 'instagram'], ['t', 'telegram'], ['t12', 'telegram']]) {
    const sent = page.waitForResponse(origin + '/challenge/api/visit');
    await page.goto(origin + '/challenge/?s=' + code, {referer: 'https://other.example/'});
    await sent;
    assert.equal(page.url(), origin + '/challenge/');
    const expected = {utm_source: source};
    if (code === 't12') expected.utm_content = code;
    assert.deepEqual(events.pop(), {event: '$pageview', ...expected});
    assert.equal(await page.locator('.gh-btn').getAttribute('href'),
      '/challenge/auth/github?' + new URLSearchParams(expected));
  }
  const tags = 'utm_source=telegram&utm_medium=social&utm_campaign=launch&utm_content=group-a';
  await page.goto(origin + '/challenge/?' + tags + '&code=secret&fbclid=secret#secret', {referer: 'https://t.co/private'});
  assert.equal(page.url(), origin + '/challenge/?code=secret#secret');
  const header = page.locator('.top');
  const commons = header.getByRole('link', {name:'Commons', exact:true});
  assert.equal(await commons.getAttribute('href'), '/knowledge');
  assert.equal(await header.locator('nav a[href^="/challenge/account"]').count(), 0);
  assert.equal(await header.locator('.join-btn').getAttribute('href'), '#join');
  assert.equal(await page.locator('.skip-signup a').getAttribute('href'), '/challenge/account?' + tags);
  assert.ok(await page.locator('.commons-preview svg').isVisible());
  assert.equal(await page.locator('.commons-preview').getAttribute('href'), '/knowledge');
  assert.equal(await page.evaluate(() => performance.getEntriesByType('resource').some(r => r.name.includes('commons-map.'))), false);
  await page.locator('.hero .cta').click();
  for (const mode of ['run', 'any', 'keep']) {
    await page.locator('[data-mode=' + mode + ']').click();
    await page.locator('#copy-prompt').click();
    await page.locator('#copy-prompt.copied').waitFor();
  }
  await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {value: null}));
  await page.locator('#copy-prompt').click();
  assert.match(await page.locator('#copy-status').textContent(), /manually/);
  await page.locator('.gh-btn').click();
  await page.waitForURL(origin + '/challenge/auth/github?' + tags);
  for (const [referrer, source] of [
    ['https://t.co/private', 'x'], ['https://l.instagram.com/private', 'instagram'],
    ['https://web.telegram.org/private', 'telegram'], ['https://notx.com/private', 'other'], [undefined, 'direct'],
  ]) {
    const sent = page.waitForResponse(origin + '/challenge/api/visit');
    await page.goto(origin + '/challenge/', {referer: referrer});
    await sent;
    assert.deepEqual(events.pop(), {event: '$pageview', utm_source: source});
  }
  await page.context().addCookies([{name:'lc_in', value:'1', url:origin}]);
  await page.setViewportSize({width:390,height:844});
  await page.goto('http://localhost:8767/challenge/');
  await page.addInitScript(() => Object.defineProperty(navigator, 'globalPrivacyControl', {value: true}));
  await page.goto(origin + '/challenge/?s=i#join');
  assert.equal(page.url(), origin + '/challenge/#join');
  assert.ok(await commons.isVisible());
  assert.equal(await header.locator('.join-btn').textContent(), 'Your account');
  assert.equal(await header.locator('.join-btn').getAttribute('href'), '/challenge/account');
  assert.deepEqual(errors, []);
  assert.deepEqual(events.map(e => e.event), [
    '$pageview', 'join_clicked', 'prompt_copied', 'prompt_copied', 'prompt_copied', 'github_signup_clicked',
  ]);
  for (const {event, choice, ...props} of events) {
    assert.deepEqual(props, Object.fromEntries(new URLSearchParams(tags)));
  }
  assert.deepEqual(events.slice(1, 5).map(e => e.choice), ['hero', 'run', 'any', 'keep']);
  assert.doesNotMatch(JSON.stringify(events), /secret|private|curl|join\.txt/);
  assert.equal(await page.locator('.gh-btn').getAttribute('href'), '/challenge/auth/github');
  console.log('Campaign links, cookie omission, referrers, clicks, copy success/failure, local preview and GPC passed.');
} finally {
  await browser.close();
}
