// The phone screens: Tasks, one task's conversation, and the Gooberverse.
//
// Used twice: by /m (mobile.html, over HTTP) and by the installable app (index.html, through the CORVAX app).
// The screens never fetch anything themselves. They get a connection:
//   can            what it offers: {attach, always, view, full, control, verse, about}. Screens hide the rest
//   onstate        set by the screens; the connection calls it with the whole state (see "state" below)
//   do(a, args, id)   carry out an action → its answer. Rejects with an Error; `lost` on it means: not delivered,
//                     and the same id may be sent again without the action running twice
//   messages(tid, since) → a task's messages newer than `since`
//   thread(id, most) → the last `most` entries of a conversation: {n, entries, more?}, see Verse.thread in link.py
//   image(src, {onpart, most}) → an address for an <img>, <video> or <audio>       result(req) → {summary, changes, deleted}
//   attach(tid, file, text)   only with can.attach
// state: {enabled, ready?, names?, tasks: [oldest … newest], runs: [{id, tid, agent, cmd, at, expires?, …}], sites?: [{host, at, expires?, agent?, tid?, what, suggest?, …}], verse?}
//
// No inline scripts, handlers or styles: the app's content policy forbids them.

const HTML = `
<section class="screen" id="s-chat" aria-labelledby="ctitle">
  <div class="top">
    <button class="round" data-do="back" title="All tasks" aria-label="All tasks">←</button>
    <div class="ttl"><div class="ic" id="cic">🐝</div><div class="tx"><b id="ctitle">New task</b><small id="csub">The swarm</small></div></div>
    <button class="round" id="chatter" aria-label="Show or hide the Goobers' conversation" data-do="chatter" title="Show or hide the Goobers' own conversation">💬</button>
  </div>
  <div class="ctl" id="ctl" hidden></div>
  <div class="logbox">
    <div id="log"></div>
    <button id="newpill" data-do="bottom">↓ New messages</button>
  </div>
  <div class="composer">
    <input type="file" id="img" hidden>
    <button class="round" id="clip" data-do="pick" title="Attach an image or a text file" aria-label="Attach an image or a text file">＋</button>
    <textarea id="msg" rows="1" aria-label="Message" placeholder="Ask the swarm"></textarea>
    <button class="round send" id="send" data-do="send" title="Send" aria-label="Send">↑</button>
  </div>
</section>
<section class="screen" id="s-tasks" aria-label="Tasks">
  <div class="top">
    <div class="ttl"><div class="tx"><b>Tasks</b><small id="swarmline">…</small></div></div>
    <a class="round" id="full" href="/" title="Full web app" aria-label="Full web app">🖥</a>
    <button class="round" id="about" data-do="about" title="This device" aria-label="This device">⚙</button>
    <button class="round" data-do="open" title="New task" aria-label="New task">✎</button>
  </div>
  <div class="chips" id="filters"></div>
  <div id="sites"></div>
  <div id="tasks"></div>
</section>
<section class="screen" id="s-verse" aria-labelledby="vtitle">
  <div class="top">
    <button class="round" id="vback" data-do="back" title="Back" aria-label="Back">←</button>
    <div class="ttl"><div class="tx"><b id="vtitle">Gooberverse</b><small id="vsub"></small></div></div>
  </div>
  <div id="vbody"></div>
  <div class="composer" id="vcomposer">
    <textarea id="vmsg" rows="1" aria-label="Message"></textarea>
    <button class="round send" id="vsend" data-do="vsend" title="Send" aria-label="Send">↑</button>
  </div>
</section>
<nav aria-label="Main">
  <button id="n-chat" data-do="go" data-a="chat" title="Conversation" aria-label="Conversation">💬</button>
  <button id="n-tasks" data-do="go" data-a="tasks" title="Tasks" aria-label="Tasks">☰<span class="cnt" id="ncnt" hidden></span></button>
  <button id="n-verse" data-do="go" data-a="verse" title="Gooberverse" aria-label="Gooberverse">🌌<span class="cnt" id="vcnt" hidden></span></button>
</nav>
<div id="toast" role="status" aria-live="polite"></div>
<div id="lightbox" data-do="unzoom" role="dialog" aria-label="Picture"><img id="lbimg" alt="The picture, larger"></div>`;

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const escA = s => esc(s).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
export const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, '0')).join('');
export function toast(msg) { const t = $('toast'); t.textContent = msg; t.style.display = 'block'; clearTimeout(t._h); t._h = setTimeout(() => t.style.display = 'none', 3500); }
/** The colours that depend on data are set here and not in the HTML, where the content policy would drop them. */
function paint(box) {
  for (const e of box.querySelectorAll('[data-edge]')) e.style.borderLeftColor = e.dataset.edge;
  for (const e of box.querySelectorAll('[data-bg]')) e.style.background = e.dataset.bg;
}

// ---------- Goober faces (same drawing as the full app, so a Goober looks the same in both) ----------
const FIXED = {USER:'#5b9bf8', MCP_CLIENT:'#5b9bf8', ORCHESTRATOR:'#8b949e', TEAM:'#d29922', ALL:'#8b949e'};
const hashOf = s => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
let agentNames = [];   // the swarm's roster, when the connection gives it: spreads the colours
function colorOf(n) {
  if (FIXED[n]) return FIXED[n];
  const i = agentNames.indexOf(n), h = i >= 0 ? (i * 137.508 + 20) % 360 : hashOf(n) % 360;
  return `hsl(${Math.round(h)},75%,64%)`;
}
const avCache = {};
function avatar(n) {
  n = String(n || '');
  if (avCache[n] && avCache[n].c === colorOf(n)) return avCache[n].u;
  const c = colorOf(n), r = hashOf(n), b = k => (r >> k) & 3;
  let svg;
  if (n === 'USER' || n === 'MCP_CLIENT') svg = `<circle cx="32" cy="24" r="12" fill="${c}"/><path d="M10 60c2-14 12-20 22-20s20 6 22 20z" fill="${c}"/>`;
  else if (FIXED[n]) svg = `<rect x="14" y="18" width="36" height="30" rx="8" fill="${c}"/><circle cx="25" cy="33" r="5" fill="#0d1117"/><circle cx="39" cy="33" r="5" fill="#0d1117"/><path d="M32 18v-8" stroke="${c}" stroke-width="3"/><circle cx="32" cy="9" r="3" fill="${c}"/>`;
  else {
    const eyes = [[32], [24, 40], [20, 32, 44], [26, 38]][b(0)], ey = 30 + b(2) * 2, big = b(4) === 0 ? 7 : 5.5;
    const body = [`<ellipse cx="32" cy="38" rx="24" ry="21" fill="${c}"/>`,
                  `<path d="M8 58c0-30 10-46 24-46s24 16 24 46z" fill="${c}"/>`,
                  `<rect x="9" y="16" width="46" height="42" rx="16" fill="${c}"/>`,
                  `<path d="M32 10c14 0 24 12 24 26 0 16-10 24-24 24S8 52 8 36c0-14 10-26 24-26z" fill="${c}"/>`][b(6)];
    const top = [`<path d="M24 16l-4-10M40 16l4-10" stroke="${c}" stroke-width="3"/><circle cx="20" cy="6" r="3" fill="${c}"/><circle cx="44" cy="6" r="3" fill="${c}"/>`,
                 `<path d="M14 22l-6-12 14 6zM50 22l6-12-14 6z" fill="${c}"/>`, '',
                 `<path d="M22 14q10-12 20 0" stroke="${c}" stroke-width="4" fill="none"/>`][b(8)];
    const mouth = [`<path d="M24 48q8 7 16 0" stroke="#0d1117" stroke-width="2.5" fill="none"/>`,
                   `<ellipse cx="32" cy="49" rx="5" ry="4" fill="#0d1117"/>`,
                   `<path d="M23 48h18" stroke="#0d1117" stroke-width="2.5"/><path d="M28 48v4h4v-4" fill="#fff"/>`,
                   `<path d="M24 50q4-5 8 0t8 0" stroke="#0d1117" stroke-width="2.5" fill="none"/>`][b(10)];
    const look = (b(12) - 1.5) * 1.2;
    svg = top + body + eyes.map(x => `<circle cx="${x}" cy="${ey}" r="${big}" fill="#fff"/><circle cx="${x + look}" cy="${ey + 1}" r="${big * .45}" fill="#0d1117"/>`).join('') + mouth;
  }
  const u = 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">${svg}</svg>`);
  avCache[n] = {c, u};
  return u;
}
const face = n => `<img src="${avatar(n)}" alt="">`;


