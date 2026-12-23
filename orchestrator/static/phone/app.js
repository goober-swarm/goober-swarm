// The installable phone app: pairing, the connection's status, and updates. The screens are in screens.js.
import {start, clear, toast} from './screens.js';
import {Device} from './device.js';
import {Bridge} from './corvax.js';
import {Loop, SampleSwarm} from './sample.js';

const KEY = 'goober.device', AP = 'goober-app/1', $ = id => document.getElementById(id);
const PAIR = /#pair=([a-z0-9]{52})\.([\w-]{16,64})\s*$/;
// Remove this note when a released swarm has Settings → Paired devices (#289, #290).
const SOON = 'Swarms can\'t pair devices yet: that part is still being built. Until then, try the app with sample data.';
const APK = 'https://github.com/sloev/CORVAX/releases/download/android/corvax.apk';
const android = /Android/.test(navigator.userAgent), apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.platform) && navigator.maxTouchPoints > 1);

let saved = {}; try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) {}
const save = () => localStorage.setItem(KEY, JSON.stringify(saved));
const sampling = sessionStorage.getItem('goober.sample') === '1';
let device = null, link = null, shown = false, install = null, found = false, about = false, phase = '', info;

// ---------- small pieces of page ----------
function el(tag, props = {}, ...kids) { const e = Object.assign(document.createElement(tag), props); e.append(...kids.filter(k => k)); return e; }
const button = (text, onclick, go) => el('button', {className:'pill' + (go ? ' go' : ''), type:'button', textContent:text, onclick});
const openCorvax = go => android ? el('a', {className:'pill' + (go ? ' go' : ''), href:'corvax://open', textContent:'Open CORVAX'}) : null;
/** The animated logo, light or dark with the page, and the still one for people who asked for less motion. */
function logo(className = 'logo', size = 112) {
  const still = '(prefers-reduced-motion: reduce)', dark = '(prefers-color-scheme: dark)', source = (srcset, media, type = '') => el('source', {srcset, media, type});
  return el('picture', {}, source('logo-dark.png', `${still} and ${dark}`), source('logo-light.png', still),
    source('logo-dark-animated-256.avif', dark, 'image/avif'), source('logo-dark-animated-256.webp', dark, 'image/webp'), source('logo-light-animated-256.avif', '', 'image/avif'),
    el('img', {className, src:'logo-light-animated-256.webp', alt:'', width:size, height:size}));
}
let gateKey = '';
function gate(key, title, ...kids) {
  document.body.classList.add('gated'); $('gate').hidden = false; $('bar').hidden = true;
  if (key === gateKey) return; gateKey = key; stopScan();
  const h = el('h1', {textContent:title, tabIndex:-1});
  $('gate').replaceChildren(el('div', {}, logo(), h, ...kids));
  h.focus();
}
function ungate() { gateKey = ''; stopScan(); document.body.classList.remove('gated'); $('gate').hidden = true; }
const p = (text, className = '') => el('p', {textContent:text, className});
const row = (...kids) => el('div', {className:'btns'}, ...kids);

// ---------- what the connection is doing, in words ----------
const swarm = () => saved.swarm || 'your swarm';
const again = () => { link.stop(); link.start(); };
/** phase → [title, explanation, action] */
function words() {
  const startIt = android ? '' : ' Start it from your apps menu.';
  switch (phase) {
    case 'opening': return ['Looking for CORVAX…', 'If the browser asks whether this site may reach apps on this device, choose Allow.'];
    case 'blocked': return ['The browser blocks CORVAX', 'Tap the icon beside the address, open the site\'s permissions, and allow access to apps on this device. In the installed app: hold its icon, then App info → Permissions or Site settings.', button('Try again', again)];
    case 'absent': return ['CORVAX isn\'t running', 'This app reaches your swarm through the CORVAX app on this device.' + startIt, openCorvax(true)];
    case 'ask': return ['Allow this website in CORVAX', 'CORVAX asks if this website may reach your swarm. Say yes there, then come back.', openCorvax(true)];
    case 'refused': return ['CORVAX said no', 'You can ask again after a minute.', button('Ask again', again)];
    case 'removed': return ['CORVAX doesn\'t allow this website anymore', 'It was removed in the CORVAX app.', button('Ask again', again)];
    case 'busy': return ['CORVAX has another question for you', 'Answer that first. This app tries again by itself.', openCorvax(true)];
    case 'old': return ['CORVAX needs an update', 'The CORVAX app on this device is too old for this app.', openCorvax(true)];
    case 'replaced': return ['Open in another window', 'Only one window can be connected at a time.', button('Use it here', again)];
    case 'connecting': case 'greeting': return [`Connecting to ${swarm()}…`, 'This can take some seconds the first time.'];
    case 'offline': return [`${saved.paired ? swarm() : 'Your swarm'} is offline`, 'It doesn\'t answer. This app keeps trying.'];
    case 'closed': return saved.paired ? [`${swarm()} doesn't let this device in`, 'It may have been removed there.', button('Pair again', forget)] : ['Your swarm didn\'t accept the link', 'Make a new link in your swarm.', button('Start over', forget)];
    case 'waiting': return ['Check the code', 'Your swarm shows the same code. If it does, click Allow there.'];
    case 'denied': return ['Your swarm said no', 'Somebody chose Refuse.', button('Start over', forget)];
    case 'expired': return ['This link doesn\'t work anymore', 'A link works once, and for 10 minutes. Make a new one in your swarm.', button('Start over', forget)];
    case 'unknown': return ['This device was removed', `${swarm()} doesn't know this device anymore.`, button('Pair again', forget)];
    case 'update': return info === 'app' ? ['This app needs an update', 'Your swarm is newer than this app.', button('Update', () => location.reload())] : ['Your swarm needs an update', 'This app is newer than your swarm.'];
  }
  return ['', ''];
}
function draw() {
  if (about) return drawAbout();
  if (!device) return welcome();
  if (sampling) { ungate(); return bar('Sample data. Nothing here is real.', button('Stop', leaveSample)); }
  if (saved.paired) {
    if (!shown) { shown = true; start(device, {logo:logo('emptylogo', 200).outerHTML, keepOutbox:true, history:true, onabout:openAbout}); }
    ungate();
    if (phase === 'online') { $('bar').hidden = true; return; }
    const [title, , action] = words();
    return bar(title, action);
  }
  const [title, text, action] = words();
  gate(phase + info, title, phase === 'waiting' ? el('div', {className:'code', textContent:info, ariaLabel:'Code ' + [...info].join(' ')}) : null, p(text), row(action, button('Cancel', forget)));
}
function bar(text, action) { if (action) action.classList.remove('go'); $('bar').replaceChildren(el('span', {textContent:text}), ...(action ? [action] : [])); $('bar').hidden = false; }

