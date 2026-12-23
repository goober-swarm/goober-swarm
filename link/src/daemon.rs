//! The Gooberverse daemon: a dumb, careful pipe between this swarm's orchestrator and other swarms.
//!
//! It runs in the VM as a locked-down service (its own goober-link user) and keeps ONE connection to the orchestrator
//! over the Unix socket /run/goober/link.sock (#35; the orchestrator accepts only this user's UID), which owns all
//! state and decisions (who is a friend, which invites are valid, what is lent). The daemon:
//!   - answers iroh connections on ALPN goober/verse/1, but only forwards messages from friends, plus "knock"
//!     messages (someone using an invite link; the orchestrator checks the invite's secret), rate-limited.
//!     The orchestrator's answer to each forwarded message goes back to the sender as the reply;
//!   - sends messages the orchestrator asks it to send (to a friend's ID, or to an invite ticket when joining);
//!   - pings every friend every 30s and reports online / direct-or-relay / round trip.
//!   - joins the public plaza when the orchestrator says so (plaza.rs: signed messages over iroh-gossip).
//!   - post (post.rs): when a friend can't be reached, a message given a "post" address goes into their CORVAX post
//!     boxes; what arrives by post is handled like an iroh message (friends, or knocks).
//!   - lets the owner's paired devices in, on a CORVAX address of its own (devices.rs, with its messages).
//! It never runs anything it receives. Messages are JSON, one per bi-directional QUIC stream, at most 256 KiB.
//!
//! Protocol (one JSON object per line, at most MAX_LINE bytes; the same messages the earlier websocket carried):
//!   daemon -> orchestrator: {"t":"hello","id","ticket","cx"?:{"a","x"}} | {"t":"cx","a","x"} | {"t":"resolved","ref","ok","id","x","error"} | {"t":"msg","from","body"} | {"t":"peer","id","online","path"}
//!                           | {"t":"sent","ref","ok","reply","peer","error"?}
//!                           | {"t":"plaza_state","on","neighbors"} | {"t":"plaza_msg","from","ts","body"} | {"t":"plaza_sent","ref","ok"}
//!   orchestrator -> daemon: {"t":"friends","ids":[...]} (friends, plus swarms we asked to join)
//!                           | {"t":"verdict","ref","reply"} (answer to a knock; the daemon passes it back) | {"t":"send","ref","to": ID or ticket,"body","post"?:{"a","x"}}
//!                           | {"t":"resolve","ref","a"} (an invite's CORVAX address -> iroh ID and x key)
//!                           | {"t":"plaza","on"} | {"t":"plaza_say","ref","body"}
use std::{
    collections::{HashMap, HashSet},
    str::FromStr,
    sync::Arc,
    time::{Duration, Instant},
};

use anyhow::{anyhow, Result};
use futures_util::{SinkExt, StreamExt};
use iroh::{
    endpoint::Connection,
    protocol::{AcceptError, ProtocolHandler, Router},
    Endpoint, EndpointAddr, EndpointId, SecretKey,
};
use iroh_tickets::endpoint::EndpointTicket;
use serde_json::{json, Value};
use tokio::sync::{mpsc, oneshot, watch, Mutex};
use tokio::net::UnixStream;
use tokio_util::codec::{FramedRead, FramedWrite, LinesCodec};

/// Longest line either side accepts: messages are at most 256 KiB of JSON (matches the orchestrator's MAX_LINE).
const MAX_LINE: usize = 1024 * 1024;

use crate::{corvax::Corvax, devices::Devices, net, path_of, plaza::Plaza, post::{Arrived, Post}, VERSE_ALPN};

const MAX_MSG: usize = 256 * 1024;
const PING_EVERY: Duration = Duration::from_secs(30);
const KNOCKS_PER_MIN: usize = 10;

struct Shared {
    ep: Endpoint,
    friends: Mutex<HashSet<EndpointId>>,
    /// The orchestrator has told us who our friends are. Until then nobody can be judged: post waits, and a swarm that
    /// connects gets no answer, so it leaves its message in our post box.
    ready: watch::Sender<bool>,
    conns: Mutex<HashMap<EndpointId, Connection>>,
    to_orch: mpsc::UnboundedSender<String>,
    knocks: Mutex<Vec<Instant>>,
    verdicts: Mutex<HashMap<u64, oneshot::Sender<Value>>>,   // knocks waiting for the orchestrator's answer
    next_ref: std::sync::atomic::AtomicU64,
    plaza: Arc<Plaza>,
    post: Mutex<Option<Arc<Post>>>,
    devices: std::sync::OnceLock<Arc<Devices>>,
}

impl Shared {
    fn tell(&self, v: Value) { let _ = self.to_orch.send(v.to_string()); }