// ---------- linkify (#265: URLs and issue refs become real links) ----------
// LINKIFY:BEGIN
(function () {
  const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const SELF_REPO = 'goober-swarm/goober-swarm';
  function repoOf(repo) {
    const r = String(repo || '').trim();
    const m = r.match(/^([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)$/);
    return m ? m[1] : SELF_REPO;
  }
  function issueUrl(repo, num) { return 'https://github.com/' + repoOf(repo) + '/issues/' + String(num); }
  function linkify(escaped, repo) {
    const src = String(escaped ?? '');
    const parts = src.split(/(<(?:code|pre)\b[\s\S]*?<\/(?:code|pre)>)/gi);
    return parts.map((part, i) => {
      if (i % 2) return part;
      let out = part.replace(/https?:\/\/[^\s<"'`]+/g, (raw) => {
        let url = raw, trail = '';
        while (url.length > 1 && /[.,;:!?)\]]$/.test(url)) { trail = url.slice(-1) + trail; url = url.slice(0, -1); }
        if (!/^https?:\/\//i.test(url)) return raw;
        const safeHref = url.replace(/"/g, '&quot;');
        return `<a href="${safeHref}" target="_blank" rel="noopener noreferrer">${url}</a>${trail}`;
      });
      out = out.replace(/(^|[^A-Za-z0-9_\/=])((?:PR\s+#|issue\s+#|#)(\d+))\b/gi, (m, before, whole, num) => {
        const href = issueUrl(repo, num).replace(/"/g, '&quot;');
        return `${before}<a href="${href}" target="_blank" rel="noopener noreferrer">${whole}</a>`;
      });
      return out;
    }).join('');
  }
  function linkifyPlain(text, repo) { return linkify(esc(text), repo); }
  globalThis.SwarmLinkify = {esc, linkify, linkifyPlain, issueUrl, repoOf, SELF_REPO};
})();
// LINKIFY:END

// ---------- tiny markdown: fenced code, inline code, bold ----------
let currentTaskRepo = (globalThis.SwarmLinkify || {}).SELF_REPO || 'goober-swarm/goober-swarm';
function taskRepo(t) {
  if (!t) return (globalThis.SwarmLinkify || {}).SELF_REPO || 'goober-swarm/goober-swarm';
  const r = t.repo || t.target_repo || (t.meta && (t.meta.repo || t.meta.target_repo)) || '';
  if (r && globalThis.SwarmLinkify) return globalThis.SwarmLinkify.repoOf(r);
  return r || ((globalThis.SwarmLinkify || {}).SELF_REPO || 'goober-swarm/goober-swarm');
}
function md(text, repo) {
  const r = repo || currentTaskRepo;
  return String(text).split(/```[\w-]*\n?/).map((p, i) => {
    if (i % 2) return `<pre><code>${esc(p.replace(/\n$/, ''))}</code></pre>`;
    let h = esc(p).replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
    return (globalThis.SwarmLinkify ? globalThis.SwarmLinkify.linkify(h, r) : h);
  }).join('');
}
const long = (text, n) => text.length > n
  ? `${md(text.slice(0, n))}<details><summary>Show more</summary>${md(text.slice(n))}</details>` : md(text);
const ago = ts => { const s = Date.now() / 1000 - ts; return s < 60 ? 'now' : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`; };
const firstLine = s => String(s || '').split('\n')[0];

// ---------- state ----------
let conn = null, opts = {};
let last = null, sel = null, screen = 'tasks', filter = 'active', stick = true, logKey = '';
let view = {k:'home', id:''};                                  // where in the Gooberverse
let chatter = localStorage.getItem('goober.chatter') === '1';   // show the Goobers' own conversation
let thread = {tid:null, msgs:[], since:0, busy:false}, room = {id:null};
let results = {};                                               // help requests of ours: what came back, once opened

// What you wrote and the swarm hasn't confirmed. Kept on the device until it is delivered or you drop it.
const OUTBOX = 'goober.outbox';
let outbox = [];
const saveOutbox = () => { if (opts.keepOutbox) localStorage.setItem(OUTBOX, JSON.stringify(outbox)); };

function setChatter(on) {
  chatter = on; localStorage.setItem('goober.chatter', on ? '1' : '0');
  $('chatter').classList.toggle('on', on);
  $('chatter').setAttribute('aria-pressed', on);
  $('chatter').title = on ? 'Hide the Goobers\' conversation' : 'Show the Goobers\' conversation';
  logKey = ''; renderChat(); if (on) toBottom();
}

/** Every place has an address after the #, so that the phone's back button works in the installed app. */
function show(hash, push = opts.history) {
  if (hash !== location.hash) history[push ? 'pushState' : 'replaceState'](null, '', hash);
  const [, k, id = ''] = hash.match(/^#(\w+)(?:=(.*))?$/) || [, 'tasks'];
  const verse = ['verse', 'friend', 'room', 'result'].includes(k) && conn.can.verse;
  screen = verse ? 'verse' : k === 'chat' || k === 'task' ? 'chat' : 'tasks';
  if (k === 'task' && sel !== id) { sel = id; thread = {tid:id, msgs:[], since:0, busy:false}; }
  if (k === 'result') delete results[id];                       // what applying would change depends on what is there now
  if (verse) { keepDraft(); view = {k: k === 'verse' ? 'home' : k, id}; $('vmsg').value = drafts[k + id] || ''; vkey = ''; grow($('vmsg'), 'vsend'); }
  for (const s of ['chat', 'tasks', 'verse']) {
    $('s-' + s).classList.toggle('on', s === screen); $('n-' + s).classList.toggle('on', s === screen);
    if (s === screen) $('n-' + s).setAttribute('aria-current', 'page'); else $('n-' + s).removeAttribute('aria-current');
  }
  logKey = ''; cancelling = false; render(); loadOpen();
  if (screen === 'chat') toBottom();
}
const drafts = {}, keepDraft = () => { drafts[(view.k === 'home' ? 'verse' : view.k) + view.id] = $('vmsg').value; };
function go(s) { show(s === 'chat' ? (sel ? '#task=' + sel : '#chat') : '#' + s); }
function openTask(tid) { if (tid) return show('#task=' + tid); sel = null; show('#chat'); $('msg').focus(); }
function back() {
  if (screen === 'chat') return go('tasks');
  const v = last?.verse, r = view.k === 'room' && v?.rooms.find(x => x.id === view.id), q = view.k === 'result' && v?.asks.find(x => x.req === view.id);
  show(q?.room ? '#room=' + q.room : r && v.friends.some(f => f.id === r.friend) ? '#friend=' + r.friend : '#verse');
}
function loadOpen() {
  if (screen === 'chat' && sel) loadThread();
  if (screen === 'verse' && view.k === 'room') loadRoom();
  if (screen === 'verse' && view.k === 'result' && !results[view.id]) loadResult(view.id);
}

// ---------- which messages are milestones ----------
// Simple view = you and the swarm. A message shows when it is from you, is meant for you (a result, a question,
// a command to approve, a screenshot, a failure), or marks progress on a part of the work. The rest is the Goobers
// talking among themselves: hidden unless the 💬 toggle is on.
const FAIL = ['BLOCKED', 'FAILED', 'STALLED', 'ERROR', 'MAX_STEPS'];
// Tool-activity events (the "📖 read … / 🔎 search …" lines). Issue #147: fold a run of
// these into one collapsible "thinking now" block instead of one line per event.
const ACT = ['WRITE', 'READ', 'GIT', 'REROUTE', 'SYSTEM', 'TALENT', 'FETCH', 'KNOW', 'SEARCH', 'DIFF', 'RUN', 'BID'];
function kindOf(m, t) {
  const me = m.sender === 'USER' || m.sender === 'MCP_CLIENT', k = m.kind;
  if (me) return k === 'RUN' ? 'line' : (k === 'SUBTASK' ? 'ms' : 'me');
  if (k === 'ASK' || k === 'APPROVE') return 'sw';
  if (k === 'CHAT' && t && t.kind === 'chat') return 'sw';       // a Goober conversation IS the content
  if (m.target === 'USER') {
    if (['DONE', 'REPLY', 'SHOT', 'CHAT', ...FAIL].includes(k)) return 'sw';
    return 'ms';                                                  // paused, resumed, restarted…
  }
  if (k === 'DELEGATE') return 'ms';                              // a part of the work starts
  if (k === 'DONE' || FAIL.includes(k)) return t && m.target === t.lead ? 'ms' : '';   // a part finishes
  return '';                                                      // chatter
}

// Pictures, videos and sound show by themselves when they come near the screen. A large one waits for a tap. Each keeps its
// element, so that a video goes on playing when the conversation is drawn again.
const VIDEO = /\.(mp4|webm|mov)$/i, SOUND = /\.(mp3|wav|ogg|opus|m4a|aac|flac)$/i, BY_ITSELF = 10e6;
const shown = new Map(), loading = new Set();
let queue = Promise.resolve(), watcher;
const pic = src => `<span class="pic" data-media="${escA(src)}">Loading…</span>`;
const spot = src => [...document.querySelectorAll('[data-media]')].find(e => e.dataset.media === src);
function put(src, el) { el.dataset.media = src; shown.set(src, el); spot(src)?.replaceWith(el); if (stick) toBottom(); }
function button(src, text) {
  const b = document.createElement('button'); b.className = 'pic'; b.dataset.do = 'picture'; b.dataset.a = src; b.textContent = text; return b;
}
function mediaElement(src, url) {
  const video = VIDEO.test(src), el = document.createElement(video ? 'video' : SOUND.test(src) ? 'audio' : 'img');
  if (el.tagName === 'IMG') { el.alt = 'Picture from the swarm'; el.dataset.do = 'zoom'; el.src = url; }
  else { el.controls = true; el.playsInline = true; el.preload = 'metadata'; el.src = video ? url + '#t=0.001' : url; }   // the time makes phones draw the first frame
  for (const e of ['load', 'loadedmetadata']) el.addEventListener(e, () => { if (stick) toBottom(); }, {once:true});
  el.addEventListener('error', () => {
    const p = document.createElement('span'); p.className = 'pic'; p.textContent = `This browser can't show ${src.split('.').pop()} files like this one.`; put(src, p);
  }, {once:true});
  return el;
}
/** One at a time, so that they don't hold up the messages. */
function load(src, most = BY_ITSELF) {
  if (loading.has(src)) return;
  loading.add(src);
  queue = queue.then(async () => {
    try { put(src, mediaElement(src, await conn.image(src, {most, onpart: part => { const e = spot(src); if (e) e.textContent = `Loading… ${Math.round(part * 100)}%`; }}))); }
    catch (e) {
      put(src, button(src, e.size ? `${VIDEO.test(src) ? '▶ Show video' : SOUND.test(src) ? '▶ Show sound' : '🖼 Show picture'} · ${Math.round(e.size / 1e6)} MB` : 'Didn\'t load. Try again'));
      if (e.lost) shown.delete(src);       // no connection: the next time it is drawn it tries by itself
    }
    loading.delete(src);
  });
}
function showMedia(box, playing) {
  watcher ||= new IntersectionObserver(all => { for (const x of all) if (x.isIntersecting) { watcher.unobserve(x.target); load(x.target.dataset.media); } }, {root:box, rootMargin:'600px 0px'});
  watcher.disconnect();
  for (const e of box.querySelectorAll('[data-media]')) {
    const have = shown.get(e.dataset.media);
    if (have) { e.replaceWith(have); if (playing.includes(have)) have.play().catch(() => {}); } else watcher.observe(e);
  }
}
function swarmBubble(m, t) {
  const k = m.kind, lead = m.sender;
  const cls = k === 'ASK' ? 'ask' : FAIL.includes(k) ? 'bad' : k === 'DONE' ? 'ok' : '';
  const label = {ASK:'asks you', DONE:'finished', APPROVE:'wants to run a command', SHOT:'shows you'}[k] || (FAIL.includes(k) ? k.toLowerCase() : '');
  const hd = `<div class="hd">${face(lead)}<span>${lead === 'ORCHESTRATOR' ? 'The swarm' : esc(lead)}${label ? ' · ' + label : ''}</span></div>`;
  if (k === 'APPROVE') {
    const [rid, ...rest] = m.body.split('|'), cmd = rest.join('|');
    const run = last && last.runs.find(r => r.id === rid), open = !!run;
    return `<div class="b sw ask">${hd}<pre><code>${esc(cmd)}</code></pre>${open
      ? `${rows([['The judge', run.fishy], ['Yes', run.yes], ['No', run.no]])}${ring(run.at, run.expires)}<div class="btns"><button class="pill go" data-do="act" data-a="run.allow" data-b="${escA(rid)}">Allow once</button><button class="pill no" data-do="act" data-a="run.deny" data-b="${escA(rid)}">Deny</button></div>`
      : '<div class="hd">Decided</div>'}</div>`;
  }
  if (k === 'SHOT') {
    let s; try { s = JSON.parse(m.body); } catch (e) { s = {target:m.body, frames:[]}; }
    const all = s.frames || [], fr = all.some(f => VIDEO.test(f.src)) ? all.filter(f => VIDEO.test(f.src)) : all;   // the video, without its sheet of frames
    return `<div class="b ${m.sender === 'USER' ? 'me' : 'sw'}">${m.sender === 'USER' ? '' : hd}${s.caption ? md(s.caption) : `<p>${esc(s.target || '')}</p>`}
      <div class="shots">${fr.map(f => pic(f.src)).join('')}</div></div>`;
  }
  return `<div class="b sw ${cls}">${hd}${long(m.body, 1200)}</div>`;
}
function milestone(m) {
  const k = m.kind;
  let txt = firstLine(m.body);
  if (k === 'DELEGATE') txt = `${m.target} took on ${txt.replace(/^(s\d+): /, '$1 · ')}`;
  else if (k === 'DONE') txt = `✓ ${m.sender} finished a part: ${txt}`;
  else if (FAIL.includes(k)) txt = `✗ ${m.sender} is stuck: ${txt}`;
  else if (k === 'SUBTASK') txt = `You added a part: ${txt}`;
  const n = k === 'DELEGATE' ? m.target : m.sender;
  return `<div class="ms">${face(n)}<span>${esc(txt)}</span></div>`;
}
function chatterLine(m) {
  const sys = ACT.includes(m.kind);
  const to = m.target && m.target !== 'USER' ? ` → ${esc(m.target)}` : '';
  return `<div class="g ${sys ? 'line' : ''}" data-edge="${escA(colorOf(m.sender))}"><div class="hd">${face(m.sender)}<b>${esc(m.sender)}</b>${to} · ${esc(m.kind.toLowerCase())}</div>${
    sys ? `<p>${esc(firstLine(m.body))}</p>` : long(m.body, 500)}</div>`;
}
// "What I'm doing right now" for a run of activity events: built only from the existing
// event fields (kind, sender, target, body) so no new backend shape is needed.
function thinkingSummary(group) {
  const last = group[group.length - 1];
  const who = last.sender === 'ORCHESTRATOR' ? 'The swarm' : last.sender;
  const verb = {WRITE:'writing', READ:'reading', GIT:'running git', REROUTE:'rerouting', SYSTEM:'system',
                TALENT:'picking talents', FETCH:'fetching', KNOW:'looking it up', SEARCH:'searching', DIFF:'checking the diff',
                RUN:'running', BID:'bidding'}[last.kind] || last.kind.toLowerCase();
  const count = {}, order = [];
  for (const m of group) { if (!count[m.kind]) order.push(m.kind); count[m.kind] = (count[m.kind] || 0) + 1; }
  const tally = order.slice(0, 3).map(k => `${count[k]} ${k.toLowerCase()}`).join(', ');
  return `<b>${esc(who)}</b> · thinking: ${esc(verb)} ${esc(firstLine(last.body))}`
    + `<span class="hd">· ${group.length} action${group.length > 1 ? 's' : ''}${order.length ? ': ' + esc(tally) : ''}</span>`;
}
// Collapsed by default: the summary stays visible, full activity detail is inside.
function thinkingGroup(group) {
  if (!group.length) return '';
  return `<details class="g thinking"><summary>${thinkingSummary(group)}</summary>${group.map(chatterLine).join('')}</details>`;
}

const unsent = where => outbox.filter(o => o.where === where).map(o => `<div class="b me unsent">${long(o.text, 1500)}
  <div class="hd" role="status">${o.state === 'sending' ? 'Sending…' : `<span class="flag">${o.state === 'lost' ? 'Not delivered' : 'Refused: ' + esc(o.why)}</span>`}</div>
  ${o.state === 'sending' ? '' : `<div class="btns"><button class="pill go" data-do="retry" data-a="${o.id}">Try again</button><button class="pill" data-do="drop" data-a="${o.id}">Delete</button></div>`}</div>`).join('');

let cancelling = false;
function renderChat() {
  if (!last) {
    $('ctitle').textContent = sel ? 'Task' : 'New task'; $('csub').textContent = 'Not connected yet'; $('ctl').hidden = true;
    $('log').innerHTML = unsent(sel ? 'task:' + sel : 'new') || `<div class="empty">Nothing to show until the swarm answers.</div>`;
    return;
  }
  const t = sel && last.tasks.find(x => x.id === sel);
  currentTaskRepo = taskRepo(t);
  $('ctitle').textContent = t ? firstLine(t.goal) : sel ? 'Task' : 'New task';
  const act = t ? (t.active || []) : [];
  $('csub').textContent = !sel ? 'Tell the swarm what to do'
    : !t ? 'Not on the swarm\'s list anymore'
    : t.asking ? `${t.asking.agent} is waiting for your answer`
    : t.status === 'RUNNING' ? (act.length ? `${act.join(', ')} working` : 'Working') + (!last.enabled ? ' · swarm is off' : '')
    : t.status.toLowerCase();
  $('cic').innerHTML = t && t.lead ? face(t.lead) : '🐝';
  $('msg').placeholder = !t ? 'Ask the swarm' : t.asking ? `Answer ${t.asking.agent}` : t.status === 'RUNNING' ? 'Reply to the swarm' : 'Follow up (reopens the task)';
  $('chatter').classList.toggle('on', chatter);
  const live = conn.can.control && t && ['RUNNING', 'PAUSED'].includes(t.status);
  $('ctl').hidden = !live;
  const ctl = !live ? '' : `<button class="chip" data-do="act" data-a="${t.status === 'RUNNING' ? 'task.pause' : 'task.resume'}" data-b="${escA(t.id)}">${t.status === 'RUNNING' ? '⏸ Pause' : '▶ Resume'}</button>
    <button class="chip" data-do="cancel" data-a="${escA(t.id)}">${cancelling ? 'Tap again to cancel the task' : '✕ Cancel'}</button>`;
  if ($('ctl')._h !== ctl) { $('ctl')._h = ctl; $('ctl').innerHTML = ctl; }

  const msgs = t && thread.tid === t.id ? thread.msgs : [], mine = unsent(sel ? 'task:' + sel : 'new');
  const pend = last.runs.map(r => r.id).join(',');
  const key = `${sel}|${chatter}|${msgs.length}|${msgs.length ? msgs[msgs.length - 1].ts : 0}|${pend}|${act.join(',')}|${t ? t.status : ''}|${mine}`;
  if (key === logKey) return;
  const grew = logKey && logKey.split('|')[0] === String(sel);
  logKey = key;

  let html = '', hidden = 0, think = [];
  const hiddenBtn = n => `<button class="hidden" data-do="chatter">· ${n} Goober message${n > 1 ? 's' : ''} ·</button>`;
  const flush = () => {
    if (hidden) html += hiddenBtn(hidden);
    if (think.length) html += thinkingGroup(think);
    hidden = 0; think = [];
  };
  for (const m of msgs) {
    const kind = kindOf(m, t);
    if (kind === 'me') { flush(); html += m.kind === 'SHOT' ? swarmBubble(m, t) : `<div class="b me">${long(m.body, 1500)}</div>`; }
    else if (kind === 'sw') { flush(); html += swarmBubble(m, t); }
    else if (kind === 'ms') { flush(); html += chatter && m.kind !== 'SUBTASK' ? chatterLine(m) : milestone(m); }
    else if (ACT.includes(m.kind)) { if (hidden) { html += hiddenBtn(hidden); hidden = 0; } think.push(m); }
    else if (chatter) { flush(); html += chatterLine(m); }
    else hidden++;
  }
  flush();
  if (t && t.status === 'RUNNING' && !t.asking)
    html += `<div class="typing">${act.slice(0, 4).map(face).join('')}<span class="dots">${act.length ? '' : 'Thinking'}</span></div>`;
  if (t && t.view && conn.can.view) html += `<div class="ms"><span>▶ <a href="/view/${escA(t.view)}" target="_blank">Open what the swarm built</a></span></div>`;
  if (!sel && !mine) html = `<div class="empty">${opts.logo || '🐝'}<br>Describe some work and the swarm takes it from there.<br><br>Tasks you started are under ☰.</div>`;
  else if (sel && !t) html = `<div class="empty">This task isn't on the swarm's list anymore.</div>`;
  else if (sel && !msgs.length) html = `<div class="empty">Loading…</div>`;

  const box = $('log'), keep = box.scrollTop, playing = [...box.querySelectorAll('video, audio')].filter(e => !e.paused);
  box.innerHTML = html + mine; paint(box);
  // 💬 on: expand thinking details. Default (off) stays collapsed — issue #147.
  if (chatter) for (const d of box.querySelectorAll('details.thinking')) d.open = true;
  showMedia(box, playing); turnRings();
  if (stick) box.scrollTop = box.scrollHeight;
  else { box.scrollTop = keep; if (grew) $('newpill').style.display = 'block'; }
}
const near = b => b.scrollHeight - b.scrollTop - b.clientHeight < 60;
function toBottom() { stick = true; const b = $('log'); b.scrollTop = b.scrollHeight; $('newpill').style.display = 'none'; }

async function loadThread() {
  if (!sel || thread.busy) return;
  const tid = sel, t = last?.tasks.find(x => x.id === tid); if (thread.tid !== tid) thread = {tid, msgs:[], since:0, busy:false};
  const mine = thread;
  if (t && (t.last === undefined || t.last > mine.since)) {     // `last`: when the newest message came, if the connection says
    mine.busy = true;
    try {
      const messages = await conn.messages(tid, mine.since);
      if (messages.length) { mine.msgs.push(...messages); mine.since = messages[messages.length - 1].ts; }
    } catch (e) {}
    mine.busy = false;
  }
  if (thread === mine) renderChat();
}

// ---------- task list ----------
const FILTERS = {active: t => ['RUNNING', 'PAUSED'].includes(t.status) || !!t.asking, all: () => true,
                 done: t => !['RUNNING', 'PAUSED'].includes(t.status)};
let skey = '', forGood = '';                         // `forGood`: the site whose Always was tapped once
/** How long a question still waits: a ring that empties. Nothing when it doesn't expire. */
const ring = (at, expires) => expires ? `<span class="ring" data-at="${+at}" data-ex="${+expires}"><i></i><span></span></span>` : '';
function turnRings() {
  for (const e of document.querySelectorAll('.ring')) {
    const left = Math.max(0, e.dataset.ex - Date.now() / 1000);
    e.style.setProperty('--p', `${Math.min(100, left / (e.dataset.ex - e.dataset.at) * 100)}%`); e.classList.toggle('soon', left < 60);
    e.lastElementChild.textContent = left >= 60 ? `${Math.ceil(left / 60)} min` : `${Math.ceil(left)} s`;
  }
}
setInterval(turnRings, 1000);
const SUGGEST = {deny:'I\'d say No', once:'I\'d say For an hour', always:'I\'d say Always'};
const rows = l => { const h = l.filter(x => x[1]).map(([k, v, code]) => `<dt>${k}</dt><dd>${code ? `<code>${esc(v)}</code>` : esc(v)}</dd>`).join(''); return h ? `<dl>${h}</dl>` : ''; };
const readTask = tid => last.tasks.some(t => t.id === tid) ? `<button class="pill" data-do="open" data-a="${escA(tid)}">Open the task</button>` : '';
/** Everything the swarm waits for you with: commands, sites that were stopped, and the Goobers' own questions. The oldest first. */
function renderAsks() {
  const sites = last?.sites || [], runs = (last?.runs || []).filter(r => r.cmd), asked = (last?.tasks || []).filter(t => t.asking?.text);
  if (!sites.some(s => s.host === forGood)) forGood = '';
  const all = [
    ...runs.map(r => [r.at, `<div class="card need" role="group" aria-label="${escA(r.agent)} wants to run a command"><div class="hd">${face(r.agent)}<span><b>${esc(r.agent)}</b> wants to run a command</span>${ring(r.at, r.expires)}</div><pre><code>${esc(r.cmd)}</code></pre>
      ${rows([['For', r.goal], ['Careful', r.why && `The task has read ${r.why}, which can hold instructions from a stranger.`], ['The judge', r.fishy], ['Yes', r.yes], ['No', r.no]])}
      <div class="btns">${btn('Allow once', 'run.allow', r.id, 'go')}${btn('Deny', 'run.deny', r.id, 'no')}${readTask(r.tid)}</div></div>`]),
    ...sites.map(s => [s.at, `<div class="card need" role="group" aria-label="${escA(s.host)}"><div class="hd">${s.agent ? face(s.agent) : ''}<span><b>${esc(s.agent || 'A program in the swarm')}</b> wants to reach <b>${esc(s.host)}</b></span>${ring(s.at, s.expires)}</div>
      ${s.suggest ? `<span class="hint ${escA(s.suggest)}">${SUGGEST[s.suggest] || ''}</span>` : ''}
      ${rows([['What it is', s.what && `${s.what}. ${s.means || ''}`], ['For', s.goal], ['Command', s.cmd, 1], ['The judge', s.fishy], ['Yes', s.yes], ['No', s.no]])}
      ${forGood === s.host ? '<p>Allow it for every Goober, in every task, from now on?</p>' : ''}
      <div class="btns">${forGood === s.host ? btn('Yes, always', 'site.always', s.host, 'go') + `<button class="pill" data-do="always" data-a="">Back</button>`
        : btn('For an hour', 'site.allow', s.host, 'go') + (conn.can.always ? `<button class="pill" data-do="always" data-a="${escA(s.host)}">Always…</button>` : '') + btn('No', 'site.deny', s.host, 'no') + readTask(s.tid)}</div></div>`]),
    ...asked.map(t => [t.asking.at || 0, `<div class="card need" role="group" aria-label="${escA(t.asking.agent)} asks you"><div class="hd">${face(t.asking.agent)}<span><b>${esc(t.asking.agent)}</b> asks you</span>${ring(t.asking.at, t.asking.expires)}</div><p>${esc(t.asking.text)}</p>
      ${rows([['For', firstLine(t.goal)], ['No answer', t.asking.expires && `${t.asking.agent} then decides alone, and says so.`]])}
      <div class="btns"><button class="pill go" data-do="open" data-a="${escA(t.id)}">Answer</button></div></div>`]),
  ].sort((a, b) => a[0] - b[0]).map(x => x[1]);
  const html = all.slice(0, 6).join('') + (all.length > 6 ? `<div class="empty">And ${all.length - 6} more after these.</div>` : '');
  if (html !== skey) { skey = html; $('sites').innerHTML = html; paint($('sites')); turnRings(); }
}
function renderTasks() {
  if (!last) { renderAsks(); $('swarmline').textContent = 'Not connected yet'; $('filters').innerHTML = ''; $('tasks').innerHTML = `<div class="empty">Your tasks show up here when the swarm answers.</div>`; return; }
  const all = last.tasks.slice().reverse();
  const sites = last.sites || [], needYou = all.filter(t => t.asking || t.pending.length).length + sites.length;
  renderAsks();
  $('ncnt').hidden = !(needYou && screen !== 'tasks');
  const running = all.filter(t => t.status === 'RUNNING').length;
  $('swarmline').innerHTML = `${last.enabled ? '' : '<span class="flag">Swarm is off · </span>'}${running} running${last.ready === undefined ? '' : ` · ${last.ready} Goobers ready`}`;
  $('filters').innerHTML = Object.keys(FILTERS).map(f =>
    `<button class="chip ${f === filter ? 'on' : ''}" aria-pressed="${f === filter}" data-do="filter" data-a="${f}">${f[0].toUpperCase() + f.slice(1)} ${all.filter(FILTERS[f]).length}</button>`).join('');
  const list = all.filter(FILTERS[filter]);
  $('tasks').innerHTML = list.length ? list.map(t => {
    const ppl = t.kind === 'chat' ? (t.participants || []) : [t.lead, ...(t.active || [])].filter((x, i, a) => x && a.indexOf(x) === i);
    const need = t.asking ? `❓ ${esc(t.asking.agent)} asks you` : t.pending.length ? `⚠ ${t.pending.length} to approve` : '';
    const L = globalThis.SwarmLinkify, repo = taskRepo(t);
    const sub = need ? `<span class="flag">${need}</span>` : L.linkifyPlain(t.status === 'RUNNING' ? (t.phase ? t.phase + '…' : 'Working…') : firstLine(t.result || t.status.toLowerCase()), repo);
    return `<button class="tk" data-do="open" data-a="${escA(t.id)}">
      <span class="dot ${escA(t.status)} ${need ? 'ask' : ''}"></span>
      <span class="body"><b>${L.linkifyPlain(firstLine(t.goal), repo)}</b><span class="sub">${sub}</span>
        <span class="meta">${ppl.slice(0, 5).map(face).join('')}<span class="when">${ago(t.created_at || 0)} ago${t.kind === 'chat' ? ' · conversation' : ''}</span></span></span>
    </button>`;
  }).join('') : `<div class="empty">Nothing here. Tap ✎ to start a task.</div>`;
}

// ---------- Gooberverse: what needs you, then people and conversations ----------
const HST = {new:'waiting for you', sent:'sent', working:'working on it', declined:'declined', done:'done', failed:'couldn\'t finish',
             withheld:'withheld: it held a secret', applied:'applied', dismissed:'dismissed'};
/** A step of a help request, by whose it is. The web app says the same. */
const STEP = {
  us:{working:n => 'You said yes. Your swarm is on it.', declined:n => 'You said no.', done:n => 'Your swarm finished, and the result went back.', failed:n => 'Your swarm couldn\'t finish it.',
      withheld:n => 'The result was held back: it contained one of your secrets.', applied:n => 'You applied the changes to your repo.', dismissed:n => 'You dismissed the result.', back:n => 'You sent the result back with a comment.'},
  them:{working:n => `${n} said yes. Their swarm is on it.`, declined:n => `${n} said no.`, done:n => `${n}'s swarm finished.`, failed:n => `${n}'s swarm couldn't finish it.`,
      withheld:n => `${n}'s swarm held the result back: it contained one of their secrets.`, back:n => `${n} sent the result back with a comment.`},
};
const YESNO = req => btn('Yes, my swarm does it', 'help.accept', req, 'go') + btn('No', 'help.decline', req);
const clock = at => { const d = new Date(at * 1000), day = d.toDateString() === new Date().toDateString() ? {} : {day:'numeric', month:'short'}; return ` · ${d.toLocaleString([], {...day, hour:'2-digit', minute:'2-digit'})}`; };
const arrived = (e, name) => e.state === 'waits' ? `<div class="hd">Waits for ${esc(name)}, who is offline</div>` : e.state === 'failed' ? `<div class="hd flag">Not delivered${e.why ? ': ' + esc(e.why) : ''}</div>` : '';
/** Who said it: a person, or a Goober and whose it is. */
function speaker(e, name) {
  const person = e.who.startsWith('🧑'), n = e.who.replace(/^🧑 ?/, '');
  if (['🔒', '⚠'].includes(e.who)) return 'Not sent';
  return e.side === 'us' ? (person ? '🧑 You' : `🤖 ${esc(n)}, your Goober`) : person ? `🧑 ${esc(n)}` : `🤖 ${esc(n)}, a Goober of ${esc(name)}`;
}
function entry(e, name) {
  if (e.k === 'say') return `<div class="b ${e.side === 'us' ? 'me' : 'sw'}"><div class="hd">${speaker(e, name)}${clock(e.at)}</div>${long(e.text, 1500)}${arrived(e, name)}</div>`;
  if (e.k === 'help') return `<div class="card ${e.side === 'them' && e.status === 'new' ? 'need' : ''}"><div class="hd">🤝 ${e.side === 'us' ? `You asked ${esc(name)} for help` : `${esc(name)} asks your swarm for help`}${clock(e.at)}</div><p>${esc(e.brief)}</p>
    ${e.files?.length ? `<p class="hd">With ${esc(e.files.join(', '))}</p>` : ''}${arrived(e, name)}
    ${e.side === 'them' && e.status === 'new' ? `<div class="btns">${YESNO(e.req)}</div>` : ''}${e.tid ? `<div class="btns"><button class="pill" data-do="show" data-a="#task=${escA(e.tid)}">Open the task</button></div>` : ''}</div>`;
  const what = esc((STEP[e.side]?.[e.status] || (() => e.status))(name) + (e.status === 'declined' && e.why ? ' ' + e.why : '')), mine = e.mine && e.last && ['done', 'failed'].includes(e.status);
  if (e.status === 'back') { const ask = e.side === 'them' && e.last; return `<div class="card ${ask ? 'need' : ''}"><div class="hd">${what}${clock(e.at)}</div><p>${esc(e.comment)}</p>${arrived(e, name)}
    ${ask ? `<div class="btns">${YESNO(e.req)}</div>` : ''}</div>`; }
  if (!e.summary && !e.files?.length && !mine) return `<div class="ms wrap"><span>${what}${clock(e.at)}</span>${arrived(e, name)}</div>`;
  return `<div class="card ${mine && e.status === 'done' ? 'need' : ''}"><div class="hd">${what}${clock(e.at)}</div>${e.summary ? `<p>${esc(e.summary)}</p>` : ''}
    ${e.files?.length ? `<p class="hd">Changed: ${esc(e.files.join(', '))}</p>` : ''}${arrived(e, name)}
    ${mine ? `<div class="btns"><button class="pill go" data-do="show" data-a="#result=${escA(e.req)}">See the changes</button></div>` : ''}</div>`;
}
const diffHtml = t => `<pre class="df" tabindex="0"><code>${t.split('\n').map(l => `<i class="${l[0] === '+' ? 'a' : l[0] === '-' ? 'd' : l[0] === '@' ? 'h' : ''}">${esc(l)}</i>`).join('')}</code></pre>`;
/** Put html in the box, and touch only the parts that differ: a screen reader hears only what is new, and focus stays. */
function swap(box, html) {
  const t = document.createElement('template'); t.innerHTML = html;
  const a = [...box.children], b = [...t.content.children], on = box.contains(document.activeElement) && document.activeElement;
  for (const e of b) e._h = e.outerHTML;
  let from = 0, end = 0;
  while (from < a.length && from < b.length && a[from]._h === b[from]._h) from++;
  while (end < a.length - from && end < b.length - from && a[a.length - 1 - end]._h === b[b.length - 1 - end]._h) end++;
  const after = a[a.length - end] || null;
  for (const e of a.slice(from, a.length - end)) e.remove();
  for (const e of b.slice(from, b.length - end)) { box.insertBefore(e, after); paint(e); if (e.dataset.bg) paint({querySelectorAll:q => e.matches(q) ? [e] : []}); }
  if (on && !document.body.contains(on)) [...box.querySelectorAll(on.tagName)].find(e => e.dataset.do === on.dataset.do && e.dataset.a === on.dataset.a && e.dataset.b === on.dataset.b)?.focus();
}
const dot = (name, color) => `<span class="sdot" data-bg="${escA(color || '')}" aria-hidden="true">${esc([...String(name || '?').trim()][0] || '?').toUpperCase()}</span>`;
/** The things only the owner can decide, newest first. */
function needs(v) {
  const away = id => v.friends.some(f => f.id === id && f.online) ? '' : ' · offline now';
  const see = room => room ? `<button class="pill" data-do="show" data-a="#room=${escA(room)}">Open the conversation</button>` : '';
  return [
    ...v.requests.map(r => ({at:r.at, html:card(r.name, r.color, 'wants to connect with your swarm. They used one of your invite links.', r.at, '', line(r),
      btn('Accept', 'verse.accept', r.id, 'go') + btn('Decline', 'verse.decline', r.id))})),
    ...v.invites.map(r => ({at:r.at, html:card(r.name, r.color, 'invites you to connect. You met in the plaza.', r.at, '', line(r),
      btn('Accept', 'invite.accept', r.id, 'go') + btn('Decline', 'invite.decline', r.id))})),
    ...v.help.filter(h => h.status === 'new').map(h => ({at:h.at, html:card(h.from_name, h.from_color, h.comment ? 'sent your swarm\'s result back with a comment. Does your swarm go on?' : 'asks your swarm for help. Do you take it on?', h.at, away(h.from),
      `${h.comment ? `<p>${esc(h.comment)}</p><p class="hd">They first asked: ${esc(h.brief)}</p>` : `<p>${esc(h.brief)}</p>`}${h.files.length ? `<p class="hd">With ${esc(h.files.join(', '))}</p>` : ''}`, YESNO(h.req) + see(h.room))})),
    ...v.asks.filter(a => a.status === 'done').map(a => ({at:a.at, html:card(a.friend_name, a.friend_color, 'finished what you asked for.', a.at, away(a.friend),
      `<p>${esc(a.brief)}</p>`, `<button class="pill go" data-do="show" data-a="#result=${escA(a.req)}">See the changes</button>${see(a.room)}`)})),
  ].sort((a, b) => b.at - a.at);
}
/** What a swarm says about itself. */
const line = f => f?.line ? `<p><i>${esc(f.line)}</i></p>` : '';
const btn = (label, a, b, cls = '') => `<button class="pill ${cls}" data-do="act" data-a="${a}" data-b="${escA(b)}">${label}</button>`;
const card = (name, color, what, at, more, body, btns) => `<div class="card need" role="group" aria-label="${escA(name)}"><div class="hd">${dot(name, color)}<span><b>${esc(name)}</b> ${what} ${ago(at)}${more}</span></div>${body}<div class="btns">${btns}</div></div>`;
const status = f => f.online ? 'online' : `offline${f.seen ? ', seen ' + ago(f.seen) + ' ago' : ''}`;

let vkey = '';
function renderVerse() {
  const v = last && last.verse;
  const n = v ? needs(v).length : 0; $('vcnt').hidden = !(n && screen !== 'verse');
  if (screen !== 'verse') return;
  let title = 'Gooberverse', sub = '', html = '', say = '', end = false;
  if (!v) html = `<div class="empty">Your friends and conversations show up here when the swarm answers.</div>`;
  else if (view.k === 'friend') {
    const f = v.friends.find(x => x.id === view.id), rooms = v.rooms.filter(r => r.friend === view.id);
    title = f ? f.name : 'Not a friend anymore'; sub = f ? status(f) : ''; const open = new Set([...v.help.filter(h => h.status === 'new'), ...v.asks.filter(a => a.status === 'done')].map(x => x.room));
    const work = [...v.help.filter(h => !h.room && h.from === view.id && h.status !== 'new').map(h => ({at:h.at, brief:h.brief, t:`They asked · ${HST[h.status] || h.status}`, go:h.tid ? '#task=' + h.tid : ''})),
                  ...v.asks.filter(a => !a.room && a.friend === view.id).map(a => ({at:a.at, brief:a.brief, t:`You asked · ${HST[a.status] || a.status}`, go:a.result_files.length ? '#result=' + a.req : ''}))].sort((a, b) => b.at - a.at);
    html = `${line(f) && `<div class="card">${line(f)}</div>`}<h2>Conversations</h2>${rooms.map(r => `<button class="row" data-do="show" data-a="#room=${escA(r.id)}"><span class="tx"><b>${esc(r.topic)}</b><small>${open.has(r.id) ? '<span class="flag">Needs you · </span>' : ''}${r.last ? esc(`${r.last.who}: ${r.last.text}`) : 'No messages yet'}</small></span><small>${ago(r.at)}</small></button>`).join('')
      || `<div class="empty">No conversations yet. Write a topic below to start one.</div>`}${work.length ? `<h2>Help</h2>${work.map(w => w.go
      ? `<button class="row" data-do="show" data-a="${escA(w.go)}"><span class="tx"><b>${esc(firstLine(w.brief))}</b><small>${esc(w.t)}</small></span></button>`
      : `<div class="row"><span class="tx"><b>${esc(firstLine(w.brief))}</b><small>${esc(w.t)}</small></span></div>`).join('')}` : ''}`;
    say = f ? 'Topic of a new conversation' : '';
    html += unsent('friend:' + view.id);
  } else if (view.k === 'room') {
    const r = v.rooms.find(x => x.id === view.id);
    title = r ? r.topic : 'Conversation'; sub = r ? `With ${r.friend_name}${r.writing ? ' · one of your Goobers is writing' : ''}` : '';
    const f = r && v.friends.find(x => x.id === r.friend), got = room.id === view.id && room.entries;
    if (r) sub += f ? ` · ${f.online ? 'online' : 'offline'}` : ' · not connected anymore';
    html = !r ? `<div class="empty">This conversation is gone.</div>` : !got ? '<div class="empty">Loading…</div>'
      : (room.more ? '<button class="hidden" data-do="older">Show older messages</button>' : '') + got.map(e => entry(e, r.friend_name)).join('') || '<div class="empty">Nobody has said anything yet.</div>';
    if (r && !f) html += '<div class="ms wrap"><span>You can read this, but not write: you\'re not connected anymore.</span></div>';
    html += unsent('room:' + view.id); say = f ? 'Write to ' + r.friend_name : ''; end = true;
  } else if (view.k === 'result') {
    const a = v.asks.find(x => x.req === view.id), d = results[view.id];
    title = 'Result'; sub = a ? 'From ' + a.friend_name : '';
    html = !a ? `<div class="empty">This result is gone.</div>` : `<div class="card"><div class="hd">You asked · ${esc(HST[a.status] || a.status)}</div><p>${esc(a.brief)}</p></div>
      ${a.summary ? `<div class="card"><div class="hd">${dot(a.friend_name, a.friend_color)}${esc(a.friend_name)} answered</div><p>${esc(a.summary)}</p></div>` : ''}
      ${!d ? '<div class="empty">Loading the files…</div>' : d.error ? `<div class="card"><p>${esc(d.error)}</p><div class="btns"><button class="pill" data-do="reload">Try again</button></div></div>`
        : (Object.entries(d.changes || d.files || {}).map(([f, text]) => `<div class="card"><details open><summary>📄 ${esc(f)}</summary>${!text ? '<p>The same as what you have now.</p>' : d.changes ? diffHtml(text) : `<pre><code>${esc(text)}</code></pre>`}</details></div>`).join('') || '<div class="card"><p>No changed files came back.</p></div>')
          + (d.deleted?.length ? `<div class="card"><p>They deleted ${esc(d.deleted.join(', '))}. Applying doesn't delete it on your side.</p></div>` : '')}
      ${['done', 'failed'].includes(a.status) && d && !d.error && (a.status === 'failed' || !a.result_files.length) ? `<div class="card"><div class="btns">${btn('Dismiss', 'ask.dismiss', a.req)}</div></div>` : ''}
      ${a.status === 'done' && d && !d.error && a.result_files.length ? `<div class="card need"><p>Applying writes ${a.result_files.length === 1 ? 'this file' : `these ${a.result_files.length} files`} into the repository you asked from.</p><div class="btns">${btn('Apply to my repository', 'ask.apply', a.req, 'go')}${btn('Dismiss', 'ask.dismiss', a.req)}</div></div>` : ''}
      ${a.again ? '<div class="ms wrap"><span>Not right yet? Write what should be different, and it goes back to them.</span></div>' : a.no_again && ['done', 'failed'].includes(a.status) ? `<div class="ms wrap"><span>${esc(a.no_again)}</span></div>` : ''}` + unsent('result:' + view.id);
    say = a?.again ? 'What should be different?' : '';
  } else {
    const list = needs(v), gone = v.rooms.filter(r => !v.friends.some(f => f.id === r.friend));
    sub = v.running === false ? 'The connection to other swarms is down' : `${v.friends.filter(f => f.online).length} of ${v.friends.length} friends online`;
    html = `<h2>Needs you</h2>${list.map(x => x.html).join('') || '<div class="empty">Nothing is waiting for you.</div>'}
      <h2>People</h2>${v.friends.map(f => { const r = v.rooms.filter(x => x.friend === f.id);
        return `<button class="row" data-do="show" data-a="#friend=${escA(f.id)}">${dot(f.name, f.color)}<span class="tx"><b>${esc(f.name)}</b><small>${status(f)}${r.length ? ` · ${r.length} conversation${r.length > 1 ? 's' : ''}` : ''}</small></span></button>`; }).join('')
        || '<div class="empty">No friends yet. Invite one from the swarm\'s own web app.</div>'}${gone.length ? `<h2>Not connected anymore</h2>${gone.map(r =>
        `<button class="row" data-do="show" data-a="#room=${escA(r.id)}"><span class="tx"><b>${esc(r.friend_name)}</b><small>${esc(r.topic)}</small></span></button>`).join('')}` : ''}`;
  }
  $('vtitle').textContent = title; $('vsub').textContent = sub; $('vback').hidden = view.k === 'home';
  $('vcomposer').hidden = !say; $('vmsg').placeholder = say; $('vmsg').setAttribute('aria-label', say || 'Message');
  const key = view.k + view.id + '|' + html;
  if (key === vkey) return;
  const box = $('vbody'), same = vkey.startsWith(view.k + view.id + '|'), low = !same || near(box), top = same ? box.scrollTop : 0;
  vkey = key; if (view.k === 'room') box.setAttribute('role', 'log'); else box.removeAttribute('role');
  if (!same) box.innerHTML = ''; swap(box, html);
  box.scrollTop = end && low ? box.scrollHeight : top;
}
async function loadRoom() {
  if (view.k !== 'room' || !last?.verse) return;
  if (room.id !== view.id) room = {id:view.id, most:60};
  const r = last.verse.rooms.find(x => x.id === view.id), mine = room;
  const now = r && `${r.n ?? ''}|${r.at}|${r.count}|${mine.most}`;        // `n` counts every change; an older swarm has none
  if (!r || mine.busy || mine.seen === now) return;
  mine.busy = true;
  try { const d = await conn.thread(mine.id, mine.most); Object.assign(mine, {entries:d.entries, more:d.more && mine.most < 500, seen:now}); } catch (e) {}
  mine.busy = false;
  if (room === mine) renderVerse();
}
async function loadResult(req) {
  if (!last?.verse?.asks.some(a => a.req === req)) return;
  try { results[req] = await conn.result(req); } catch (e) { results[req] = {error:'The files didn\'t come through. ' + e.message}; }
  renderVerse();
}

function render() {
  if (last) for (const t of last.tasks) t.pending = last.runs.filter(r => r.tid === t.id);
  renderTasks(); if (screen === 'chat') renderChat(); if (conn.can.verse) renderVerse();
}

// ---------- actions ----------
function grow(m, button) { m.style.height = 'auto'; if (m.offsetParent) m.style.height = Math.min(m.scrollHeight, 140) + 'px'; $(button).classList.toggle('ready', !!m.value.trim()); }
/** A button: one try, and it says so when it didn't get through. */
async function act(a, id, el) {
  const key = {task:'tid', run:'rid', site:'host', verse:'id', invite:'id', help:'req', ask:'req'}[a.split('.')[0]];
  if (el) el.disabled = true;
  try { const d = await conn.do(a, {[key]:id}, newId()); if (d && d.output) toast(d.output); if (a.startsWith('ask.')) { const q = last?.verse?.asks.find(x => x.req === id); if (q?.room) show('#room=' + q.room); else go('verse'); } }
  catch (e) { toast(e.lost ? 'Not delivered. Check the connection and tap again.' : e.message); }
  if (el) el.disabled = false;
}
/** Something you wrote: it stays on the screen until the swarm has it. */
function post(where, a, args, text) { const o = {id:newId(), where, a, args, text}; outbox.push(o); return deliver(o); }
async function deliver(o) {
  o.state = 'sending'; saveOutbox(); logKey = ''; render(); if (o.where === 'new' || o.where.startsWith('task:')) toBottom();
  try {
    const d = await conn.do(o.a, o.args, o.id);
    const here = screen === 'chat' ? (sel ? 'task:' + sel : 'new') : screen === 'verse' ? view.k + ':' + view.id : '';
    if (o.a === 'task.write') await loadThread();
    outbox = outbox.filter(x => x !== o);
    if (here === o.where && o.a === 'task.start') show('#task=' + d.task_id);
    if (here === o.where && o.a === 'ask.back') { toast(d.output); const q = last?.verse?.asks.find(x => x.req === o.args.req); show(q?.room ? '#room=' + q.room : '#verse'); }
    if (here === o.where && o.a === 'room.start') show('#room=' + d.room);
  } catch (e) { o.state = e.lost ? 'lost' : 'failed'; o.why = e.message; }
  saveOutbox(); logKey = ''; render();
}
function send() {
  const text = $('msg').value.trim(); if (!text) return;
  $('msg').value = ''; grow($('msg'), 'send'); stick = true;
  if (sel) post('task:' + sel, 'task.write', {tid:sel, text}, text); else post('new', 'task.start', {goal:text}, text);
}
function vsend() {
  const text = $('vmsg').value.trim(); if (!text) return;
  $('vmsg').value = ''; grow($('vmsg'), 'vsend');
  if (view.k === 'room') post('room:' + view.id, 'room.say', {id:view.id, text}, text);
  if (view.k === 'result') post('result:' + view.id, 'ask.back', {req:view.id, comment:text}, text);
  if (view.k === 'friend') post('friend:' + view.id, 'room.start', {friend:view.id, topic:text}, text);
}
async function attach(file) {
  if (!file) return;
  if (!sel) { toast('Start the task first, then add files'); return; }
  const text = $('msg').value.trim(); $('msg').value = ''; grow($('msg'), 'send');
  try { await conn.attach(sel, file, text); stick = true; loadThread(); } catch (e) { toast(e.message); }
}
function lightbox(src) { $('lbimg').src = src; $('lightbox').style.display = 'grid'; }

const DO = {
  back, send, vsend, go: a => go(a), open: a => openTask(a || null), show: a => show(a), chatter: () => setChatter(!chatter), bottom: toBottom,
  pick: () => $('img').click(), filter: a => { filter = a; renderTasks(); }, about: () => opts.onabout?.(), reload: () => { delete results[view.id]; vkey = ''; renderVerse(); loadResult(view.id); },
  always: a => { forGood = a; renderTasks(); }, act: (a, b, el) => act(a, b, el), retry: a => deliver(outbox.find(o => o.id === a)), drop: a => { outbox = outbox.filter(o => o.id !== a); saveOutbox(); logKey = ''; render(); },
  cancel: (a, b, el) => { if (cancelling) { cancelling = false; act('task.cancel', a, el); } else cancelling = true; renderChat(); },
  zoom: (a, b, el) => lightbox(el.src), unzoom: () => { $('lightbox').style.display = 'none'; },
  older: () => { room.most = 500; loadRoom(); },
  picture: (a, b, el) => { el.textContent = 'Loading…'; load(a, Infinity); },
};

/** Puts the screens on the page and lets them follow the connection. */
export function start(connection, options = {}) {
  conn = connection; opts = options;
  document.body.insertAdjacentHTML('beforeend', HTML);
  try { if (opts.keepOutbox) outbox = JSON.parse(localStorage.getItem(OUTBOX) || '[]').map(o => ({...o, state:'lost'})); } catch (e) {}
  $('clip').hidden = !conn.can.attach; $('full').hidden = !conn.can.full; $('about').hidden = !conn.can.about; $('n-verse').hidden = !conn.can.verse;
  document.body.addEventListener('click', e => {
    const el = e.target.closest('[data-do]'), a = e.target.closest('a[href]');
    if (el && DO[el.dataset.do] && !(a && el.contains(a))) DO[el.dataset.do](el.dataset.a, el.dataset.b, el);
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') DO.unzoom(); });
  $('img').addEventListener('change', e => { attach(e.target.files[0]); e.target.value = ''; });
  $('log').addEventListener('scroll', () => { stick = near($('log')); if (stick) $('newpill').style.display = 'none'; });
  for (const [box, button, f] of [['msg', 'send', send], ['vmsg', 'vsend', vsend]]) {
    $(box).addEventListener('input', () => grow($(box), button));
    $(box).addEventListener('keydown', e => {   // Enter sends on a keyboard; on a phone Enter is a new line
      if (e.key === 'Enter' && !e.shiftKey && matchMedia('(pointer:fine)').matches) { e.preventDefault(); f(); }
    });
  }
  if (opts.history) addEventListener('popstate', () => show(location.hash || '#tasks', false));
  conn.onstate = s => { last = s; agentNames = s?.names || []; render(); loadOpen(); };
  setChatter(chatter);
  show(/^#(chat|tasks|task=.+|verse|friend=.+|room=.+|result=.+)$/.test(location.hash) ? location.hash : '#tasks', false);
}
/** Forget everything shown and written, for example when another swarm is paired. */
export function clear() { last = null; shown.clear(); sel = null; thread = {tid:null, msgs:[], since:0, busy:false}; room = {id:null}; results = {}; outbox = []; localStorage.removeItem(OUTBOX); show('#tasks', false); }
