//! The Gooberverse daemon: a dumb, careful pipe between this swarm's orchestrator and other swarms.
//!
//! It runs in the VM as a locked-down service (its own goober-link user) and keeps ONE connection to the orchestrator
//! over the Unix socket /run/goober/link.sock (#35; the orchestrator accepts only this user's UID), which owns all
//! state and decisions (who is a friend, which invites are valid, what is lent). The daemon:
//!   - takes connections from other swarms (net.rs: CORVAX, and the older protocol goober/verse/1), but only forwards messages from friends, plus "knock"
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
//!   daemon -> orchestrator: {"t":"hello","id","ticket","cx"?:{"a","x"}} | {"t":"cx","a","x"} | {"t":"resolved","ref","ok","id","x","error"} | {"t":"msg","from","body"} | {"t":"peer","id","online","path","via","rtt_ms"}
//!                           | {"t":"sent","ref","ok","reply","peer","error"?}
//!                           | {"t":"plaza_state","on","neighbors"} | {"t":"plaza_msg","from","ts","body"} | {"t":"plaza_sent","ref","ok"}
//!   msg, peer, sent and plaza_msg also carry "a", that swarm's CORVAX address, once its signature is checked (book.rs).
//!   orchestrator -> daemon: {"t":"friends","ids":[...],"cx"?:{ID:{"a","x"}}} (friends, plus swarms we asked to join; cx: the CORVAX addresses they say they have)
//!                           | {"t":"verdict","ref","reply"} (answer to a knock; the daemon passes it back) | {"t":"send","ref","to": ID, ticket or CORVAX address,"body","post"?:{"a","x"}}
//!                           | {"t":"resolve","ref","a"} (an invite's CORVAX address -> iroh ID and x key)
//!                           | {"t":"plaza","on"} | {"t":"plaza_say","ref","body"}
use std::{
    collections::{HashMap, HashSet},
    sync::Arc,
    time::{Duration, Instant},
};

use anyhow::{anyhow, Result};
use futures_util::{SinkExt, StreamExt};
use iroh::{PublicKey, SecretKey};
use serde_json::{json, Value};
use tokio::sync::{mpsc, oneshot, watch, Mutex, Notify};
use tokio::net::UnixStream;
use tokio_util::codec::{FramedRead, FramedWrite, LinesCodec};

/// Longest line either side accepts: messages are at most 256 KiB of JSON (matches the orchestrator's MAX_LINE).
const MAX_LINE: usize = 1024 * 1024;

use crate::{book::Book, corvax::Corvax, devices::Devices, net::{self, Answer, Links, Target}, plaza::Plaza, post::{Arrived, Post}};

const PING_EVERY: Duration = Duration::from_secs(30);
const KNOCKS_PER_MIN: usize = 10;

struct Shared {
    links: Arc<Links>,
    friends: Mutex<HashSet<PublicKey>>,
    /// The orchestrator has told us who our friends are. Until then nobody can be judged: post waits, and a swarm that
    /// connects gets no answer, so it leaves its message in our post box.
    ready: watch::Sender<bool>,
    /// CORVAX addresses: std's mutex, never held across an await.
    book: Arc<std::sync::Mutex<Book>>,
    /// Something about friends changed: look at them again now.
    look: Notify,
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

    /// Add a swarm's CORVAX address to what we say about it, once it is proven.
    fn with_address(&self, mut v: Value, id: &PublicKey) -> Value {
        if let Some(a) = self.book.lock().unwrap().address(id) { v["a"] = json!(a); }
        v
    }
    fn address(&self, id: &PublicKey) -> Option<String> { self.book.lock().unwrap().address(id).map(String::from) }
    fn proven(&self, id: PublicKey, a: &str) { if self.book.lock().unwrap().prove(id, a) { self.look.notify_one(); } }

    /// The swarm behind a CORVAX address and the key to seal post to, from the address's signed record. None: no record.
    async fn resolve(&self, a: &str) -> Result<Option<(PublicKey, String)>> {
        let post = self.post.lock().await.clone().ok_or_else(|| anyhow!("CORVAX isn't connected yet"))?;
        let found = post.resolve(a).await?;
        if let Some((id, _)) = &found { self.proven(*id, a); }
        Ok(found)
    }

    /// Where a message goes: an iroh ID, a ticket, or a CORVAX address, which also says where to leave post.
    async fn target(&self, to: &str) -> Result<(Target, Option<Value>)> {
        if ::corvax::text::key32(to).is_none() || to.len() != 52 { return Ok((Target::parse(to)?, None)) }
        let listed = |id: Option<PublicKey>| { let b = self.book.lock().unwrap(); id.and_then(|id| Some((id, b.post_key(&id, to)?.to_string()))) };
        let known = self.book.lock().unwrap().swarm(to);
        let (id, x) = match listed(known) {
            Some(k) => k,
            // A record that names another swarm wins from the friends list, and one that is wrong is an error. Only
            // when there is no record at all does the friends list have to do.
            None => match self.resolve(to).await? {
                Some(found) => found,
                None => {
                    let claimed = self.book.lock().unwrap().claimed(to);
                    listed(claimed).ok_or_else(|| anyhow!("no record for that address (yet)"))?
                }
            },
        };
        Ok((id.into(), Some(json!({"a": to, "x": x}))))
    }

