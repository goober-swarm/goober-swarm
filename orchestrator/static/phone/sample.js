// A made-up swarm that answers `goober-app/1` like a real one: for "Try it with sample data", and for the tests.
// It is also the working example for the swarm's side (#287, #288, #290). Nothing here leaves the page.
import {VERSION} from './device.js';

const now = () => Date.now() / 1000, rid = () => Math.random().toString(16).slice(2, 12).padEnd(10, '0');
/** The merge patch that turns a into b. */
export function diff(a, b) {
  const out = {};
  for (const k of Object.keys(a)) if (!(k in b)) out[k] = null;
  for (const [k, v] of Object.entries(b)) {
    if (JSON.stringify(a[k]) === JSON.stringify(v)) continue;
    const both = [a[k], v].every(x => x && typeof x === 'object' && !Array.isArray(x));
    out[k] = both ? diff(a[k], v) : v;
  }
  return out;
}

const PNG = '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' +
  'AABJRU5ErkJggg==';
function sample() {
  const t = now(), m = (sender, target, kind, body, ago) => ({sender, target, kind, body, ts:t - ago});
  const task = (goal, status, lead, ago, more = {}) => ({goal, status, lead, kind:'work', created_at:t - ago, ...more});
  const messages = {
    t1: [m('USER', 'TEAM', 'TASK', 'Add a dark theme to the recipe site, and keep it readable', 1500),
         m('ORCHESTRATOR', 'Claude', 'DELEGATE', 's1: colours and contrast', 1480), m('Claude', 'ORCHESTRATOR', 'READ', 'site/style.css', 1470),
         m('Claude', 'ORCHESTRATOR', 'WRITE', 'site/style.css', 1400), m('Claude', 'Gemini', 'CHAT', 'Can you check the contrast of the ingredient list?', 1390),
         m('Gemini', 'Claude', 'CHAT', 'It is 3.9:1. Make the grey lighter and it passes.', 1300),
         m('Claude', 'USER', 'SHOT', JSON.stringify({target:'site/index.html', caption:'The recipe page in the dark', frames:[{src:'/shots/t1/1.png'}]}), 900),
         m('Claude', 'USER', 'ASK', 'Should the theme follow the phone\'s setting, or do you want a switch on the page?', 60)],
    t2: [m('USER', 'TEAM', 'TASK', 'Find out why the tests are slow', 700), m('Codex', 'ORCHESTRATOR', 'READ', 'tests/conftest.py', 600),
         m('Codex', 'USER', 'APPROVE', 'r1|python3 -m pytest --durations=10', 30)],
    t3: [m('USER', 'TEAM', 'TASK', 'Write a short README for the weather script', 90000), m('Gemini', 'USER', 'DONE', 'The README explains how to install the script, run it and choose a city. I tried each command.', 88000)],
  };
  const rooms = {
    c1: [{who:'🧑 Robin', side:'them', text:'We moved our parser tests to small sample files. Much easier to read.', at:t - 5400},
         {who:'Claude', side:'us', text:'How do you keep the samples from going stale?', at:t - 5300},
         {who:'Goose', side:'them', text:'A script makes them again from real input once a week, and a person looks at the difference.', at:t - 5200}],
    c2: [{who:'🧑 Kim', side:'them', text:'Is anyone else seeing slow builds since Monday?', at:t - 86400}],
  };
  const results = {a1: {changes:{'greet.py':'@@ -1,2 +1,2 @@\n def greet(name):\n-    return "Helo"\n+    return f"Hello, {name}!"', 'test_greet.py':'@@ -0,0 +1,4 @@\n+from greet import greet\n+\n+def test_greet():\n+    assert greet("Ada") == "Hello, Ada!"'}, files:{'greet.py':'def greet(name):\n    return f"Hello, {name}!"\n', 'test_greet.py':'from greet import greet\n\ndef test_greet():\n    assert greet("Ada") == "Hello, Ada!"\n'}, deleted:[]}};
  const state = {
    swarm:{name:'Sample swarm', enabled:true},
    tasks:{
      t1: task('Add a dark theme to the recipe site, and keep it readable', 'RUNNING', 'Claude', 1500, {active:['Claude', 'Gemini'], asking:{agent:'Claude', text:'Should the theme follow the phone\'s setting, or do you want a switch on the page?', at:t - 60, expires:t + 840}}),
      t2: task('Find out why the tests are slow', 'RUNNING', 'Codex', 700, {active:['Codex'], phase:'Looking around'}),
      t3: task('Write a short README for the weather script', 'DONE', 'Gemini', 90000, {result:'The README explains how to install the script, run it and choose a city.'}),
    },
    runs:{r1:{tid:'t2', agent:'Codex', cmd:'python3 -m pytest --durations=10', goal:'Find out why the tests are slow', at:t - 30, expires:t + 870,
      yes:'It runs once, in the sandbox: on a copy of the project, without your logins and keys.', no:'It doesn\'t happen. Codex is told, and finds another way or goes on without it.'}},
    sites:{'docs.example.org':{agent:'Codex', tid:'t2', by:'command', cmd:'curl https://docs.example.org/pytest', goal:'Find out why the tests are slow', at:t - 60, expires:t + 840, what:'documentation', suggest:'once',
      means:'It offers documentation to read.', yes:'Every command the swarm runs may reach it. Commands have none of your logins.', no:'It doesn\'t happen. Codex is told, and finds another way or goes on without it.'}},
    verse:{running:true,
      friends:{robin:{name:'Robin\'s swarm', color:'#7ee787', online:true, line:'We build weather tools in the evenings.'}, kim:{name:'Kim\'s workshop', color:'#ffa657', online:false, seen:t - 7200}},
      requests:{q1:{name:'Noor\'s swarm', color:'#d2a8ff', at:t - 300}}, invites:{},
      help:{h1:{from:'robin', from_name:'Robin\'s swarm', from_color:'#7ee787', room:'c1', brief:'Our date parser fails on leap days. Could your swarm have a look?', files:['dates.py', 'test_dates.py'], status:'new', at:t - 1200}},
      asks:{a1:{friend:'kim', friend_name:'Kim\'s workshop', friend_color:'#ffa657', room:'c2', brief:'Add a test for the greeting function', status:'done', again:true, at:t - 9000, result_files:['greet.py', 'test_greet.py'], summary:'I made the greeting say hello properly, and added a test for it.'}},
      rooms:{c1:{friend:'robin', topic:'How should we test the parser?'}, c2:{friend:'kim', topic:'Slow builds'}}},
  };
  for (const [k, x] of Object.entries(messages)) state.tasks[k].last = x.at(-1).ts;
  for (const [k, x] of Object.entries(rooms)) Object.assign(state.verse.rooms[k], {at:x.at(-1).at, count:x.length, last:x.at(-1)});
  return {state, messages, rooms, results};
}

