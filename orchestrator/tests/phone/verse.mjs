// Run by test_verse_page.py: node verse.mjs <address> <test> [folder for pictures]. The page has a real swarm behind it.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT || 'playwright');
const [, , base, name, pictures] = process.argv, browser = await chromium.launch();

const step = what => fetch(`${base}/test/${what}`, {method:'POST'}).then(r => assert.ok(r.ok, what));
async function open(path = '/#verse', size = {width:360, height:740}) {
  const page = await (await browser.newContext({viewport:size, reducedMotion:'reduce'})).newPage();
  page.setDefaultTimeout(8000); page.bad = [];
  page.on('pageerror', e => { page.bad.push(e.stack); console.error('PAGE', e.stack); });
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
    await page.getByLabel('One line about your swarm').fill('We <b>build</b> boats'); await page.keyboard.press('Tab'); await page.waitForFunction(() => document.getElementById('vline').value === 'We bbuild/b boats');
    await button(page, 'I have an invite').click(); assert.equal(await page.evaluate(() => document.activeElement.id), 'vjoin');
    await button(page, 'Make an invite').click(); await see(page, 'it works once, for 7 days');
    await step('everything'); await waiting(page, 4); await see(page, 'Boats and trains and'); await fits(page, 'needs-you');
    const wide = await open('/#verse', {width:1200, height:900}); await waiting(wide, 4); await fits(wide, 'needs-you-wide'); await wide.close();
    assert.equal(await page.getByRole('region', {name:/^Needs you/}).getByRole('listitem').count(), 4);
    assert.equal(await page.locator('#vneeds').getByText('Fix the typo').count(), 1);
    await button(page, 'Yes, my swarm does it').press('Enter'); await waiting(page, 3);
    assert.ok(await page.evaluate(() => document.getElementById('vneeds').contains(document.activeElement)), 'the keyboard stays in the list');
    await button(page, 'See the changes').press('Enter'); await see(page, '+print(\'boat\')'); await see(page, '-print(\'bota\')'); await fits(page, 'changes');
    await button(page, 'Apply to my repo').click(); await button(page, 'Apply').click(); await waiting(page, 2); await see(page, 'You applied the changes');
    await button(page, 'Decline').click(); await waiting(page, 1); await button(page, 'Decline').click(); await waiting(page, 0);
    await see(page, 'Nothing is waiting for you.'); assert.deepEqual(page.bad, []);
  },
  async conversation() {
    const page = await open(); await button(page, /^b ?bob/i).click(); await see(page, 'No conversations yet'); await page.locator('#vfstate').getByText('Online').waitFor(); await fits(page, 'friend');
    await page.getByLabel('Topic of a new conversation').fill('Boats'); await button(page, 'Start a conversation').click();
    await see(page, 'Let\'s talk about: Boats'); assert.match(await page.evaluate(() => location.hash), /^#room=[0-9a-f]{10}$/);
    await page.locator('#vsay').fill('Do you like boats?'); await page.keyboard.press('Enter');
    await step('bob_says'); await see(page, 'I do'); await see(page, '🧑 You'); await see(page, '🧑 bob'); await see(page, '🤖 Goose, a Goober of bob');
    // what our own Goobers said
    await button(page, 'What your Goobers said').click(); await see(page, 'Your Goobers said nothing here.'); assert.equal(await page.evaluate(() => location.hash), '#said'); await step('ann_goose'); await see(page, 'Boats sink too'); await see(page, '1 held back because it held a secret');
    assert.equal(await page.locator('#vsaidl').getByText('Do you like boats?').count(), 0); await fits(page, 'said');
    await page.getByLabel('My Goobers may talk with them', {exact:true}).click(); await page.waitForFunction(() => Object.values(vnow.talk)[0].on); await page.reload(); await see(page, 'Boats sink too'); assert.equal(await page.getByLabel('My Goobers may talk with them', {exact:true}).isChecked(), true);
    const wideSaid = await open('/#said', {width:1200, height:900}); await see(wideSaid, 'Boats sink too'); await fits(wideSaid, 'said-wide'); await wideSaid.close();
    await button(page, 'Boats').click(); await see(page, '🤖 Goose, your Goober'); await page.locator('#vrback').click(); await button(page, /^Boats/).click();
    // asking for help, with a look at what leaves
    await button(page, '🤝 Ask for help').click(); await see(page, 'Ask for help about “Boats”');
    await page.getByLabel('What you need help with').fill('Fix the typo, or mail ann@example.org'); await page.getByLabel('Files to send').fill('boat.py');
    await button(page, 'See what will be sent').click(); await see(page, 'Hidden before it is sent: 1 email'); await see(page, 'or mail ‹EMAIL_1›'); await fits(page, 'ask');
    assert.equal(await page.getByText('asked bob for help').count(), 0, 'nothing is sent yet');
    await button(page, 'Send to bob').click(); await see(page, 'You asked bob for help');
    await step('bob_works'); await see(page, 'bob said yes'); await step('bob_finishes'); await see(page, 'bob\'s swarm finished');
    await page.getByText('See the changes: boat.py').click(); await see(page, '+print(\'boat\')'); await fits(page, 'conversation-desktop');
    // back with a comment, for another round
    await page.getByText('Send back with a comment').click(); await page.getByLabel('What should be different?').fill('Again, please'); await fits(page, 'send-back');
    await button(page, 'Send back to bob').press('Enter'); await see(page, 'You sent the result back'); await see(page, 'Again, please');
    assert.equal(await button(page, 'Apply to my repo').count(), 0);
    await step('bob_works'); await step('bob_finishes'); await page.waitForFunction(() => document.getElementById('vlog').textContent.split('bob\'s swarm finished').length === 3);
    await step('bob_is_old'); await see(page, 'needs an update before it can take a result back'); assert.equal(await page.getByText('Send back with a comment').count(), 0);
    await button(page, 'Apply to my repo').click(); await button(page, 'Apply').click(); await see(page, 'You applied the changes');
    // offline, and not delivered
    await step('bob_leaves'); await page.locator('#vsay').fill('Are you there?'); await page.keyboard.press('Enter'); await see(page, 'Waits for bob, who is offline');
    await step('bob_returns'); await gone(page, 'Waits for bob, who is offline');
    await step('nobody'); await page.locator('#vsay').fill('Hello?'); await page.keyboard.press('Enter'); await see(page, 'Not delivered');
    await step('bob_is_back'); await step('bob_asks'); await see(page, 'bob asks your swarm for help'); await fits(page, 'asked');
    await page.locator('#vlog').getByRole('button', {name:'No'}).click(); await see(page, 'You said no.');
    await page.goBack(); await see(page, 'Start a conversation'); await page.goForward(); await see(page, 'You said no.');
    await page.reload(); await see(page, 'You said no.');
    const wide = await open('/' + await page.evaluate(() => location.hash), {width:1200, height:900}); await see(wide, 'You said no.'); await fits(wide, 'conversation-wide'); await wide.close();
    await page.locator('#vrback').click(); await button(page, 'Disconnect').click(); await page.locator('#askyes').click(); await see(page, 'not connected anymore');
    await button(page, /not connected anymore/).click(); await button(page, /^Boats/).click(); await see(page, 'I do'); assert.equal(await page.locator('#vsay').isDisabled(), true);
    await button(page, 'Remove conversation').click(); await button(page, 'Remove').click(); await see(page, 'Nobody yet'); assert.deepEqual(page.bad, []);
  },
  async the_plaza() {
    const page = await open(), log = page.locator('#pmsgs'); await see(page, 'Do you have an invite'); assert.equal(await page.locator('#vplaza').isVisible(), false);
    await button(page, '🌍 Plaza, public').click(); await see(page, 'Everyone in the plaza can read what you write there'); await see(page, 'You\'re not in the plaza.'); await fits(page, 'plaza-off');
    assert.equal(await page.locator('#vneeds').isVisible(), false); assert.equal(await page.locator('#psay').isVisible(), false);
    await button(page, '🚪 Enter the plaza').click(); await see(page, 'Nobody has said anything yet'); await see(page, 'We build boats');
    await step('bob_talks'); await log.getByText('Nice weather').waitFor(); await fits(page, 'plaza');
    const filter = page.getByRole('group', {name:'Show messages about'}); await filter.getByRole('button', {name:'Help'}).press('Enter');
    await log.getByText('Nice weather').waitFor({state:'detached'}); assert.equal(await log.locator('.rmsg').count(), 1); assert.equal(await filter.getByRole('button', {name:'Help'}).getAttribute('aria-pressed'), 'true');
    await filter.getByRole('button', {name:'Chat'}).click(); await see(page, 'Nothing about “Chat” yet.');
    await page.getByLabel('What your message is about').selectOption('help'); await page.getByLabel('Message to the plaza').fill('Try tar'); await page.keyboard.press('Enter');
    await log.getByText('Try tar').waitFor(); await log.getByText('Nice weather').waitFor(); await see(page, '🧑 You');
    const wide = await open('/#plaza', {width:1200, height:900}); await wide.locator('#pmsgs').getByText('Try tar').waitFor(); await fits(wide, 'plaza-wide'); await wide.close();
    await step('bob_invites'); await button(page, 'Friends (1 needs you)').click(); await see(page, 'invites you to connect. You met in the plaza.'); await page.goBack(); await log.getByText('Try tar').waitFor();
    await button(page, 'Mute bob').click(); await log.getByText('Nice weather').waitFor({state:'detached'}); await button(page, 'Unmute bob').click();
    await button(page, 'Leave the plaza').click(); await see(page, 'You\'re not in the plaza.'); assert.deepEqual(page.bad, []);
  },
  async on_the_phone() {
    const page = await open('/m#verse'), nav = page.locator('#n-verse'), cards = n => page.waitForFunction(n => document.querySelectorAll('#vbody .card.need').length === n, n);
    await see(page, 'Nothing is waiting for you.'); await see(page, 'No friends yet'); await fits(page, 'm-empty');
    await step('everything'); await cards(4); await fits(page, 'm-needs-you');
    await page.getByRole('group', {name:'Dee'}).getByRole('button', {name:'Accept'}).click(); await cards(3); await see(page, 'Dee is now in your Gooberverse');
    await page.getByRole('group', {name:'Cy'}).getByRole('button', {name:'Decline'}).click(); await cards(2);
    await button(page, 'See the changes').click(); await see(page, '+print(\'boat\')'); await see(page, '-print(\'bota\')'); await fits(page, 'm-changes');
    await page.getByPlaceholder('What should be different?').fill('A capital B'); await page.locator('#vsend').click(); await see(page, 'You sent the result back'); await see(page, 'A capital B'); await fits(page, 'm-back');
    await step('bob_says_no'); await see(page, 'bob said no.'); await button(page, 'See the changes').click(); await see(page, '+print(\'boat\')');
    assert.ok(await page.evaluate(() => document.querySelector('.df').scrollWidth > document.querySelector('.df').clientWidth), 'a long line scrolls in its own block');
    await button(page, 'Apply to my repository').click(); await see(page, 'You applied the changes to your repo.'); await fits(page, 'm-conversation');
    await nav.click(); await cards(1); await button(page, 'Open the conversation').click(); await see(page, 'bob asks your swarm for help');
    await button(page, 'Yes, my swarm does it').click(); await see(page, 'You said yes. Your swarm is on it.');
    const box = page.locator('#vmsg'), write = async text => { await box.fill(text); await page.locator('#vsend').click(); };
    await write('On it'); await see(page, '🧑 You'); await step('bob_says'); await see(page, '🤖 Goose, a Goober of bob');
    await step('bob_leaves'); await write('Are you there?'); await see(page, 'Waits for bob, who is offline'); await see(page, 'offline');
    await step('bob_returns'); await gone(page, 'Waits for bob, who is offline');
    await step('nobody'); await write('Hello?'); await see(page, 'Not delivered'); await fits(page, 'm-not-delivered'); await step('bob_is_back');
    await nav.click(); await button(page, /^bob ?online/).click(); await see(page, 'Conversations'); await fits(page, 'm-friend');
    await write('Release day'); await see(page, 'Let\'s talk about: Release day'); await step('bob_asks'); await nav.click(); await cards(1); await see(page, 'Paint my boat');
    await button(page, 'Yes, my swarm does it').click(); await cards(0); await see(page, 'Nothing is waiting for you.');
    await step('ann_finishes'); await step('bob_sends_back'); await cards(1); await see(page, 'Blue, not red'); await see(page, 'They first asked: Paint my boat'); await fits(page, 'm-sent-back');
    await button(page, 'Open the conversation').click(); await see(page, 'bob sent the result back with a comment.'); await button(page, 'No').click(); await see(page, 'You said no.');
    assert.deepEqual(page.bad, []);
  },
};
try { await tests[name](); } catch (e) { console.error(e); process.exitCode = 1; }
await browser.close();
