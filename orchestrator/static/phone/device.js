// A paired device's side of `goober-app/1`, the messages between the phone app and a swarm. They are described in
// docs-src/phone-app.md, and sample.js answers them the way a swarm does. This file knows nothing about how the
// messages travel (corvax.js does) or how they look (screens.js does).
export const VERSION = 1;
const WAIT = 15000, PIECE = 262144, LONGEST = 250000;      // bytes in one message; the swarm takes 256 KiB
// An SVG is only ever shown in an <img>, where its scripts don't run.
const MEDIA = /^(image\/(png|jpeg|webp|gif|svg\+xml)|video\/(mp4|webm|quicktime)|audio\/(mpeg|wav|ogg|mp4|aac|flac))$/;
const OVER = ['denied', 'expired', 'unknown'];               // the swarm's last word: it closes the connection next
const values = (o, key = 'id') => Object.entries(o || {}).map(([k, v]) => ({...v, [key]:k}));

/** JSON merge patch (RFC 7396): what changed, on top of what we had. */
export function merge(base, patch) {
  if (patch === null || typeof patch !== 'object' || Array.isArray(patch)) return patch;
  const out = base && typeof base === 'object' && !Array.isArray(base) ? {...base} : {};
  for (const [k, v] of Object.entries(patch)) if (v === null) delete out[k]; else out[k] = merge(out[k], v);
  return out;
}

/** What went over the line → what the screens want. */
export function forScreens(s) {
  const v = s.verse;
  return {enabled:s.swarm?.enabled !== false, runs:values(s.runs), sites:values(s.sites, 'host'),
    tasks:values(s.tasks).sort((a, b) => a.created_at - b.created_at),
    verse:{running:v?.running !== false, friends:values(v?.friends), requests:values(v?.requests), invites:values(v?.invites),
      help:values(v?.help, 'req'), asks:values(v?.asks, 'req'), rooms:values(v?.rooms).sort((a, b) => b.at - a.at)
        .map(r => ({...r, friend_name:r.friend_name || v.friends?.[r.friend]?.name || 'A friend'}))}};
}

export class Device {
  can = {control:true, verse:true, about:true};
  onstate = () => {};
  /** The phase the person should know about: the transport's own states, or once connected:
   *  greeting · waiting (info = the short code) · denied · expired · unknown (not paired, or removed) · update (info = app or swarm) · online */
  onphase = () => {};
  constructor(link, {saved, save, wait = WAIT}) {
    Object.assign(this, {link, saved, save, ms:wait, phase:'', state:null, rev:null, open:new Map(), pics:new Map()});
    link.onstate = s => {
      if (s === 'connected') return this.hello();
      if (!(OVER.includes(this.phase) && ['connecting', 'offline', 'closed'].includes(s))) this.set(s);
    };
    link.ondata = d => { let m; try { m = JSON.parse(d); } catch (e) { return; } if (m && typeof m === 'object') this.got(m); };
  }
  set(phase, info) { this.phase = phase; this.onphase(phase, info); }
  start() { this.link.start(); }
  stop() { this.link.stop(); for (const w of this.open.values()) w.lost(); }
  tell(m) { return this.link.send(JSON.stringify(m)); }
  hello() {
    if (!OVER.includes(this.phase)) this.set('greeting');      // else it only asks again, in case it is let in after all
    this.tell({t:'hello', v:VERSION, name:this.saved.name, secret:this.saved.secret, rev:this.rev ?? undefined});
  }
  got(m) {
    if (m.t === 'welcome') {
      this.saved.paired = true; delete this.saved.secret; delete this.saved.until; this.saved.swarm = String(m.swarm?.name || 'Your swarm'); this.save();
      this.set('online');
      for (const w of this.open.values()) w.send();        // what was under way: the same id, so it runs once
    } else if (m.t === 'waiting') this.set('waiting', String(m.code));
    else if (OVER.includes(m.t)) this.set(m.t === 'unknown' && this.saved.secret ? 'expired' : m.t);     // nobody is being paired there
    else if (m.t === 'update') this.set('update', m.side === 'swarm' ? 'swarm' : 'app');
    else if (m.t === 'state') {
      if (m.base !== undefined && m.base !== this.rev) return this.tell({t:'resync'});
      this.state = m.base === undefined ? m.d : merge(this.state, m.d); this.rev = m.rev;
      this.onstate(forScreens(this.state));
    } else if (m.t === 'ok') this.open.get(m.id)?.ok(m.d);
    else if (m.t === 'no') this.open.get(m.id)?.no(new Error(String(m.why || 'The swarm refused it.')));
  }
  /** Asks the swarm to do something. Rejects with `lost` when no answer came: then the same id can be tried again. */
  do(a, args = {}, id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, '0')).join('')) {
    return new Promise((ok, no) => {
      const m = {t:'do', id, a, args};
      if (new TextEncoder().encode(JSON.stringify(m)).length > LONGEST) return no(new Error('That is too long to send.'));
      const done = f => x => { clearTimeout(timer); this.open.delete(id); f(x); };
      const w = {send:() => { if (this.phase === 'online') this.tell(m); }, ok:done(ok), no:done(no)};
      w.lost = () => w.no(Object.assign(new Error('The swarm didn\'t answer.'), {lost:true}));
      const timer = setTimeout(w.lost, this.ms);
      this.open.set(id, w); w.send();
    });
  }
  messages(tid, since) { return this.all('messages', {tid}, since, 'ts'); }
  room(id, since) { return this.all('room', {id}, since, 'at'); }
  /** Many messages come in several answers. */
  async all(a, args, since, at) {
    const out = [];
    for (;;) {
      const d = await this.do(a, {...args, since});
      out.push(...d.messages);
      if (!d.more || !d.messages.length) return out;
      since = d.messages.at(-1)[at];
    }
  }
  /** The end of a conversation, with the help in it. A swarm from before v2.13 only knows its messages. */
  async thread(id, most) {
    if (!this.old) try { return await this.do('thread', {id, most}); } catch (e) { if (e.lost || !/can't do that/.test(e.message)) throw e; this.old = true; }
    return {entries:(await this.room(id, 0)).map(m => ({k:'say', ...m}))};
  }
  result(req) { return this.do('result', {req, changes:true}); }
  /** A picture, video or sound comes in pieces. `onpart` hears how much is here, from 0 to 1. More than `most` bytes: it
   *  stops after the first piece, with the size on the error, so that the person can decide. */
  async image(src, {onpart = () => {}, most = Infinity} = {}) {
    if (this.pics.has(src)) return this.pics.get(src);
    const parts = []; let from = 0, d;
    do {
      d = await this.do('image', {src, from, size:PIECE});
      if (!MEDIA.test(d.type)) throw new Error('Not a picture, video or sound.');
      if (d.size > most) throw Object.assign(new Error('Large'), {size:d.size});
      const b = Uint8Array.from(atob(d.b64), c => c.charCodeAt(0));
      if (!b.length) break;
      parts.push(b); from += b.length; onpart(Math.min(1, from / d.size));
    } while (from < d.size);
    const url = URL.createObjectURL(new Blob(parts, {type:d.type}));
    this.pics.set(src, url); return url;
  }
}
