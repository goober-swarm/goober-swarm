// The connection of /m: HTTP to the swarm that served the page, with the owner's session (same as the full web app).
const $ = id => document.getElementById(id);
let csrf = '';

async function call(url, body, headers = {'Content-Type':'application/json'}) {
  const post = body !== undefined;
  let r;
  try {
    r = await fetch(url, {method: post ? 'POST' : 'GET', credentials:'same-origin', headers: post ? {...headers, ...(csrf ? {'X-CSRF-Token':csrf} : {})} : {}, body});
  } catch (e) { throw Object.assign(new Error('The swarm doesn\'t answer.'), {lost:true}); }
  if (r.status === 401) signIn();
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
  return d;
}
const send = (url, body) => call(url, JSON.stringify(body)), id = encodeURIComponent;

const ACTIONS = {
  'task.start': a => send('/api/tasks', {goal:a.goal, lead_agent:null}),
  'task.write': a => send(`/api/tasks/${id(a.tid)}/message`, {text:a.text}),
  'run.allow': a => send(`/api/runs/${id(a.rid)}`, {decision:'allow', pattern:''}),
  'run.deny': a => send(`/api/runs/${id(a.rid)}`, {decision:'deny', pattern:''}),
};
export const http = {
  can: {attach:true, view:true, full:true, eager:true},
  onstate() {},
  async do(a, args) { const d = await ACTIONS[a](args); tick(); return d; },
  async messages(tid, since) { return (await call(`/api/tasks/${id(tid)}/messages?since=${since}`)).messages; },
  async image(src) { return src; },
  attach: (tid, file, text) => call(`/api/tasks/${id(tid)}/image?text=${id(text)}`, file, {'Content-Type':file.type}),
};

async function tick() {
  let d; try { d = await call('/api/status'); } catch (e) { return; }
  http.onstate({enabled:d.enabled, ready:d.agents.filter(a => a.auth_status === 'READY').length, names:d.agents.map(a => a.name), tasks:d.tasks, runs:d.pending_runs});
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
