// Run against the public graph, or pass a different Commons origin as argv[2].
// Frame timings depend on the machine. Compare runs at the same viewport and graph size.
import assert from 'node:assert/strict';
const {chromium} = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}, deviceScaleFactor: 2});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto(new URL('/knowledge?view=map', process.argv[2] || 'https://longevidence.org').href);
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
  await page.waitForURL(/id=C-000006-4/);
  assert.deepEqual(errors, []);
  console.log('Full resolution restored, filters and record navigation passed.');
} finally {
  await browser.close();
}
