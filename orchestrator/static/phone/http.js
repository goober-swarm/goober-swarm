// The connection of /m: HTTP to the swarm that served the page, with the owner's session (same as the full web app).
const $ = id => document.getElementById(id);
let csrf = '';

async function call(url, body, headers = {'Content-Type':'application/json'}, method = 'POST') {
  const post = body !== undefined;
  let r;
  try {
    r = await fetch(url, {method: post ? method : 'GET', credentials:'same-origin', headers: post ? {...headers, ...(csrf ? {'X-CSRF-Token':csrf} : {})} : {}, body});
  } catch (e) { throw Object.assign(new Error('The swarm doesn\'t answer.'), {lost:true}); }
  if (r.status === 401) signIn();
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
  return d;
}
async function fileText(f) {
  if (f.size > 200000) throw new Error(`${f.name} is over 200 kB.`);
  let text;
  try { text = new TextDecoder('utf-8', {fatal:true}).decode(await f.arrayBuffer()); } catch (e) {}
  if (text === undefined || text.includes('\0')) throw new Error(`Only images and text files work here, not ${f.name}.`);
  return text;
}
const send = (url, body) => call(url, JSON.stringify(body)), id = encodeURIComponent;

const ACTIONS = {
  'task.start': a => send('/api/tasks', {goal:a.goal, lead_agent:null}),
  'task.write': a => send(`/api/tasks/${id(a.tid)}/message`, {text:a.text}),
  'verse.accept': a => send(`/api/verse/requests/${id(a.id)}`, {accept:true}), 'verse.decline': a => send(`/api/verse/requests/${id(a.id)}`, {accept:false}),
  'invite.accept': a => send(`/api/verse/plaza/invites/${id(a.id)}`, {accept:true}), 'invite.decline': a => send(`/api/verse/plaza/invites/${id(a.id)}`, {accept:false}),
  'help.accept': a => send(`/api/verse/help/${id(a.req)}`, {accept:true}), 'help.decline': a => send(`/api/verse/help/${id(a.req)}`, {accept:false}),
  'ask.apply': a => send(`/api/verse/asks/${id(a.req)}/apply`, {}), 'ask.back': a => send(`/api/verse/asks/${id(a.req)}/back`, {comment:a.comment}), 'ask.dismiss': a => call(`/api/verse/list/asks/${id(a.req)}`, '{}', undefined, 'DELETE'),
  'room.start': a => send('/api/verse/rooms', {friend:a.friend, topic:a.topic}), 'room.say': a => send(`/api/verse/rooms/${id(a.id)}/say`, {text:a.text}),
  'run.allow': a => send(`/api/runs/${id(a.rid)}`, {decision:'allow', pattern:''}),
  'site.allow': a => send('/api/network/site', {host:a.host, decision:'once'}), 'site.always': a => send('/api/network/site', {host:a.host, decision:'always'}),
  'site.deny': a => send('/api/network/site', {host:a.host, decision:'deny'}),
  'run.deny': a => send(`/api/runs/${id(a.rid)}`, {decision:'deny', pattern:''}),
};
export const http = {
  can: {attach:true, always:true, view:true, full:true, verse:true},
  onstate() {},
  async do(a, args) { const d = await ACTIONS[a](args); tick(); return d; },
  async messages(tid, since) { return (await call(`/api/tasks/${id(tid)}/messages?since=${since}`)).messages; },
  async thread(i, most) { const d = await call(`/api/verse/rooms/${id(i)}`); return {n:d.n, entries:d.entries.slice(-most), more:d.entries.length > most}; },
  result: req => call(`/api/verse/asks/${id(req)}`).then(d => ({changes:d.changes, summary:d.result?.summary, deleted:d.result?.deleted})),
  async image(src) { return src; },
  attach: async (tid, file, text) => !file.type.startsWith('image/')
    ? send(`/api/tasks/${id(tid)}/message`, {text, files:[{name:file.name, text:await fileText(file)}]})
    : call(`/api/tasks/${id(tid)}/image?text=${id(text)}`, file, {'Content-Type':file.type}),
};

async function tick() {
  let d; try { d = await call('/api/status'); } catch (e) { return; }
  http.onstate({enabled:d.enabled, ready:d.agents.filter(a => a.auth_status === 'READY').length, names:d.agents.map(a => a.name), tasks:d.tasks, runs:d.pending_runs.map(r => ({...r.ask, id:r.id, tid:r.tid})),
    sites:((d.network && d.network.asked) || []).map(a => ({...a.ask, host:a.host})),
    verse:d.verse && {...d.verse, invites:d.verse.plaza.invites}});
}

// ---------- auth: same session + CSRF as the full app ----------
async function signIn() {
  try {
    const r = await fetch('/api/auth/session', {credentials:'same-origin', cache:'no-store'});
    const d = await r.json().catch(() => ({}));
    if (r.ok) { csrf = d.csrf_token || ''; $('auth').style.display = 'none'; return true; }
    // #62: the password is chosen on the computer the swarm runs on; this page only signs in with it.
    $('authtext').textContent = d.password_set === false
      ? 'This swarm has no password yet. Open it on the computer it runs on (http://127.0.0.1:5700) to choose one, then come back.'
      : 'Enter your swarm password.';
  } catch (e) {}
  $('auth').style.display = 'grid'; return false;
}
export function run() {
  $('authf').addEventListener('submit', async e => {
    e.preventDefault(); $('autherr').textContent = '';
    const r = await fetch('/api/auth/login', {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({password:$('token').value})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { $('autherr').textContent = d.detail || 'Login failed'; return; }
    csrf = d.csrf_token || ''; $('token').value = ''; $('auth').style.display = 'none'; tick();
  });
  signIn().then(ok => { if (ok) tick(); });
  setInterval(() => { if (csrf && !document.hidden) tick(); }, 2000);
}