    async fn dial(&self, addr: EndpointAddr) -> Result<Connection> {
        let id = addr.id;
        let c = tokio::time::timeout(Duration::from_secs(20), self.ep.connect(addr, VERSE_ALPN)).await
            .map_err(|_| anyhow!("timed out connecting"))?
            .map_err(|e| anyhow!("connect: {e}"))?;
        self.conns.lock().await.insert(id, c.clone());
        Ok(c)
    }

    /// Send one JSON message and wait for the peer's JSON reply.
    async fn request(&self, addr: EndpointAddr, body: &Value) -> Result<Value> {
        let kept = self.conns.lock().await.get(&addr.id).filter(|c| c.close_reason().is_none()).cloned();
        if let Some(c) = kept {
            match Self::ask(&c, body).await {
                // They were closing it just then (after a refusal, or a restart): use a new one. If they did get the
                // message, they get it twice, and their orchestrator knows it by its ID.
                Err(_) if c.close_reason().is_some() => {}
                done => return done,
            }
        }
        Self::ask(&self.dial(addr).await?, body).await
    }
    async fn ask(c: &Connection, body: &Value) -> Result<Value> {
        let (mut send, mut recv) = c.open_bi().await?;
        send.write_all(body.to_string().as_bytes()).await?;
        send.finish()?;
        let reply = tokio::time::timeout(Duration::from_secs(20), recv.read_to_end(MAX_MSG)).await
            .map_err(|_| anyhow!("no reply"))??;
        Ok(serde_json::from_slice(&reply).unwrap_or(json!({})))
    }

    /// Hand a message to the orchestrator and wait for its answer (a refusal if it stays silent).
    async fn ask_orch(&self, from: &EndpointId, body: Value) -> Value {
        let r = self.next_ref.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let (tx, rx) = oneshot::channel();
        self.verdicts.lock().await.insert(r, tx);
        self.tell(json!({"t": "msg", "from": from.to_string(), "body": body, "ref": r}));
        let v = tokio::time::timeout(Duration::from_secs(10), rx).await;
        self.verdicts.lock().await.remove(&r);
        v.ok().and_then(|x| x.ok()).unwrap_or(json!({"t": "refused", "why": "the swarm didn't answer"}))
    }

    async fn knock_allowed(&self) -> bool {
        let mut k = self.knocks.lock().await;
        k.retain(|t| t.elapsed() < Duration::from_secs(60));
        if k.len() >= KNOCKS_PER_MIN { return false; }
        k.push(Instant::now());
        true
    }
}

#[derive(Clone)]
struct Verse(Arc<Shared>);

impl std::fmt::Debug for Verse {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("Verse") }
}

impl ProtocolHandler for Verse {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> {
        let s = &self.0;
        let from = conn.remote_id();
        loop {
            let Ok((mut send, mut recv)) = conn.accept_bi().await else { break };
            let Ok(raw) = recv.read_to_end(MAX_MSG).await else { break };
            let body: Value = serde_json::from_slice(&raw).unwrap_or(json!(null));
            let kind = body.get("t").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if !*s.ready.borrow() { break }
            let friend = s.friends.lock().await.contains(&from);
            let reply = if kind == "ping" {
                json!({"t": "pong"})                       // presence: answered here, never forwarded
            } else if kind == "knock" && !friend {
                if s.knock_allowed().await { s.ask_orch(&from, body).await }
                else { json!({"t": "refused", "why": "too many requests; try again in a minute"}) }
            } else if friend {
                s.ask_orch(&from, body).await
            } else {
                json!({"t": "refused", "why": "not a friend of this swarm"})
            };
            if send.write_all(reply.to_string().as_bytes()).await.is_err() || send.finish().is_err() { break; }
            if !friend && kind != "knock" && kind != "ping" {
                let _ = tokio::time::timeout(Duration::from_secs(5), send.stopped()).await;   // closing now would lose the reply
                break;
            }
        }
        Ok(())
    }
}

fn parse_target(to: &str) -> Result<EndpointAddr> {
    if let Ok(id) = EndpointId::from_str(to) { return Ok(id.into()); }
    Ok(EndpointTicket::from_str(to).map_err(|e| anyhow!("not an ID or ticket: {e}"))?.into())
}