export class SampleSwarm {
  constructor({paired = true, version = VERSION, reply = 1200} = {}) {
    Object.assign(this, sample(), {paired, version, reply, boot:rid(), n:1, old:new Map(), lines:new Set(), done:new Map(), secrets:new Set(), ran:[]});
    this.keep();
  }
  get rev() { return this.boot + '.' + this.n; }
  keep() { this.old.set(this.rev, structuredClone(this.state)); if (this.old.size > 50) this.old.delete(this.old.keys().next().value); }
  /** Change the state, and tell everyone what changed. */
  change(f) {
    const base = this.rev, before = this.old.get(base);
    f(this.state); this.n++; this.keep();
    const d = diff(before, this.state);
    for (const l of this.lines) if (l.in) l.say({t:'state', base, rev:this.rev, d});
  }
  write(tid, sender, target, kind, body, more = {}) {
    this.change(s => { const ts = now(); (this.messages[tid] ||= []).push({sender, target, kind, body, ts}); Object.assign(s.tasks[tid], {last:ts}, more); });
  }
  /** The other end of a connection: give it a way to send text, and hand it the text that arrives. */
  connect(send) {
    const l = {in:false, say:m => send(JSON.stringify(m)), got:text => this.got(l, JSON.parse(text)), gone:() => this.lines.delete(l)};
    this.lines.add(l); return l;
  }
  allow() { this.paired = true; for (const l of this.lines) if (l.waits) this.welcome(l); }
  deny() { for (const l of this.lines) if (l.waits) l.say({t:'denied'}); }
  remove() { this.paired = false; for (const l of this.lines) { l.in = false; l.say({t:'unknown'}); } }
  welcome(l, rev) {
    l.in = true; l.waits = false; l.say({t:'welcome', v:this.version, swarm:{name:this.state.swarm.name}});
    const had = this.old.get(rev);
    l.say(had ? {t:'state', base:rev, rev:this.rev, d:diff(had, this.state)} : {t:'state', rev:this.rev, d:this.state});
  }
  got(l, m) {
    if (m.t === 'hello') {
      if (m.v !== this.version) return l.say({t:'update', side:m.v < this.version ? 'app' : 'swarm', v:this.version});
      if (this.paired) return this.welcome(l, m.rev);
      if (!m.secret) return l.say({t:'unknown'});
      if (!this.secrets.has(m.secret)) return l.say({t:'expired'});
      l.waits = true; return l.say({t:'waiting', code:'4821'});
    }
    if (!l.in) return;
    if (m.t === 'resync') return l.say({t:'state', rev:this.rev, d:this.state});
    if (m.t !== 'do') return;
    let answer = this.done.get(m.id);                       // a repeat gets the first answer, and doesn't run again
    if (!answer) {
      const f = Object.hasOwn(ACTIONS, m.a) && ACTIONS[m.a];
      try { if (!f) throw new Error('A paired device can\'t do that.'); this.ran.push(m.a); answer = {t:'ok', id:m.id, d:f(this, m.args || {}) ?? {}}; }
      catch (e) { answer = {t:'no', id:m.id, why:e.message}; }
      this.done.set(m.id, answer);
    }
    l.say(answer);
  }
}
const the = (box, id, what) => { if (!Object.hasOwn(box, id)) throw new Error(`No such ${what}.`); return box[id]; };
const say = (w, id, who, side, text) => w.change(s => { const m = {who, side, text, at:now()}; (w.rooms[id] ||= []).push(m); Object.assign(s.verse.rooms[id], {at:m.at, count:w.rooms[id].length, last:m}); });
/** A help request goes a step further, and its conversation says so. */
const step = (w, box, req, status) => w.change(s => { const x = s.verse[box][req], r = s.verse.rooms[x.room]; Object.assign(x, {status, done:now()}); if (r) Object.assign(r, {n:(r.n || 0) + 1, at:now()}); });
const later = (w, f) => { if (w.reply) setTimeout(f, w.reply); };

