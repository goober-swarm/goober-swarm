// Run by test_phone_app.py: node browser.mjs <first build> <second build> [folder for pictures]. In Chromium, at 360 pixels.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import {ACTIONS, SampleSwarm} from '../../static/phone/sample.js';
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT || 'playwright');

const [, , one, two, pictures] = process.argv, STATIC = new URL('../../static/', import.meta.url).pathname;
const TYPES = {html:'text/html', js:'text/javascript', css:'text/css', png:'image/png', svg:'image/svg+xml', ico:'image/x-icon', avif:'image/avif', webp:'image/webp', webmanifest:'application/manifest+json'};
let build = one; const asked = [], posted = [];
const http = {agents:[{name:'Claude', auth_status:'READY'}], enabled:true, pending_runs:[{id:'r1', tid:'t1', ask:{agent:'Claude', cmd:'ls <x>', goal:'Fix #12', at:Date.now() / 1000, expires:Date.now() / 1000 + 900, yes:'It runs once.', no:'It doesn\'t happen.'}}], network:{on:true, asked:[{host:'pypi.example', ask:{host:'pypi.example', agent:'Claude', tid:'t1', at:Date.now() / 1000, what:'Not a site I know', yes:'Y', no:'N'}}]},
  tasks:[{id:'t1', goal:'Fix #12 <b>now</b>', status:'RUNNING', lead:'Claude', active:['Claude'], created_at:Date.now() / 1000}]};
