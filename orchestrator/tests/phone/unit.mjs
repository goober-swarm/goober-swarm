// Run by test_phone_app.py: node unit.mjs. The messages and the CORVAX bridge, without a browser.
import assert from 'node:assert/strict';
import {Device, merge} from '../../static/phone/device.js';
import {Bridge} from '../../static/phone/corvax.js';
import {ACTIONS, Loop, SampleSwarm, diff} from '../../static/phone/sample.js';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const until = async (f, what) => { for (let i = 0; i < 300; i++) { if (f()) return; await sleep(5); } assert.fail('never: ' + what); };
function device(swarm, saved = {name:'Phone'}, wait = 200) {
  const link = new Loop(swarm), d = new Device(link, {saved, save() {}, wait}), seen = [];
  d.onphase = (p, i) => seen.push(i ? `${p}:${i}` : p); d.onstate = s => { d.now = s; };
  return {d, link, seen, saved};
}
const tests = {
  'changes add up to the same state'() {
    const a = {x:1, l:[1, 2], o:{p:1, q:{r:2}}, gone:{y:1}}, b = {x:2, l:[2], o:{p:1, q:{s:3}}, n:{z:[{}]}};
    assert.deepEqual(merge(a, diff(a, b)), b); assert.deepEqual(diff(a, a), {});
  },
  async 'pairing: code, allow, and the secret is dropped'() {
    const w = new SampleSwarm({paired:false}); w.secrets.add('s'.repeat(20));
    const {d, seen, saved} = device(w, {name:'Phone', secret:'s'.repeat(20)});
    d.start(); await until(() => d.phase === 'waiting', 'waiting');
    assert.equal(d.state, null, 'nothing is sent before the owner allowed it');
    w.allow(); await until(() => d.now, 'state');
    assert.deepEqual(seen, ['greeting', 'waiting:4821', 'online']);
    assert.equal(saved.secret, undefined); assert.equal(saved.paired, true);
  },
  async 'a wrong link, a refusal, a removed device, other versions'() {
    for (const [make, act, end] of [
      [() => new SampleSwarm({paired:false}), () => {}, 'expired'],
      [() => { const w = new SampleSwarm({paired:false}); w.secrets.add('x'); return w; }, w => w.deny(), 'denied'],
      [() => new SampleSwarm(), w => w.remove(), 'unknown'],
      [() => new SampleSwarm({version:2}), () => {}, 'update'], [() => new SampleSwarm({version:0}), () => {}, 'update'],
    ]) {
      const w = make(), {d} = device(w, {name:'Phone', secret:'x'}); d.start(); await sleep(5); act(w); await until(() => d.phase === end, end);
    }
  },
  async 'the last word stays, while the connection comes and goes'() {
    const w = new SampleSwarm(), {d, link} = device(w); d.start(); await until(() => d.now, 'state'); w.remove(); await until(() => d.phase === 'unknown', 'unknown');
    for (const s of ['offline', 'connecting', 'closed', 'connected']) { link.onstate(s); assert.equal(d.phase, 'unknown'); }
    link.onstate('absent'); assert.equal(d.phase, 'absent', 'but the person hears when CORVAX is gone');
    const {d:late} = device(new SampleSwarm({paired:false}), {name:'Phone', secret:'x'}); late.got({t:'unknown'}); assert.equal(late.phase, 'expired', 'a link nobody waits for');
  },
  async 'a long history comes in parts, and a message is measured in bytes'() {
    const {d} = device(new SampleSwarm()); d.do = async (a, {since}) => ({messages:[{ts:since + 1}], more:since < 3});
    assert.deepEqual((await d.messages('t', 1)).map(m => m.ts), [2, 3, 4]);
    await assert.rejects(device(new SampleSwarm()).d.do('task.start', {goal:'ø'.repeat(130000)}), /too long/);
  },
  async 'after a gap only the changes come, and nothing is missing or doubled'() {
    const w = new SampleSwarm({reply:0}), {d, link} = device(w); d.start(); await until(() => d.now, 'state');
    link.stop(); w.write('t1', 'Claude', 'USER', 'REPLY', 'while you were away');
    const got = []; const f = link.ondata; link.ondata = x => { got.push(JSON.parse(x)); f(x); };
    link.start(); await until(() => got.some(m => m.t === 'state'), 'changes');
    assert.ok(got.find(m => m.t === 'state').base); assert.deepEqual(d.state, JSON.parse(JSON.stringify(w.state)));
    d.got({t:'state', base:'nonsense', rev:'z', d:{tasks:null}});            // a change on top of something we never had
    await sleep(5); assert.deepEqual(d.state, JSON.parse(JSON.stringify(w.state)));
  },
  async 'an action whose answer was lost runs once'() {
    const w = new SampleSwarm({reply:0}), {d, link} = device(w); d.start(); await until(() => d.now, 'state');
    const f = link.ondata; link.ondata = () => {};                             // flight mode: it arrives, the answer doesn't
    const p = d.do('task.write', {tid:'t1', text:'hello'}, 'same-id');
    link.stop(); link.ondata = f; link.start();
    await p; assert.equal(w.ran.filter(a => a === 'task.write').length, 1);
    assert.equal(w.messages.t1.filter(m => m.body === 'hello').length, 1);
  },
  async 'no answer: lost, and the same id can be tried again'() {
    const w = new SampleSwarm({reply:0}), {d, link} = device(w, {name:'P'}, 30); d.start(); await until(() => d.now, 'state');
    link.stop(); const e = await d.do('task.write', {tid:'t1', text:'x'}, 'i1').then(() => null, e => e); assert.equal(e.lost, true);
    link.start(); await d.do('task.write', {tid:'t1', text:'x'}, 'i1'); assert.equal(w.ran.filter(a => a === 'task.write').length, 1);
  },
  async 'what a device may not do is refused'() {
    const w = new SampleSwarm(), {d} = device(w); d.start(); await until(() => d.now, 'state');
    for (const a of ['run.always', 'task.delete', 'settings', 'verse.remove', 'constructor', '__proto__']) await assert.rejects(d.do(a), /can't do that/);
    assert.ok(!Object.keys(ACTIONS).some(a => /delete|always|setting|remove/.test(a)));
    await assert.rejects(d.do('task.write', {tid:'t1', text:'x'.repeat(1e6)}), /too long/);
  },
  async 'the CORVAX bridge: every answer, coming back, and no app'() {
    const all = []; class Socket {
      constructor() { this.readyState = 0; this.sent = []; all.push(this); }
      up() { this.readyState = 1; this.onopen(); } send(x) { this.sent.push(JSON.parse(x)); } say(m) { this.onmessage({data:JSON.stringify(m)}); }
      close() { if (this.readyState < 3) { this.readyState = 3; this.onclose?.(); } }
    }
    const saved = {to:'a'.repeat(52)}, b = new Bridge({saved, save() {}, ap:'goober-app/1', page:'p', Socket}), seen = [], data = [];
    b.onstate = s => seen.push(s); b.ondata = d => data.push(d);
    b.start(); all[0].close(); assert.equal(b.state, 'absent'); assert.equal(b.send('x'), false);
    b.wake(); const w = all[1]; w.up();                                         // back in front: tried at once
    assert.equal(w.sent[0].t, 'hello'); assert.match(w.sent[0].ask, /^[0-9a-f]{32}$/); assert.equal(w.sent[0].token, undefined);
    w.say({t:'ask'}); w.close(); assert.equal(b.state, 'ask');                  // the phone hid us while CORVAX asked
    b.wake(); all[2].up(); assert.equal(all[2].sent[0].ask, w.sent[0].ask, 'the same question');
    const c = all[2]; c.say({t:'grant', token:'T'}); assert.equal(saved.token, 'T');
    c.say({t:'state', state:'connecting'}); c.say({t:'state', state:'connected'}); c.say({t:'state', state:'connected'});
    assert.equal(seen.filter(s => s === 'connected').length, 2, 'every new connection is told');
    assert.equal(b.send('hi'), true); assert.deepEqual(c.sent.at(-1), {t:'send', id:1, d:'hi'});
    c.say({t:'data', d:'yo'}); c.onmessage({data:'not json'}); assert.deepEqual(data, ['yo']);
    c.say({t:'state', state:'offline'}); assert.equal(b.state, 'offline'); c.say({t:'state', state:'refused'}); assert.equal(b.state, 'closed');
    b.wake(); assert.equal(c.sent.at(-1).t, 'ping'); await sleep(2100); assert.equal(all.length, 4, 'a silent connection is replaced');
    all[3].up(); assert.equal(all[3].sent[0].token, 'T'); assert.match(all[3].sent[0].ask, /^[0-9a-f]{32}$/, 'CORVAX refuses a hello without it');
    all[3].say({t:'removed'}); assert.equal(b.state, 'removed'); assert.equal(saved.token, undefined);
    b.wake(); assert.equal(all.length, 4, 'it waits for the person');
    b.stop(); b.start(); all[4].up(); all[4].say({t:'replaced'}); assert.equal(b.state, 'replaced');
    b.wake(); assert.equal(all.length, 6, 'the person came back to this one'); b.stop();
  },
};
for (const [name, f] of Object.entries(tests)) { try { await f(); console.log('ok', name); } catch (e) { console.error('FAILED', name, e); process.exitCode = 1; } }