async fn handle_orch(s: Arc<Shared>, text: String) {
    let Ok(mut v) = serde_json::from_str::<Value>(&text) else { return };
    if s.devices.get().is_some_and(|d| d.handle(&mut v)) { return }
    match v.get("t").and_then(|t| t.as_str()) {
        Some("friends") => {
            let ids: HashSet<EndpointId> = v.get("ids").and_then(|a| a.as_array()).into_iter().flatten()
                .filter_map(|x| x.as_str().and_then(|x| EndpointId::from_str(x).ok())).collect();
            let mut conns = s.conns.lock().await;
            conns.retain(|id, c| { let keep = ids.contains(id); if !keep { c.close(0u32.into(), b"unfriended"); } keep });
            *s.friends.lock().await = ids;
            s.ready.send_replace(true);
        }
        Some("verdict") => {
            if let Some(r) = v.get("ref").and_then(|r| r.as_u64()) {
                if let Some(tx) = s.verdicts.lock().await.remove(&r) {
                    let _ = tx.send(v.get("reply").cloned().unwrap_or(json!({"t": "refused"})));
                }
            }
        }
        Some("plaza") => {
            let on = v.get("on").and_then(|x| x.as_bool()).unwrap_or(false);
            let p = s.plaza.clone();
            tokio::spawn(async move { p.set(on).await });
        }
        Some("plaza_say") => {
            let r = v.get("ref").cloned().unwrap_or(json!(null));
            let body = v.get("body").cloned().unwrap_or(json!({}));
            tokio::spawn(async move {
                match s.plaza.say(body).await {
                    Ok(()) => s.tell(json!({"t": "plaza_sent", "ref": r, "ok": true})),
                    Err(e) => s.tell(json!({"t": "plaza_sent", "ref": r, "ok": false, "error": e.to_string()})),
                }
            });
        }
        Some("send") => {
            let r = v.get("ref").cloned().unwrap_or(json!(null));
            let to = v.get("to").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let body = v.get("body").cloned().unwrap_or(json!({}));
            let post_to = v.get("post").cloned();
            tokio::spawn(async move {
                let addr = parse_target(&to);
                let peer = addr.as_ref().map(|a| a.id.to_string()).unwrap_or_default();
                let res = match addr { Ok(a) => s.request(a, &body).await, Err(e) => Err(e) };
                match res {
                    Ok(reply) => s.tell(json!({"t": "sent", "ref": r, "ok": true, "reply": reply, "peer": peer})),
                    Err(e) => {
                        // Not reachable now: leave it in their post boxes, when we know their CORVAX keys.
                        let post = s.post.lock().await.clone();
                        let (a, x) = (post_to.as_ref().and_then(|p| p.get("a")).and_then(|x| x.as_str()).unwrap_or(""),
                                      post_to.as_ref().and_then(|p| p.get("x")).and_then(|x| x.as_str()).unwrap_or(""));
                        match post {
                            Some(p) if !a.is_empty() => match p.send(a, x, &body).await {
                                Ok(()) => s.tell(json!({"t": "sent", "ref": r, "ok": true, "reply": {"t": "ok", "posted": true}, "peer": peer})),
                                Err(e2) => s.tell(json!({"t": "sent", "ref": r, "ok": false, "error": format!("{e}; post: {e2}")})),
                            },
                            _ => s.tell(json!({"t": "sent", "ref": r, "ok": false, "error": e.to_string()})),
                        }
                    }
                }
            });
        }
        Some("resolve") => {
            let r = v.get("ref").cloned().unwrap_or(json!(null));
            let a = v.get("a").and_then(|x| x.as_str()).unwrap_or("").to_string();
            tokio::spawn(async move {
                let post = s.post.lock().await.clone();
                let res = match post { Some(p) => p.resolve(&a).await, None => Err(anyhow!("CORVAX isn't connected yet")) };
                match res {
                    Ok((id, x)) => s.tell(json!({"t": "resolved", "ref": r, "ok": true, "id": id.to_string(), "x": x})),
                    Err(e) => s.tell(json!({"t": "resolved", "ref": r, "ok": false, "error": e.to_string()})),
                }
            });
        }
        _ => {}
    }
}

/// Our CORVAX side (post boxes, invite address): retried until an anchor answers. Arrivals are handled like iroh
/// messages: a friend's goes to the orchestrator, a knock only within the knock rate limit, anything else is dropped.
async fn start_post(s: Arc<Shared>, key: SecretKey) {
    let (tx, mut rx) = mpsc::unbounded_channel::<Arrived>();
    let tell: Arc<dyn Fn(Arrived) + Send + Sync> = Arc::new(move |a| { let _ = tx.send(a); });
    let mut wait = 5;
    loop {
        let started = match Corvax::new() { Ok(cx) => Post::start(key.clone(), &cx, tell.clone()).await, Err(e) => Err(e) };
        match started {
            Ok(p) => {
                s.tell(json!({"t": "cx", "a": p.address(), "x": p.x_hex()}));
                eprintln!("gooberverse: post address {}", p.address());
                *s.post.lock().await = Some(p);
                break;
            }
            Err(e) => { eprintln!("gooberverse: CORVAX: {e}; retrying in {wait}s"); tokio::time::sleep(Duration::from_secs(wait)).await; wait = (wait * 2).min(600); }
        }
    }
    let _ = s.ready.subscribe().wait_for(|r| *r).await;
    while let Some(a) = rx.recv().await {
        let kind = a.body.get("t").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let friend = s.friends.lock().await.contains(&a.from);
        if friend || (kind == "knock" && s.knock_allowed().await) {
            let mut body = a.body;
            if let Some(o) = body.as_object_mut() { o.insert("by_post".into(), json!(true)); }
            let s2 = s.clone();
            tokio::spawn(async move { s2.ask_orch(&a.from, body).await; });
        }
    }
}