const server = createServer(async (q, r) => {
  const path = new URL(q.url, 'http://x').pathname; asked.push(q.url);
  let body = ''; for await (const c of q) body += c;
  const json = d => r.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify(d));
  if (q.method === 'POST') { posted.push([path, q.headers['x-csrf-token'], JSON.parse(body)]); return json({task_id:'t1'}); }
  if (path === '/api/auth/session') return json({csrf_token:'C'});
  if (path === '/api/status') return json(http);
  if (path.endsWith('/messages')) return json({messages:q.url.endsWith('since=0') ? [{sender:'Claude', target:'USER', kind:'APPROVE', body:'r1|ls <x>', ts:1}] : []});
  const file = path === '/m' ? STATIC + 'mobile.html' : path.startsWith('/m/') ? STATIC + 'phone/' + path.slice(3) : path.startsWith('/brand/') ? STATIC + path.slice(1) : path.startsWith('/app/') ? build + '/' + (path.slice(5) || 'index.html') : null;
  try { r.writeHead(200, {'content-type':TYPES[(file).split('.').pop()]}).end(await readFile(file)); } catch (e) { r.writeHead(404).end(); }
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${server.address().port}`, TO = 'y'.repeat(52), SECRET = 'very-secret-1234567890';
const browser = await chromium.launch();

/** The CORVAX app and a swarm behind it. */
class World {
  constructor(o) { this.swarm = new SampleSwarm({reply:0, ...o}); this.grant = false; this.state = 'connected'; this.sockets = new Set(); this.hear = true; }
  plug(ws) {
    let line; const say = m => ws.send(JSON.stringify(m)); this.sockets.add(ws);
    ws.peer = state => { line?.gone(); line = null; say({t:'state', state}); if (state === 'connected') line = this.swarm.connect(d => { if (this.hear) say({t:'data', d}); }); };
    ws.yes = () => { this.grant = true; say({t:'grant', token:'TOKEN'}); say({t:'state', state:'connecting'}); ws.peer(this.state); };
    ws.onMessage(x => {
      const m = JSON.parse(x);
      if (m.t === 'hello') { this.hello = m; if (!/^[0-9a-f]{32}$/.test(m.ask)) return say({t:'bad'}); if (this.say) return say({t:this.say}); if (m.token === 'TOKEN' && this.grant) ws.peer(this.state); else say({t:'ask'}); }
      if (m.t === 'ping') say({t:'pong'});
      if (m.t === 'send') line?.got(m.d);
    });
    ws.onClose(() => { line?.gone(); this.sockets.delete(ws); });
  }
  all(f) { for (const s of this.sockets) f(s); }
}
async function open(world, {path = '/app/', saved, clock, ...o} = {}) {
  const context = await browser.newContext({viewport:{width:360, height:740}, userAgent:'Mozilla/5.0 (Linux; Android 16) Chrome/143 Mobile', ...o}), page = await context.newPage();
  page.setDefaultTimeout(8000); page.bad = [];
  page.on('console', m => { if (m.type() === 'error' && !/4799|ERR_INTERNET_DISCONNECTED/.test(m.text())) page.bad.push(m.text()); }); page.on('pageerror', e => page.bad.push(String(e)));
  if (world) await page.routeWebSocket('ws://127.0.0.1:4799/bridge', ws => world.plug(ws));
  if (saved) await page.addInitScript(s => { if (!localStorage['goober.device']) localStorage['goober.device'] = s; }, JSON.stringify(saved));
  if (clock) await page.clock.install();
  await page.goto(base + path); return page;
}
const FILM = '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';      // one second of ffmpeg's testsrc, 64x36
const TONE = 'T2dnUwACAAAAAAAAAACM4TllAAAAAGhXyIgBE09wdXNIZWFkAQE4AUAfAAAAAABPZ2dTAAAAAAAAAAAAAIzhOWUBAAAAPyGuHwE+T3B1c1RhZ3MNAAAATGF2ZjYwLjE2LjEwMAEAAAAdAAAAZW5jb2Rlcj1MYXZjNjAuMzEuMTAyIGxpYm9wdXNPZ2dTAAT4XgAAAAAAAIzhOWUCAAAAtXz2IRoQEhERDxEPEBUNExAOEQ8UEg4UDw0QDhYRDgiDEOHGGCi5b4tH4X8ifLAIpxpdipguX1mdQjFN4xCEhoAIoS8Q5F373AbP/itUS7z8wAihONB3MqpWvVyTFjKczpqACKE40HcyqlabmKwXCuUQCKFMwD3q5pyv/ezixQprFxkIoTjQdzKqXE564S22TLMIoN9IxurV1hkXQS55ioLgCJ/wcHcyqlxLrcAwOTd+gzYqnUwnCKEvEORd/D1kIVLM0gihONB3MqpeqMS0hFSR1dLtjoAIoTjQdzKqW/azzQnXuCEuCKEvEORd+9wGwxVbeFgIoTjQdzKqXE/B7JpKYbwZlAihONB3Mqpejplv7t35qwihONB3MqpcToxcX+oSB/f3RcvxCKE40Hcyql6P1ERRUxkBYWZACKEvEORd+9wECYOK9qkIoTjO/AZGOKbMqSW60xedfAzBQAihONB3MqpeUQhvyrEJUAihSANG1VJz2oR2z5wIoUzAPetxsVq7xgzNf/+gCKEvEOSj+GlLZgxo1uAIpDH8ME22zvGGmr5CFTJJrrjNGfugCKPJjvwGRkcyU1xX6zOMEkUIg/ikhaHLxuBKYfHMwA==';      // half a second of ffmpeg's sine
const PAIRED = {to:TO, token:'TOKEN', paired:true, swarm:'Sample swarm', name:'Phone'};
const see = (page, text) => page.getByText(text).first().waitFor();
const tap = (page, name) => page.getByRole('button', {name}).first().click();
async function fits(page, name) {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && ![...document.querySelectorAll('.screen.on, #gate:not([hidden]), #tasks, #log, #vbody')].some(e => e.offsetWidth && e.scrollWidth > e.clientWidth)), name + ' scrolls sideways');
  if (pictures) await page.screenshot({path:`${pictures}/${name}.png`});
}
async function done(page) { assert.deepEqual(page.bad, []); await page.context().close(); }

const tests = {
  async 'sample data: tasks and the Gooberverse'() {
    const page = await open(null); await see(page, 'Your swarm, on this device'); await fits(page, 'welcome');
    await tap(page, 'Try it with sample data'); await see(page, 'Claude asks you'); await fits(page, 'tasks');
    await see(page, 'docs.example.org'); assert.equal(await page.getByRole('button', {name:'Always…'}).count(), 0, 'only the owner allows for good');
    await tap(page, 'For an hour'); await see(page, 'docs.example.org may be reached'); await page.getByRole('group', {name:'docs.example.org'}).waitFor({state:'detached'});
    await see(page, 'python3 -m pytest'); await see(page, '15 min'); assert.equal(await page.locator('#sites .card').count(), 2, 'the command and the question');
    await tap(page, 'Answer'); await see(page, 'Should the theme follow'); await page.getByAltText('Picture from the swarm').waitFor(); await fits(page, 'task');
    await page.locator('#msg').fill('Follow the phone'); await tap(page, 'Send'); await see(page, 'Follow the phone'); await see(page, 'Thanks, I\'ll use that');
    await tap(page, '✕ Cancel'); await tap(page, 'Tap again to cancel'); await see(page, 'cancelled');
    await page.goBack(); await tap(page, /tests are slow/); await tap(page, 'Allow once'); await see(page, 'Decided');
    await page.locator('#n-verse').click(); await see(page, 'asks your swarm for help'); await fits(page, 'gooberverse');
    await tap(page, 'Yes, my swarm does it'); await see(page, 'Accepted: your swarm is on it');
    await tap(page, 'See the changes'); await see(page, '+    return f"Hello, {name}!"'); await fits(page, 'result'); await tap(page, 'Apply to my repository'); await see(page, 'Applied 2 files');
    await see(page, 'You applied the changes to your repo.'); await fits(page, 'help-in-conversation'); await page.locator('#n-verse').click();
    await tap(page, /Robin's swarm/); await tap(page, /test the parser/); await see(page, 'How do you keep the samples'); await fits(page, 'conversation');
    await page.locator('#vmsg').fill('Nice idea'); await page.locator('#vsend').click(); await see(page, 'Good point.');
    await page.goBack(); await see(page, 'Conversations'); await page.locator('#vmsg').fill('Release day'); await page.locator('#vsend').click(); await see(page, 'Nobody has said anything yet');
    await done(page);
  },
  async 'pairing by link: ask, code, allow; then it connects by itself'() {
    const w = new World({paired:false}); w.swarm.secrets.add(SECRET); asked.length = 0;
    const page = await open(w, {path:`/app/#pair=${TO}.${SECRET}`}); await see(page, 'Pair this device?'); await fits(page, 'pair');
    assert.equal(await page.evaluate(() => location.hash), '', 'the secret left the address bar');
    await tap(page, 'Pair'); await see(page, 'Allow this website in CORVAX'); await fits(page, 'ask'); assert.equal(w.hello.to, TO); assert.equal(w.hello.ap, 'goober-app/1');
    w.all(s => s.yes()); await see(page, '4821'); await fits(page, 'code'); w.swarm.allow(); await see(page, 'Claude asks you'); await fits(page, 'paired');
    await page.reload(); await see(page, 'Claude asks you');
    assert.ok(!asked.some(u => u.includes('secret') || u.includes(TO))); assert.ok(!(await page.evaluate(() => JSON.stringify(localStorage))).includes(SECRET));
    await done(page);
  },
  async 'every state says what it is'() {
    for (const [set, text, saved = PAIRED] of [
      [w => { w.say = 'refused'; }, 'CORVAX said no'], [w => { w.say = 'removed'; }, 'CORVAX doesn\'t allow this website'], [w => { w.say = 'busy'; }, 'CORVAX has another question'],
      [w => { w.say = 'bad'; }, 'CORVAX needs an update'], [w => { w.say = 'replaced'; }, 'Open in another window'], [w => { w.state = 'connecting'; }, 'Connecting to Sample swarm'],
      [w => { w.state = 'offline'; }, 'Sample swarm is offline'], [w => { w.state = 'refused'; }, 'doesn\'t let this device in'], [w => { w.swarm.paired = false; }, 'This device was removed'],
      [w => { w.swarm.version = 2; }, 'This app needs an update'], [w => { w.swarm.version = 0; }, 'Your swarm needs an update'],
      [w => { w.swarm.paired = false; }, 'This link doesn\'t work anymore', {to:TO, token:'TOKEN', secret:'old', until:Date.now(), name:'Phone'}],
    ]) { const w = new World(); w.grant = true; set(w); const page = await open(w, {saved}); await see(page, text); await fits(page, 'state'); await done(page); }
    const none = await open(null, {saved:PAIRED}); await see(none, 'CORVAX isn\'t running'); assert.equal(await none.getByRole('link', {name:'Open CORVAX'}).getAttribute('href'), 'corvax://open'); await done(none);
    const phone = await open(null, {userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0)'}); await see(phone, 'Not on iPhone'); await done(phone);
    const half = await open(null, {path:'/app/#pair=abc'}); await see(half, 'isn\'t complete'); await done(half);
  },
  async 'flight mode in the middle of an action: not delivered, then once'() {
    const w = new World(); w.grant = true; const page = await open(w, {saved:PAIRED, clock:true}); await tap(page, /recipe site/); await see(page, 'Should the theme');
    w.hear = false; await page.locator('#msg').fill('Use the phone setting'); await tap(page, 'Send'); await see(page, 'Sending…');
    w.all(s => s.peer('offline')); await page.clock.runFor(16000); await see(page, 'Not delivered'); await fits(page, 'not-delivered');
    await page.reload(); await see(page, 'Not delivered');                                    // it survives closing the app
    w.hear = true; w.all(s => s.peer('connected')); await tap(page, 'Try again'); await page.getByText('Not delivered').waitFor({state:'detached'});
    assert.equal(w.swarm.messages.t1.filter(m => m.body === 'Use the phone setting').length, 1); await done(page);
  },
  async 'pictures, videos and sound show by themselves, and play on when a message comes'() {
    const w = new World(), real = ACTIONS.image, asked = [], CUT = 1000, files = {webm:['video/webm', FILM], ogg:['audio/ogg', TONE], svg:['image/svg+xml', btoa('<svg xmlns="http://www.w3.org/2000/svg" width="77" height="77"><script>parent.ran = true</script><circle cx="38" cy="38" r="30"/></svg>')]}; w.grant = true;
    const show = (name, ...frames) => w.swarm.messages.t1.push({sender:'Claude', target:'USER', kind:'SHOT', ts:Date.now() / 1000, body:JSON.stringify({target:name, media:true, caption:'This is ' + name, frames:frames.map(src => ({src}))})});
    show('clip.webm', '/shots/t1/m1.webm', '/shots/t1/m1-sheet.webp'); show('tone.ogg', '/shots/t1/m2.ogg'); show('robot.svg', '/shots/t1/m3.svg'); show('long.webm', '/shots/t1/big.webm'); show('broken.webm', '/shots/t1/broken.webm');
    ACTIONS.image = (_, a) => {
      asked.push(a.src); const ext = a.src.split('.').pop(); if (!files[ext]) return real(_, a);
      const [type, b64] = files[ext], all = a.src.includes('broken') ? 'nonsense' : atob(b64);
      return {type, size:a.src.includes('big') && !w.small ? 23e6 : all.length, b64:btoa(all.slice(a.from, a.from + CUT))};      // in pieces
    };
    try {
      const page = await open(w, {saved:PAIRED}); await tap(page, /recipe site/); await see(page, 'This is clip.webm');
      await page.waitForFunction(() => document.querySelector('#log video')?.videoWidth === 64 && document.querySelector('#log audio')?.duration > 0.4 && document.querySelector('#log .shots img')?.naturalWidth);
      assert.ok(!asked.some(s => s.includes('sheet')), 'the video, without its sheet of frames');
      await see(page, 'can\'t show webm files'); await see(page, 'Show video · 23 MB'); assert.equal(asked.filter(s => s.includes('big')).length, 1);
      await page.waitForFunction(() => [...document.querySelectorAll('#log .shots img')].some(i => i.naturalWidth === 77)); assert.equal(await page.evaluate(() => window.ran), undefined);
      const n = asked.length;
      await page.evaluate(() => { const v = document.querySelector('#log video'); v.loop = true; v.muted = true; window.film = v; return v.play(); });
      await page.locator('#msg').fill('Nice film'); await tap(page, 'Send'); await see(page, 'Nice film'); await page.getByText('Sending…').waitFor({state:'detached'});
      assert.ok(await page.evaluate(() => film.isConnected && !film.paused), 'it plays on'); assert.equal(asked.length, n, 'nothing is fetched again');
      w.small = true; await tap(page, 'Show video · 23 MB'); await page.waitForFunction(() => document.querySelectorAll('#log video').length === 2);
      await fits(page, 'media'); await done(page);
    } finally { ACTIONS.image = real; }
  },
  async 'light, dark and still logos'() {
    for (const [colorScheme, reducedMotion, want] of [['light', 'no-preference', 'logo-light-animated-256.avif'], ['dark', 'no-preference', 'logo-dark-animated-256.avif'], ['light', 'reduce', 'logo-light.png'], ['dark', 'reduce', 'logo-dark.png']]) {
      const page = await open(null, {colorScheme, reducedMotion}); await page.waitForFunction(() => document.querySelector('.logo')?.naturalWidth); if (pictures) await page.screenshot({path:`${pictures}/logo-${colorScheme}.png`});
      assert.ok((await page.evaluate(() => document.querySelector('.logo').currentSrc)).endsWith(want)); await done(page);
    }
  },
  async 'opens offline, and picks up a new version'() {
    const page = await open(null); await page.evaluate(() => navigator.serviceWorker.ready); await page.waitForFunction(() => navigator.serviceWorker.controller);
    await page.waitForFunction(async () => (await caches.match(document.querySelector('.logo').currentSrc)));
    const kept = await page.evaluate(async () => (await Promise.all((await caches.keys()).map(async k => (await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)))).flat());
    assert.ok(kept.includes('/app/index.html') && kept.every(k => k.startsWith('/app/')));
    await page.context().setOffline(true); await page.reload(); await see(page, 'Your swarm, on this device'); await page.context().setOffline(false);
    build = two; await page.evaluate(async () => (await navigator.serviceWorker.getRegistration()).update()); await see(page, 'A new version is ready');
    await tap(page, 'Reload'); await page.waitForFunction(() => getComputedStyle(document.body).getPropertyValue('--two')); build = one; await done(page);
  },
  async 'the swarm\'s own /m uses the same screens over HTTP'() {
    const page = await open(null, {path:'/m'}); await see(page, '1 running · 1 Goobers ready'); await see(page, '1 to approve'); assert.equal(await page.locator('#n-verse').isVisible(), true);
    await page.locator('.tk .sub').first().click(); await see(page, 'ls <x>'); await tap(page, 'Allow once'); await page.locator('#msg').fill('hello'); await tap(page, 'Send');
    await page.getByText('Sending…').waitFor({state:'detached'}); await fits(page, 'm');
    assert.deepEqual(posted, [['/api/runs/r1', 'C', {decision:'allow', pattern:''}], ['/api/tasks/t1/message', 'C', {text:'hello'}]]); await done(page);
  },
};
for (const [name, f] of Object.entries(tests)) { try { await f(); console.log('ok', name); } catch (e) { console.error('FAILED', name, e); process.exitCode = 1; } }
await browser.close(); server.close(); server.closeAllConnections();