    /// Hand a message to the orchestrator and wait for its answer (a refusal if it stays silent).
    async fn ask_orch(&self, from: &PublicKey, body: Value) -> Value {
        let r = self.next_ref.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let (tx, rx) = oneshot::channel();
        self.verdicts.lock().await.insert(r, tx);
        self.tell(self.with_address(json!({"t": "msg", "from": from.to_string(), "body": body, "ref": r}), from));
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

/// A message from another swarm: who may say what.
async fn arrived(s: Arc<Shared>, from: PublicKey, body: Value) -> Answer {
    let kind = body.get("t").and_then(|v| v.as_str()).unwrap_or("");
    if !*s.ready.borrow() { return Answer::Nothing }
    let friend = s.friends.lock().await.contains(&from);
    if kind == "ping" {                                                     // presence: answered here, never forwarded
        let pong = json!({"t": "pong"});
        return if friend { Answer::Reply(pong) } else { Answer::Stranger(pong) }
    }
    if friend { return Answer::Reply(s.ask_orch(&from, body).await) }
    if kind != "knock" { return Answer::Refuse(json!({"t": "refused", "why": "not a friend of this swarm"})) }
    if !s.knock_allowed().await { return Answer::Stranger(json!({"t": "refused", "why": "too many requests; try again in a minute"})) }
    Answer::Stranger(s.ask_orch(&from, body).await)
}

async fn handle_orch(s: Arc<Shared>, text: String) {
    let Ok(mut v) = serde_json::from_str::<Value>(&text) else { return };
    if s.devices.get().is_some_and(|d| d.handle(&mut v)) { return }
    match v.get("t").and_then(|t| t.as_str()) {
        Some("friends") => {
            let ids: HashSet<PublicKey> = v.get("ids").and_then(|a| a.as_array()).into_iter().flatten()
                .filter_map(|x| x.as_str().and_then(|x| x.parse().ok())).collect();
            s.links.close_except(|id| ids.contains(id), "unfriended").await;
            s.book.lock().unwrap().claim(&v["cx"]);
            let mut now = s.friends.lock().await;
            if *now != ids { s.look.notify_one(); }
            *now = ids;
            drop(now);
            tokio::spawn(check_addresses(s.clone()));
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
                let (to, found) = match s.target(&to).await {
                    Ok(t) => t,
                    Err(e) => return s.tell(json!({"t": "sent", "ref": r, "ok": false, "error": e.to_string()})),
                };
                let (peer, post_to) = (to.id(), post_to.or(found));
                let sent = |reply: Value| s.with_address(json!({"t": "sent", "ref": r, "ok": true, "reply": reply, "peer": peer.to_string()}), &peer);
                match s.links.request(to, s.address(&peer).as_deref(), &body).await {
                    Ok(reply) => s.tell(sent(reply)),
                    Err(e) => {
                        // Not reachable now: leave it in their post boxes, when we know their CORVAX keys.
                        let post = s.post.lock().await.clone();
                        let (a, x) = (post_to.as_ref().and_then(|p| p.get("a")).and_then(|x| x.as_str()).unwrap_or(""),
                                      post_to.as_ref().and_then(|p| p.get("x")).and_then(|x| x.as_str()).unwrap_or(""));
                        match post {
                            Some(p) if !a.is_empty() => match p.send(a, x, &body).await {
                                Ok(()) => s.tell(sent(json!({"t": "ok", "posted": true}))),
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
                match s.resolve(&a).await {
                    Ok(None) => s.tell(json!({"t": "resolved", "ref": r, "ok": false, "error": "no record for that address (yet)"})),
                    Ok(Some((id, x))) => s.tell(json!({"t": "resolved", "ref": r, "ok": true, "id": id.to_string(), "x": x})),
                    Err(e) => s.tell(json!({"t": "resolved", "ref": r, "ok": false, "error": e.to_string()})),
                }
            });
        }
        _ => {}
    }
}

/// Our CORVAX side (post boxes, invite address): retried until an anchor answers. Arrivals are handled like iroh
/// messages: a friend's goes to the orchestrator, a knock only within the knock rate limit, anything else is dropped.
async fn start_post(s: Arc<Shared>, post: Arc<Post>) {
    let (tx, mut rx) = mpsc::unbounded_channel::<Arrived>();
    let tell: Arc<dyn Fn(Arrived) + Send + Sync> = Arc::new(move |a| { let _ = tx.send(a); });
    let mut wait = 5;
    loop {
        match post.start(tell.clone()).await {
            Ok(()) => {
                s.tell(json!({"t": "cx", "a": post.address(), "x": post.x_hex()}));
                eprintln!("gooberverse: post address {}", post.address());
                *s.post.lock().await = Some(post);
                break;
            }
            Err(e) => { eprintln!("gooberverse: CORVAX: {e}; retrying in {wait}s"); tokio::time::sleep(Duration::from_secs(wait)).await; wait = (wait * 2).min(600); }
        }
    }
    let _ = s.ready.subscribe().wait_for(|r| *r).await;
    tokio::spawn(check_addresses(s.clone()));
    while let Some(a) = rx.recv().await {
        let kind = a.body.get("t").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let friend = s.friends.lock().await.contains(&a.from);
        if friend || (kind == "knock" && s.knock_allowed().await) {
            s.proven(a.from, &a.address);
            let mut body = a.body;
            if let Some(o) = body.as_object_mut() { o.insert("by_post".into(), json!(true)); }
            let s2 = s.clone();
            tokio::spawn(async move { s2.ask_orch(&a.from, body).await; });
        }
    }
}

/// See if the addresses that friends say they have are theirs.
async fn check_addresses(s: Arc<Shared>) {
    let open = s.book.lock().unwrap().open();
    for (_, a) in open { let _ = s.resolve(&a).await; }        // it notes whose address it is, whoever that may be
}

/// Ping every friend; report who is online and how we reach them.
async fn presence(s: Arc<Shared>) {
    loop {
        let ids: Vec<PublicKey> = s.friends.lock().await.iter().cloned().collect();
        for id in ids {
            let s = s.clone();
            tokio::spawn(async move {
                let (t, a) = (Instant::now(), s.address(&id));
                let ok = s.links.request(id.into(), a.as_deref(), &json!({"t": "ping"})).await.is_ok();
                let (via, path) = if ok { s.links.route(&id).await } else { Default::default() };
                if !ok { s.links.forget(&id).await; }
                s.tell(s.with_address(json!({"t": "peer", "id": id.to_string(), "online": ok, "path": path, "via": via,
                                             "rtt_ms": if ok { t.elapsed().as_millis() as u64 } else { 0 }}), &id));
            });
        }
        let _ = tokio::time::timeout(PING_EVERY, s.look.notified()).await;
    }
}

pub async fn run(key: SecretKey, seed: [u8; 32], socket: String) -> Result<()> {
    let links = Links::bind(key.clone(), net::VERSE).await?;
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    let gossip = links.gossip();
    let ptx = tx.clone();
    let book = Arc::new(std::sync::Mutex::new(Book::default()));
    let heard = book.clone();
    let plaza = Arc::new(Plaza::new(gossip.clone(), key.clone(), seed, Arc::new(move |v: Value| {
        if let (Some(a), Some(id)) = (v["a"].as_str(), v["from"].as_str().and_then(|x| x.parse().ok())) { heard.lock().unwrap().prove(id, a); }
        let _ = ptx.send(v.to_string());
    })));
    let s = Arc::new(Shared { links: links.clone(), friends: Mutex::new(HashSet::new()), ready: watch::Sender::new(false), book, look: Notify::new(),
                              to_orch: tx, knocks: Mutex::new(Vec::new()), verdicts: Mutex::new(HashMap::new()),
                              next_ref: std::sync::atomic::AtomicU64::new(1), plaza, post: Mutex::new(None), devices: Default::default() });
    let post = Arc::new(Post::new(&key, seed, Corvax::new()?));
    let me = s.clone();
    links.serve(Arc::new(move |from, body| Box::pin(arrived(me.clone(), from, body))), Some(gossip), Some(&post));
    tokio::spawn(presence(s.clone()));
    tokio::spawn(start_post(s.clone(), post));
    let dtx = s.to_orch.clone();
    match Devices::start(&key, Arc::new(move |v: Value| { let _ = dtx.send(v.to_string()); })).await {
        Ok(d) => { let _ = s.devices.set(d); }
        Err(e) => eprintln!("devices: {e}; the phone app can't connect"),       // the Gooberverse works without
    }
    eprintln!("gooberverse: id {}", links.id());

    // Keep the orchestrator connection up (it restarts on every code change): reconnect every 3s.
    loop {
        match UnixStream::connect(&socket).await {
            Ok(stream) => {
                eprintln!("gooberverse: connected to the orchestrator");
                let (rd, wr) = stream.into_split();
                let mut wrx = FramedRead::new(rd, LinesCodec::new_with_max_length(MAX_LINE));
                let mut wtx = FramedWrite::new(wr, LinesCodec::new_with_max_length(MAX_LINE));
                let cx = s.post.lock().await.as_ref().map(|p| json!({"a": p.address(), "x": p.x_hex()}));
                let hello = json!({"t": "hello", "id": links.id().to_string(), "ticket": links.ticket(), "cx": cx});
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
