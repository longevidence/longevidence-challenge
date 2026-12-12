// Serve the actual landing assets under a simulated production origin. No network traffic leaves the browser.
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
const {chromium} = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
const origin = 'https://longevidence.org';
const events = [], errors = [];
try {
  const page = await browser.newPage({permissions: ['clipboard-read', 'clipboard-write'], reducedMotion: 'reduce'});
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (![origin, 'http://localhost:8767'].includes(url.origin)) {
      errors.push('Third-party request ' + url.origin);
      return route.abort();
    }
    if (url.pathname === '/challenge/api/visit') {
      events.push(request.postDataJSON());
      if (request.headers().origin !== origin) errors.push('Unexpected request origin');
      return route.fulfill({status: 202});
    }
    if (url.pathname === '/challenge/auth/github') return route.fulfill({body: 'GitHub'});
    const path = fileURLToPath(new URL('../dist' + url.pathname.replace(/\/$/, '/index.html'), import.meta.url));
    return route.fulfill({path, headers: {'Content-Security-Policy': "default-src 'self'; connect-src 'self'; img-src 'self' data:"}});
  });
  await page.goto(origin + '/challenge/?utm_source=demo&code=secret#secret', {referer: 'https://example.com/private'});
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
  await page.waitForURL('**/challenge/auth/github');
  await page.goto('http://localhost:8767/challenge/');
  await page.addInitScript(() => Object.defineProperty(navigator, 'globalPrivacyControl', {value: true}));
  await page.goto(origin + '/challenge/');
  assert.deepEqual(errors, []);
  assert.deepEqual(events.map(e => e.event), [
    '$pageview', 'join_clicked', 'prompt_copied', 'prompt_copied', 'prompt_copied', 'github_signup_clicked',
  ]);
  assert.equal(new Set(events.map(e => e.visit)).size, 1);
  assert.equal(events[0].utm_source, 'demo');
  assert.equal(events[0].referrer, 'example.com');
  assert.deepEqual(events.slice(1, 5).map(e => e.choice), ['hero', 'run', 'any', 'keep']);
  assert.doesNotMatch(JSON.stringify(events), /secret|private|curl|join\.txt/);
  console.log('Landing visit, attribution, clicks, clipboard success/failure, local preview and GPC passed.');
} finally {
  await browser.close();
}
