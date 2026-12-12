// Read-only desktop and mobile checks of the public research journey.
import assert from 'node:assert/strict';
const {chromium} = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
const base=process.argv[2] || 'https://longevidence.org';
try {
  for(const [width,height] of [[1366,850],[390,844]]){
    const p=await browser.newPage({viewport:{width,height},isMobile:width<500,hasTouch:width<500});
    const errors=[];
    p.on('pageerror', e=>errors.push(e.message));
    async function check(path){
      const response=await p.goto(base+'/knowledge'+path);
      assert.equal(response.status(),200);
      await p.evaluate(()=>document.fonts.ready);
      assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth),width);
    }
    await check('');
    await p.getByRole('link',{name:/Walking speed and mortality/}).click();
    await p.waitForURL(/id=N-000306/);
    await p.locator('.kb-brief aside a').filter({hasText:'Test'}).click();
    await p.waitForURL(/id=N-001782/);
    assert.match(await p.locator('.kb-eyebrow').innerText(),/inconclusive/i);
    await check('?q=C1QB');
    assert.match(await p.locator('.kb-state').first().innerText(),/falsified/i);
    assert.ok((await p.locator('.kb-name').first().boundingBox()).y<height*.75);
    await check('?id=C-000020-1');
    assert.match(await p.locator('.kb-eyebrow').innerText(),/falsified/i);
    await check('?id=R-f6f6849bbbead240e12ea720');
    assert.equal(await p.locator('.kb-name').count(),3);
    await check('?id=N-001396');
    assert.equal(await p.locator('a[href*="/files/"]').count(),7);
    await check('?view=map');
    await p.waitForSelector('#layers label',{state:'attached'});
    const search=p.getByRole('searchbox');
    await search.fill('GSE11882');
    const first=p.locator('#matches a').first();
    await first.waitFor();
    assert.match(await first.getAttribute('href'),/focus=D-GSE11882/);
    await search.press('ArrowDown');
    await p.keyboard.press('Enter');
    await p.waitForSelector('#preview.pinned a:focus');
    await p.keyboard.press('Escape');
    assert.ok(await search.evaluate(n=>document.activeElement===n));
    await search.clear();
    if(width<500)await p.locator('#toggle').click();
    await p.locator('#linked').check();
    const count=await p.locator('#total').innerText();
    await p.locator('#to-list').click();
    await p.waitForURL(/linked=1/);
    await p.locator('.kb-nav').getByText('Map').click();
    await p.waitForSelector('#layers label',{state:'attached'});
    assert.equal(await p.locator('#total').innerText(),count);
    assert.ok(await p.locator('#linked').isChecked());
    assert.deepEqual(errors,[]);
    console.log(width,'question, test, outcome, legacy lookup, asset files, map focus and filters OK');
    await p.close();
  }
} finally { await browser.close(); }