/// Ping every friend; report who is online and how we reach them.
async fn presence(s: Arc<Shared>) {
    loop {
        let ids: Vec<EndpointId> = s.friends.lock().await.iter().cloned().collect();
        for id in ids {
            let s = s.clone();
            tokio::spawn(async move {
                let t = Instant::now();
                let ok = s.request(id.into(), &json!({"t": "ping"})).await.is_ok();
                let path = if ok { s.conns.lock().await.get(&id).map(path_of).unwrap_or_default() } else { String::new() };
                if !ok { s.conns.lock().await.remove(&id); }
                s.tell(json!({"t": "peer", "id": id.to_string(), "online": ok, "path": path,
                              "rtt_ms": if ok { t.elapsed().as_millis() as u64 } else { 0 }}));
            });
        }
        tokio::time::sleep(PING_EVERY).await;
    }
}

pub async fn run(key: SecretKey, socket: String) -> Result<()> {
    let ep = net::endpoint(&key, vec![VERSE_ALPN.to_vec(), iroh_gossip::ALPN.to_vec()]).await?;
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    let gossip = iroh_gossip::Gossip::builder().spawn(ep.clone());
    let ptx = tx.clone();
    let plaza = Arc::new(Plaza::new(gossip.clone(), key.clone(), Arc::new(move |v: Value| { let _ = ptx.send(v.to_string()); })));
    let s = Arc::new(Shared { ep: ep.clone(), friends: Mutex::new(HashSet::new()), ready: watch::Sender::new(false), conns: Mutex::new(HashMap::new()),
                              to_orch: tx, knocks: Mutex::new(Vec::new()), verdicts: Mutex::new(HashMap::new()),
                              next_ref: std::sync::atomic::AtomicU64::new(1), plaza, post: Mutex::new(None), devices: Default::default() });
    let _router = Router::builder(ep.clone()).accept(VERSE_ALPN, Verse(s.clone()))
        .accept(iroh_gossip::ALPN, gossip.clone()).spawn();
    tokio::spawn(presence(s.clone()));
    tokio::spawn(start_post(s.clone(), key.clone()));
    let dtx = s.to_orch.clone();
    match Devices::start(&key, Arc::new(move |v: Value| { let _ = dtx.send(v.to_string()); })).await {
        Ok(d) => { let _ = s.devices.set(d); }
        Err(e) => eprintln!("devices: {e}; the phone app can't connect"),       // the Gooberverse works without
    }
    eprintln!("gooberverse: id {}", ep.id());

    // Keep the orchestrator connection up (it restarts on every code change): reconnect every 3s.
    loop {
        match UnixStream::connect(&socket).await {
            Ok(stream) => {
                eprintln!("gooberverse: connected to the orchestrator");
                let (rd, wr) = stream.into_split();
                let mut wrx = FramedRead::new(rd, LinesCodec::new_with_max_length(MAX_LINE));
                let mut wtx = FramedWrite::new(wr, LinesCodec::new_with_max_length(MAX_LINE));
                let cx = s.post.lock().await.as_ref().map(|p| json!({"a": p.address(), "x": p.x_hex()}));
                let hello = json!({"t": "hello", "id": ep.id().to_string(), "ticket": EndpointTicket::new(ep.addr()).to_string(), "cx": cx});
                if wtx.send(hello.to_string()).await.is_err() { continue; }
                if let Some(d) = s.devices.get() { if wtx.send(d.hello().to_string()).await.is_err() { continue; } }
                loop {
                    tokio::select! {
                        out = rx.recv() => match out {
                            // serde_json never emits a raw newline, so each message stays one line
                            Some(t) => if wtx.send(t).await.is_err() { break },
                            None => return Ok(()),
                        },
                        inc = wrx.next() => match inc {
                            Some(Ok(t)) => handle_orch(s.clone(), t).await,
                            _ => break,   // closed, too long, or not UTF-8
                        },
                    }
                }
                if let Some(d) = s.devices.get() { d.away(); }
                eprintln!("gooberverse: orchestrator connection lost; retrying");
            }
            Err(_) => {}
        }
        tokio::time::sleep(Duration::from_secs(3)).await;
    }
}