// ---------- pairing ----------
function welcome() {
  if (apple) return gate('apple', 'Not on iPhone or iPad yet',
    p('Safari doesn\'t let a website reach another app on the device, and there is no CORVAX app for iPhone. Your swarm\'s own phone view still works there, through Tailscale.'), row(button('Try it with sample data', sample)));
  const input = el('input', {placeholder:'https://goober-swarm.github.io/app/#pair=…', autocomplete:'off', spellcheck:false});
  const use = () => { if (!take(input.value)) toastOr('That isn\'t a pairing link.'); };
  const err = p('', 'flag'); err.setAttribute('role', 'alert'); const toastOr = t => { err.textContent = t; };
  const video = el('video', {hidden:true, muted:true, playsInline:true, ariaLabel:'Camera'});
  const scan = 'BarcodeDetector' in window ? button('Scan the QR code', () => scanWith(video, toastOr), true) : null;
  gate('welcome' + found + !!install, 'Your swarm, on this device',
    p('See your tasks, answer your Goobers and talk with friends in the Gooberverse, wherever you are.'),
    p(SOON, 'note'), row(button('Try it with sample data', sample, true), install && button('Install the app', askInstall)),
    el('ol', {},
      el('li', {className:found ? 'ok' : ''}, el('b', {textContent:found ? 'CORVAX is running' : 'Get the CORVAX app'}), p('It finds your swarm and keeps the connection private.', 'dim'),
        found ? null : android ? row(el('a', {className:'pill', href:APK, textContent:'Download for Android'}), openCorvax()) : p('It is out for Android. The one for Linux is on its way.', 'dim')),
      el('li', {}, el('b', {textContent:'Make a pairing link'}), p('In your swarm\'s web app: Settings → Paired devices → Pair a device.', 'dim')),
      el('li', {}, el('b', {textContent:'Open it here'}), p('Scan the code with your camera, or paste the link.', 'dim'), scan, video, el('label', {textContent:'Pairing link'}, input), err, button('Continue', use))));
}
/** A pairing link, from the address, the camera or the clipboard. Shows who and what, and asks for a name. */
function take(text) {
  const m = PAIR.exec(text); if (!m) return false;
  const name = el('input', {value:saved.name || (android ? 'Android phone' : /Linux/.test(navigator.platform) ? 'Linux computer' : 'My device'), maxLength:40});
  about = true;                                    // hold the page until the person has decided
  gate('take' + m[2], 'Pair this device?', p('It can use your tasks and the Gooberverse. It can\'t see settings, keys or logins.'),
    saved.paired ? p(`This replaces ${swarm()} on this device.`, 'note') : null,
    el('label', {textContent:'Name of this device, shown in your swarm'}, name),
    row(button('Pair', () => {
      about = false; link?.stop(); if (shown) clear();
      saved = {to:m[1], secret:m[2], until:Date.now() + 600000, name:name.value.trim().slice(0, 40) || 'My device'}; save();
      sessionStorage.removeItem('goober.sample'); location.reload();
    }, true), button('Cancel', () => { about = false; draw(); })));
  return true;
}
function forget() { device?.stop(); localStorage.removeItem(KEY); if (shown) clear(); location.reload(); }
function sample() { sessionStorage.setItem('goober.sample', '1'); location.reload(); }
function leaveSample() { sessionStorage.removeItem('goober.sample'); location.replace('./'); }

