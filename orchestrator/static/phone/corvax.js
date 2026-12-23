// The way to the swarm: the CORVAX app on this device, over its local bridge (CORVAX SPEC §17).
// This is the only file that knows about CORVAX. Another way to reach a swarm needs the same few things:
//   start(), stop(), wake()        wake: the page is in front again, or the network is back
//   send(text) → false when there is no connection
//   onstate(state), ondata(text)
// States: opening · absent (no app answers) · ask (the person is asked in the app) · refused · busy · removed (the
// app forgot this website) · old (the app doesn't speak our version) · replaced (open in another tab) ·
// connecting · offline (the swarm doesn't answer) · closed (the swarm doesn't let this device in) · connected
export const URL_ = 'ws://127.0.0.1:4799/bridge';
const FINAL = {refused:'refused', busy:'busy', removed:'removed', bad:'old', replaced:'replaced'};
const PEER = {connecting:'connecting', connected:'connected', offline:'offline', refused:'closed'};

export class Bridge {
  /** saved: {to, ask?, token?}; save() is called when it changed. */
  constructor({saved, save, ap, url = URL_, page, Socket = globalThis.WebSocket}) {
    Object.assign(this, {saved, save, ap, url, page, Socket, state:'', ws:null, tries:0, n:0, pong:0});
    this.onstate = this.ondata = () => {};
  }
  set(state) { if (state !== this.state) { this.state = state; this.onstate(state); } }
  start() { if (!this.ws) this.open(); }
  stop() { clearTimeout(this.timer); clearTimeout(this.check); const w = this.ws; this.ws = null; w?.close(); this.state = ''; }
  /** A browser can end a page's connection in the background without saying so: ask, and open a new one if it is silent. */
  wake() {
    if (['refused', 'removed', 'old', 'replaced'].includes(this.state)) return;     // these wait for the person
    if (!this.ws) { clearTimeout(this.timer); this.tries = 0; return this.open(); }
    if (this.ws.readyState !== 1) return;                                           // still opening: the browser may be asking
    const w = this.ws, at = this.pong;
    try { w.send('{"t":"ping"}'); } catch (e) {}
    clearTimeout(this.check);
    this.check = setTimeout(() => { if (this.ws === w && this.pong === at) { this.ws = null; w.close(); this.set('opening'); this.open(); } }, 2000);
  }
  send(d) {
    if (this.state !== 'connected' || this.ws?.readyState !== 1) return false;
    this.ws.send(JSON.stringify({t:'send', id:++this.n, d})); return true;
  }
  open() {
    clearTimeout(this.timer);
    if (!this.saved.ask) {     // every hello needs one, also with a token
      this.saved.ask = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join(''); this.save(); }
    if (!this.state) this.set('opening');
    const w = this.ws = new this.Socket(this.url);
    let up = false, end = false;
    w.onopen = () => {
      if (w !== this.ws) return w.close();
      up = true; this.tries = 0;
      w.send(JSON.stringify({t:'hello', v:1, to:this.saved.to, ap:this.ap, ask:this.saved.ask, token:this.saved.token, page:this.page}));
    };
    w.onclose = () => {
      if (w !== this.ws) return;
      this.ws = null; if (end) return;
      if (!up) this.set('absent'); else if (this.state !== 'ask') this.set('opening');
      this.timer = setTimeout(() => this.open(), Math.min(15000, 1000 * 2 ** this.tries++));
    };
    w.onmessage = e => {
      if (w !== this.ws || typeof e.data !== 'string') return;
      let m; try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.t === 'pong') this.pong++;
      else if (m.t === 'data') this.ondata(m.d);
      else if (m.t === 'ask') this.set('ask');
      else if (m.t === 'grant') { this.saved.token = m.token; this.save(); this.set('connecting'); }
      else if (m.t === 'state' && PEER[m.state]) {
        if (m.state === 'connected') this.state = '';      // each one is a new connection, so always tell
        this.set(PEER[m.state]);
      } else if (FINAL[m.t]) {
        end = true;
        if (m.t === 'refused' || m.t === 'removed') { delete this.saved.token; delete this.saved.ask; this.save(); }
        this.ws = null; this.set(FINAL[m.t]); w.close();
        if (m.t === 'busy') this.timer = setTimeout(() => this.open(), 5000);
      }
    };
  }
}