/** Everything a paired device may ask for. Anything else is refused. */
export const ACTIONS = {
  messages: (w, a) => { the(w.state.tasks, a.tid, 'task'); return {messages:w.messages[a.tid].filter(m => m.ts > (a.since || 0))}; },
  image: () => ({type:'image/png', size:atob(PNG).length, b64:PNG}),
  thread: (w, a) => {
    the(w.state.verse.rooms, a.id, 'conversation'); const v = w.state.verse, out = (w.rooms[a.id] || []).map(m => ({k:'say', ...m}));
    for (const [req, h] of Object.entries(v.help)) if (h.room === a.id) {
      out.push({k:'help', req, side:'them', brief:h.brief, files:h.files, status:h.status, at:h.at});
      if (h.status !== 'new') out.push({k:'step', req, side:'us', status:h.status, at:h.done || h.at, last:true});
    }
    for (const [req, x] of Object.entries(v.asks)) if (x.room === a.id) {
      out.push({k:'help', req, side:'us', brief:x.brief, files:['greet.py'], status:x.status, at:x.at});
      out.push({k:'step', req, side:'them', status:'done', at:x.at + 600, summary:x.summary, files:x.result_files, mine:true, last:x.status === 'done'});
      if (x.status !== 'done') out.push({k:'step', req, side:'us', at:x.done, mine:true, ...(x.status === 'sent' ? {status:'back', comment:x.comment} : {status:x.status, last:true})});
    }
    return {n:v.rooms[a.id].n || 0, entries:out.sort((x, y) => x.at - y.at).slice(-(a.most || 60))};
  },
  room: (w, a) => { the(w.state.verse.rooms, a.id, 'conversation'); return {messages:(w.rooms[a.id] || []).filter(m => m.at > (a.since || 0))}; },
  result: (w, a) => the(w.results, a.req, 'result'),
  'task.start': (w, a) => {
    const id = 't' + rid(), ts = now();
    w.messages[id] = [{sender:'USER', target:'TEAM', kind:'TASK', body:a.goal, ts}];
    w.change(s => { s.tasks[id] = {goal:a.goal, status:'RUNNING', lead:'Claude', kind:'work', created_at:ts, last:ts, active:['Claude']}; });
    later(w, () => w.write(id, 'Claude', 'USER', 'DONE', 'This is sample data, so nothing was done. With your own swarm, the answer shows up here.', {status:'DONE', active:[], result:'Sample data: nothing was done.'}));
    return {task_id:id};
  },
  'task.write': (w, a) => {
    the(w.state.tasks, a.tid, 'task'); w.write(a.tid, 'USER', 'TEAM', 'FOLLOWUP', a.text, {asking:null, status:'RUNNING'});
    later(w, () => w.write(a.tid, w.state.tasks[a.tid].lead, 'USER', 'REPLY', 'Thanks, I\'ll use that. (Sample data: nobody is really working.)'));
  },
  'task.pause': (w, a) => { the(w.state.tasks, a.tid, 'task'); w.write(a.tid, 'ORCHESTRATOR', 'USER', 'PAUSED', 'Paused', {status:'PAUSED'}); },
  'task.resume': (w, a) => { the(w.state.tasks, a.tid, 'task'); w.write(a.tid, 'ORCHESTRATOR', 'USER', 'RESUMED', 'Resumed', {status:'RUNNING'}); },
  'task.cancel': (w, a) => { the(w.state.tasks, a.tid, 'task'); w.write(a.tid, 'ORCHESTRATOR', 'USER', 'CANCELLED', 'Cancelled', {status:'CANCELLED', active:[], asking:null}); },
  'run.allow': (w, a) => { const {tid} = the(w.state.runs, a.rid, 'command'); w.change(s => { delete s.runs[a.rid]; }); w.write(tid, 'Codex', 'USER', 'REPLY', 'Thanks. The slowest test waits 8 seconds for a server. (Sample data.)'); },
  'run.deny': (w, a) => { const {tid} = the(w.state.runs, a.rid, 'command'); w.change(s => { delete s.runs[a.rid]; }); w.write(tid, 'Codex', 'USER', 'REPLY', 'All right, I\'ll look at it without running anything. (Sample data.)'); },
  'site.allow': (w, a) => { the(w.state.sites, a.host, 'site'); w.change(s => { delete s.sites[a.host]; }); return {output:`${a.host} may be reached for an hour.`}; },
  'site.deny': (w, a) => { the(w.state.sites, a.host, 'site'); w.change(s => { delete s.sites[a.host]; }); return {output:`${a.host} stays refused.`}; },
  'verse.accept': (w, a) => { const q = the(w.state.verse.requests, a.id, 'request'); w.change(s => { delete s.verse.requests[a.id]; s.verse.friends[a.id] = {name:q.name, color:q.color, online:true}; }); return {output:`You're connected with ${q.name}.`}; },
  'verse.decline': (w, a) => { the(w.state.verse.requests, a.id, 'request'); w.change(s => { delete s.verse.requests[a.id]; }); return {output:'Declined.'}; },
  'invite.accept': (w, a) => { the(w.state.verse.invites, a.id, 'invite'); w.change(s => { delete s.verse.invites[a.id]; }); return {output:'Asked them to connect.'}; },
  'invite.decline': (w, a) => { the(w.state.verse.invites, a.id, 'invite'); w.change(s => { delete s.verse.invites[a.id]; }); return {output:'Ignored.'}; },
  'help.accept': (w, a) => { the(w.state.verse.help, a.req, 'request'); step(w, 'help', a.req, 'working'); return {output:'Accepted: your swarm is on it.'}; },
  'help.decline': (w, a) => { the(w.state.verse.help, a.req, 'request'); step(w, 'help', a.req, 'declined'); return {output:'Declined.'}; },
  'ask.apply': (w, a) => { the(w.state.verse.asks, a.req, 'result'); step(w, 'asks', a.req, 'applied'); return {output:'Applied 2 files. (Sample data.)'}; },
  'ask.dismiss': (w, a) => { the(w.state.verse.asks, a.req, 'result'); step(w, 'asks', a.req, 'dismissed'); return {output:'Dismissed.'}; },
  'ask.back': (w, a) => { const x = the(w.state.verse.asks, a.req, 'result'); w.change(() => { x.comment = a.comment; }); step(w, 'asks', a.req, 'sent'); return {output:`Sent back to ${x.friend_name}. (Sample data.)`}; },
  'room.start': (w, a) => { the(w.state.verse.friends, a.friend, 'friend'); const id = 'c' + rid(); w.rooms[id] = []; w.change(s => { s.verse.rooms[id] = {friend:a.friend, topic:a.topic, at:now(), count:0}; }); return {room:id}; },
  'room.say': (w, a) => {
    the(w.state.verse.rooms, a.id, 'conversation'); say(w, a.id, '🧑 You', 'us', a.text);
    later(w, () => say(w, a.id, 'Goose', 'them', 'Good point. (Sample data: nobody is really there.)'));
  },
};

/** A transport (see corvax.js) that leads to a sample swarm on the same page. */
export class Loop {
  constructor(swarm) { this.swarm = swarm; this.onstate = this.ondata = () => {}; }
  start() { this.line = this.swarm.connect(d => queueMicrotask(() => this.ondata(d))); this.onstate('connected'); }
  stop() { this.line?.gone(); this.line = null; }
  wake() {}
  send(d) { if (!this.line) return false; this.line.got(d); return true; }
}