let stream = null;
function stopScan() { stream?.getTracks().forEach(t => t.stop()); stream = null; }
async function scanWith(video, say) {
  try {
    const reader = new BarcodeDetector({formats:['qr_code']});
    const mine = stream = await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}});
    video.srcObject = mine; video.hidden = false; await video.play();
    say('');
    while (stream === mine) {
      for (const c of await reader.detect(video)) if (take(c.rawValue)) return; else say('That code isn\'t a pairing link.');
      await new Promise(r => setTimeout(r, 200));
    }
  } catch (e) { stopScan(); video.hidden = true; say('The camera didn\'t start. Paste the link instead.'); }
}

// ---------- this device ----------
function openAbout() { about = true; drawAbout(); }
function drawAbout() {
  if (gateKey.startsWith('take')) return;
  let sure = false;
  const drop = button('Forget this swarm', () => { if (sure) return forget(); sure = true; drop.textContent = 'Tap again to forget it'; });
  gate('about', 'This device', p(sampling ? 'You are looking at sample data.' : `Paired with ${swarm()} as “${saved.name}”.`),
    p('It can use tasks and the Gooberverse, and nothing else. To rename or remove it, open Settings → Paired devices in your swarm.', 'dim'),
    row(button('Close', () => { about = false; draw(); }, true), install && button('Install the app', askInstall), sampling ? button('Stop the sample', leaveSample) : drop),
    p('Version ' + document.querySelector('meta[name=version]').content, 'dim'));
}
async function askInstall() { const e = install; install = null; await e?.prompt(); gateKey = ''; draw(); }
addEventListener('beforeinstallprompt', e => { e.preventDefault(); install = e; if (!device) draw(); });

// ---------- the connection ----------
async function permission() {
  for (const name of ['loopback-network', 'local-network-access']) try { return (await navigator.permissions.query({name})).state; } catch (e) {}
  return 'unknown';
}
async function onphase(s, i) {
  phase = s; info = i; draw();
  if (s === 'absent' && await permission() === 'denied' && phase === 'absent') { phase = 'blocked'; draw(); }
}
/** Is CORVAX there? Asked only when the browser has already said yes, so that nobody gets a question out of the blue. */
async function look() {
  if (await permission() !== 'granted') return;
  const w = new WebSocket('ws://127.0.0.1:4799/bridge'); w.onopen = () => { w.close(); found = true; if (!device) draw(); };
}
function wake() { if (!document.hidden && device && !sampling) link.wake(); }

function run() {
  const address = location.href;
  if (location.hash.startsWith('#pair=')) history.replaceState(null, '', location.pathname);      // out of the address bar and the history
  if (!saved.paired && saved.until < Date.now() - 300000) { saved = {}; localStorage.removeItem(KEY); }
  if (sampling) { link = new Loop(new SampleSwarm()); saved = {paired:true, swarm:'Sample swarm', name:'This device'}; }
  else if (saved.to) link = new Bridge({saved, save, ap:AP, page:location.origin + location.pathname});
  if (link) {
    device = new Device(link, {saved, save:sampling ? () => {} : save}); device.onphase = onphase;
    if (sampling) { shown = true; start(device, {logo:logo('emptylogo', 200).outerHTML, history:true, onabout:openAbout}); }
  } else look();
  draw();
  device?.start();
  if (PAIR.test(address)) take(address); else if (address.includes('#pair=')) toastLater('That pairing link isn\'t complete. Copy all of it.');
  document.addEventListener('visibilitychange', wake); addEventListener('online', wake); addEventListener('pageshow', e => { if (e.persisted) wake(); });
  setInterval(wake, 20000);
  addEventListener('hashchange', () => {
    if (!location.hash.startsWith('#pair=')) return;
    const a = location.href; history.replaceState(null, '', location.pathname); if (!take(a)) toastLater('That pairing link isn\'t complete. Copy all of it.');
  });
}
function toastLater(text) { if (shown) toast(text); else $('gate').querySelector('[role=alert]')?.append(text); }

// ---------- updates ----------
function updates() {
  if (!('serviceWorker' in navigator) || document.querySelector('meta[name=version]').content === 'dev') return;
  const had = !!navigator.serviceWorker.controller; let asked = Date.now();
  navigator.serviceWorker.addEventListener('controllerchange', () => { if (had) $('update').hidden = false; });
  navigator.serviceWorker.register('./sw.js', {updateViaCache:'none'}).then(r => document.addEventListener('visibilitychange', () => {
    if (!document.hidden && Date.now() - asked > 3600000) { asked = Date.now(); r.update().catch(() => {}); }
  }), () => {});
  navigator.serviceWorker.ready.then(async r => {
    const img = document.querySelector('.logo'); if (!img) return;
    if (!img.complete) await new Promise(f => { img.onload = img.onerror = f; });
    if (img.currentSrc) r.active.postMessage(img.currentSrc.split('/').pop());
  });
  $('reload').onclick = () => location.reload();
}
run(); updates();
