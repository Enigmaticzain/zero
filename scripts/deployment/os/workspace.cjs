// OS-only browser client for a cold restart. Reuse the existing locked Playwright.
const {chromium, expect} = require('../../../new ui/node_modules/@playwright/test');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const [url, operation, argument, target] = process.argv.slice(2);
async function run() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(60000);
    const button = name => page.getByRole('button', {name, exact:true});
    const files = () => button('IMPORT / ADD').click();
    await page.goto(url);
    await files();
    // Guide exports go through the same File dialog as the cube, in a clean
    // profile each time. The host passes only its synthetic test bytes on stdin.
    const guide = operation === 'guide';
    const prior = operation === 'save' ? null : fs.readFileSync(0);
    const edit = operation === 'edit';
    const verify = operation === 'verify';
    if (prior) {
      await page.getByLabel('Project file').setInputFiles({
        name:'zero.szm-project.json', mimeType:'application/json', buffer:prior});
    } else {
      await button('Open example project').click();
    }
    await expect(page.getByRole('dialog')).toHaveCount(0, {timeout:60000});
    const selected = guide ? 'Adjustable stop' : 'Imported Cube 10 mm';
    for (const n of ['CREATION MODULES','GEOMETRY','MESH',selected]) await button(n).click();
    const input = page.locator('xpath=//span[normalize-space()="POS X"]/following-sibling::input');
    const before = guide ? Number(argument) : verify ? 175 : prior ? 150 : 100;
    const after = guide ? Number(target) : edit || verify ? 175 : 150;
    await expect(input).toHaveValue(before.toFixed(1));
    if (before !== after) await input.fill(String(after));
    await expect.poll(async () => Number(await input.inputValue())).toBe(after);
    const capture = guide && before !== after ? await page.screenshot({type:'png'}) : null;
    await files();
    const pending = page.waitForEvent('download');
    await button('Save project file').click();
    const raw = fs.readFileSync(await (await pending).path());
    if (guide) {
      assert(raw.length < 1024 ** 2 && (!capture || capture.length <= 4 * 1024 ** 2));
      console.log(JSON.stringify({raw:raw.toString('base64'), png:capture?.toString('base64')}));
      return;
    }
    function geometry(bytes) {
      const doc = JSON.parse(bytes);
      assert.equal(doc.version, 1);
      assert.equal(doc.bodyParts.length, 2);
      return doc.bodyParts.map(({id, name, size, lengthUnit, position}) =>
        ({id, name, size, lengthUnit, position}));
    }
    const parts = geometry(raw);
    const cube = parts.find(p => p.name === 'Imported Cube 10 mm');
    assert.equal(cube.lengthUnit, 'm');
    assert(Math.abs(cube.position.x - after / 1000) < 1e-8);
    assert(Math.abs(cube.size.x * 1000 - 10) < 1e-4);
    assert.equal(parts.find(p => p !== cube).size.x, 100);
    if (prior) {
      const expected = geometry(prior);
      if (edit) expected.find(p => p.id === cube.id).position.x = 0.175;
      assert.deepEqual(parts, expected);
    }
    const result = {operation, parts};
    if (!prior || edit) result.raw = raw.toString('base64');
    console.log(JSON.stringify(result));
  } finally {
    await browser.close();
  }
}
run().catch(error => {console.error(error); process.exitCode = 1;});
