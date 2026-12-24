// Run by test_verse_page.py: node verse.mjs <address> <test> [folder for pictures]. The page has a real swarm behind it.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT || 'playwright');
const [, , base, name, pictures] = process.argv, browser = await chromium.launch();

const step = what => fetch(`${base}/test/${what}`, {method:'POST'}).then(r => assert.ok(r.ok, what));
async function open(path = '/#verse', size = {width:360, height:740}) {
  const page = await (await browser.newContext({viewport:size, reducedMotion:'reduce'})).newPage();
  page.setDefaultTimeout(8000); page.bad = [];
  page.on('pageerror', e => page.bad.push(e.stack));
  await page.goto(base + path); return page;
}
const see = (page, text) => page.getByText(text).first().waitFor();
const gone = (page, text) => page.getByText(text).first().waitFor({state:'hidden'});
const button = (page, label) => page.getByRole('button', {name:label, exact:typeof label === 'string'}).first();
async function fits(page, what) {
  const wide = await page.evaluate(() => [...document.querySelectorAll('.pane.on *, .screen.on *')].filter(e => e.checkVisibility() && !e.closest('pre') && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.outerHTML.slice(0, 120)));
  assert.deepEqual(wide, [], what + ' is wider than the screen');
  if (pictures) await page.screenshot({path:`${pictures}/${what}.png`, fullPage:true});
}
const badge = page => page.locator('#versetab').textContent();
/** The badge and the list say the same number. */
async function waiting(page, n) {
  await page.waitForFunction(n => document.querySelectorAll('#vneeds [data-need]').length === n, n);
  assert.equal(await badge(page), String(n)); assert.equal(await page.locator('#versetab').isVisible(), n > 0);
}

const tests = {
  async needs_you() {
    const page = await open(); await see(page, 'Do you have an invite from a friend'); await waiting(page, 0); await fits(page, 'first-visit');
    await button(page, 'I have an invite').click(); assert.equal(await page.evaluate(() => document.activeElement.id), 'vjoin');
    await button(page, 'Make an invite').click(); await see(page, 'it works once, for 7 days');
    await step('everything'); await waiting(page, 4); await fits(page, 'needs-you');
    const wide = await open('/#verse', {width:1200, height:900}); await waiting(wide, 4); await fits(wide, 'needs-you-wide'); await wide.close();
    assert.equal(await page.getByRole('region', {name:/^Needs you/}).getByRole('listitem').count(), 4);
    assert.equal(await page.getByText('Fix the typo').count(), 1, 'a result is in one place');
    assert.equal(await page.getByText('Look at my parser').count(), 1, 'a request is in one place');
    await page.getByText('See the changes').press('Enter'); await see(page, 'print(\'boat\')'); await fits(page, 'changes');
    await button(page, 'Yes, my swarm does it').press('Enter'); await waiting(page, 3);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'vneedsh', 'the keyboard goes to the list, not to the top of the page');
    await see(page, 'print(\'boat\')');                                 // what was open stays open
    await button(page, 'Apply to my repo').click(); await button(page, 'Apply').click(); await waiting(page, 2); await see(page, '✓ applied');
    await button(page, 'Decline').click(); await waiting(page, 1); await button(page, 'Decline').click(); await waiting(page, 0);
    await see(page, 'Nothing is waiting for you.'); assert.deepEqual(page.bad, []);
  },
};
try { await tests[name](); } catch (e) { console.error(e); process.exitCode = 1; }
await browser.close();
