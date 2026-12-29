// OS-only browser client for a cold restart. Reuse the existing locked Playwright.
const {chromium, expect} = require('../../../new ui/node_modules/@playwright/test');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const [url, operation, directory] = process.argv.slice(2);
async function run() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(60000);
    const button = name => page.getByRole('button', {name, exact:true});
    const files = () => button('IMPORT / ADD').click();
    await page.goto(url);
    await files();
    const prior = operation === 'open' ? fs.readFileSync(directory + '/' + process.argv[5]) : null;
    if (prior) {
      await page.getByLabel('Project file').setInputFiles({
        name:'zero.szm-project.json', mimeType:'application/json', buffer:prior});
    } else {
      await button('Open example project').click();
    }
    await expect(page.getByRole('dialog')).toHaveCount(0, {timeout:60000});
    for (const n of ['CREATION MODULES','GEOMETRY','MESH','Imported Cube 10 mm']) await button(n).click();
    const input = page.locator('xpath=//span[normalize-space()="POS X"]/following-sibling::input');
    await expect(input).toHaveValue(prior ? '150.0' : '100.0');
    if (!prior) await input.fill('150');
    await files();
    const pending = page.waitForEvent('download');
    await button('Save project file').click();
    const raw = fs.readFileSync(await (await pending).path());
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
    assert(Math.abs(cube.position.x - 0.15) < 1e-8);
    assert(Math.abs(cube.size.x * 1000 - 10) < 1e-4);
    assert.equal(parts.find(p => p !== cube).size.x, 100);
    if (prior) assert.deepEqual(parts, geometry(prior));
    else {
      fs.writeFileSync(directory + '/.incoming', raw, {mode:0o644});
      fs.chmodSync(directory + '/.incoming', 0o644);
      fs.renameSync(directory + '/.incoming', directory + '/edited.json');
    }
    console.log(JSON.stringify({operation, parts}));
  } finally {
    await browser.close();
  }
}
run().catch(error => {console.error(error); process.exitCode = 1;});
