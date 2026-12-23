//! Messages between swarms over CORVAX connections (`corvax-iroh`, SPEC §16): by CORVAX address, which the connection
//! proves on both ends.
//!
//! A connection carries messages both ways, so either side can ask and answer on it. App protocol `goober-verse/2`,
//! JSON texts:
//!   {"g","b"}      first, from each side: its iroh ID, and that key's signature over the CORVAX address (post.rs)
//!   {"q":n,"m"}    a message; n is up to the sender
//!   {"r":n,"m"}    the reply to it
//! The iroh ID is what the friends list goes by, so nobody needs a new invite.
use std::{collections::HashMap, io::ErrorKind, sync::{Arc, Mutex, Weak}, time::Duration};

use anyhow::{anyhow, Result};
use corvax::conn::{code, Connection as _, Data, Path};
use corvax_iroh::{Config, Link, Quic};
use iroh::{endpoint::Connection, protocol::{AcceptError, ProtocolHandler}, Endpoint, PublicKey};
use serde_json::{json, Value};
use tokio::sync::{oneshot, watch, OnceCell, Semaphore};

use crate::{net::{Answer, Handler, MAX_MSG, T}, post::{verify_bind, Post}};

pub const AP: &str = "goober-verse/2";
/// Friends are pinged every 30 s, so only strangers' connections get this old without a message.
const IDLE: Duration = Duration::from_secs(120);
const HELLO: Duration = Duration::from_secs(10);
const MAX_CONNECTIONS: usize = 256;
/// Messages from one swarm that wait for their answer at the same time. More wait unread.
const AT_ONCE: usize = 16;

/// Why there is no reply.
pub enum Missed {
    /// They don't take CORVAX connections: an older version.
    Older,
    Failed(anyhow::Error),
}

/// An open connection, and who is on the other end once they said so.
struct Talk { link: Arc<Link>, hello: Value, greeted: OnceCell<()>, who: watch::Sender<Option<PublicKey>>, going: Mutex<Going> }

/// What is under way on a connection. We only close one of our own accord when nothing is, so that no message is cut off
/// after it arrived: it would be sent again on a new connection.
#[derive(Default)]
struct Going {
    last: u64,
    asked: HashMap<u64, oneshot::Sender<Value>>,
    answering: usize,
    /// Closing or closed: nothing new starts on it.
    over: bool,
}

pub struct Cx { me: Weak<Cx>, quic: Quic, hello: Value, handler: Handler, open: Mutex<HashMap<String, Arc<Talk>>> }

impl Cx {
    /// On the daemon's own endpoint. It adds our endpoint to what `post` publishes next.
    pub fn start(post: &Post, ep: Endpoint, handler: Handler) -> Arc<Cx> {
        let quic = Quic::on(&post.peer, ep, Config { listen: Some(vec![AP.into()]), max_connections: MAX_CONNECTIONS, idle: Some(IDLE), ..Default::default() });
        let cx = Arc::new_cyclic(|me| Cx { me: me.clone(), quic: quic.clone(), hello: post.bound(), handler, open: Mutex::default() });
        let me = cx.clone();
        tokio::spawn(async move { while let Ok(link) = quic.accept_async().await { me.adopt(link); } });
        cx
    }
    pub fn alpns() -> [&'static [u8]; 2] { Quic::alpns() }
    pub fn incoming(&self) -> Incoming { Incoming(self.quic.clone()) }

    /// Start to read a connection, unless we do already.
    fn adopt(&self, link: Arc<Link>) -> Arc<Talk> {
        let address = link.address().to_string();
        let mut open = self.open.lock().unwrap();
        if let Some(t) = open.get(&address).filter(|t| Arc::ptr_eq(&t.link, &link)) { return t.clone() }
        let talk = Arc::new(Talk { link, hello: self.hello.clone(), greeted: OnceCell::new(), who: watch::Sender::new(None), going: Mutex::default() });
        open.insert(address.clone(), talk.clone());
        let (me, t) = (self.me.upgrade().expect("in use"), talk.clone());
        tokio::spawn(async move {
            me.read(&address, &t).await;
            { let mut g = t.going.lock().unwrap(); g.over = true; g.asked.clear(); }      // nobody will answer these any more
            let mut open = me.open.lock().unwrap();
            if open.get(&address).is_some_and(|x| Arc::ptr_eq(x, &t)) { open.remove(&address); }
        });
        talk
    }

    async fn read(&self, address: &str, t: &Arc<Talk>) {
        if t.greet().await.is_err() { return }
        let room = Arc::new(Semaphore::new(AT_ONCE));
        let mut known = false;
        loop {
            let next = tokio::time::timeout(if known { Duration::MAX } else { HELLO }, t.link.recv_async()).await;
            let Ok(next) = next else { return t.link.close(code::PROTOCOL, "who are you?") };
            let Ok(data) = next else { return };
            let m: Value = match data { Data::Text(s) if s.len() <= MAX_MSG + 100 => serde_json::from_str(&s).unwrap_or_default(), _ => json!(null) };
            let Some(from) = *t.who.borrow() else {
                let Some(id) = verify_bind(address, &m) else { return t.link.close(code::PROTOCOL, "who are you?") };
                t.who.send_replace(Some(id));
                known = true;
                continue;
            };
            if let Some(n) = m["r"].as_u64() {
                if let Some(tx) = t.going.lock().unwrap().asked.remove(&n) { let _ = tx.send(m["m"].clone()); }
            } else if let Some(n) = m["q"].as_u64() {
                { let mut g = t.going.lock().unwrap(); if g.over { return } g.answering += 1; }     // over: they send it again on a new one
                let place = room.clone().acquire_owned().await.expect("never closed");
                let (t, answer) = (t.clone(), (self.handler)(from, m["m"].clone()));
                tokio::spawn(async move {
                    let _place = place;
                    let (reply, close) = match answer.await {
                        Answer::Reply(r) => (r, None),
                        Answer::Stranger(r) => (r, Some((code::DONE, ""))),
                        Answer::Refuse(r) => (r, Some((code::REFUSED, "refused"))),
                        Answer::Nothing => return t.link.close(code::BUSY, "not now"),
                    };
                    let _ = t.say(&json!({"r": n, "m": reply})).await;
                    let mut g = t.going.lock().unwrap();
                    g.answering -= 1;
                    if let (Some((code, why)), 0, true) = (close, g.answering, g.asked.is_empty()) {
                        g.over = true;
                        t.link.close(code, why);
                    }
                });
            } else { return t.link.close(code::PROTOCOL, "not a goober-verse message") }
        }
    }

    pub async fn request(&self, address: &str, body: &Value) -> std::result::Result<Value, Missed> {
        let kept = self.open.lock().unwrap().get(address).filter(|t| t.link.is_open()).cloned();
        if let Some(t) = kept {
            match t.ask(body).await {
                Err(_) if !t.link.is_open() => {}          // it was closing just then: a new one (see old.rs)
                done => return done.map_err(Missed::Failed),
            }
        }
        match self.quic.connect_async(address, Some(AP), T).await {
            Ok(link) => self.adopt(link).ask(body).await.map_err(Missed::Failed),
            Err(e) if matches!(e.kind(), ErrorKind::TimedOut | ErrorKind::ResourceBusy) => Err(Missed::Failed(anyhow!("connect: {e}"))),
            // No record, one without a QUIC endpoint, or an endpoint that doesn't know the protocol
            Err(_) => Err(Missed::Older),
        }
    }

    fn talk(&self, id: &PublicKey) -> Option<Arc<Talk>> { self.open.lock().unwrap().values().find(|t| *t.who.borrow() == Some(*id) && t.link.is_open()).cloned() }
    pub fn path(&self, id: &PublicKey) -> Option<String> {
        let l = &self.talk(id)?.link;
        Some(format!("{} {}ms", if l.path() == Path::Relayed { "relay" } else { "direct" }, l.rtt().unwrap_or_default().as_millis()))
    }
    pub fn close_if(&self, which: impl Fn(&PublicKey) -> bool, why: &str) {
        for t in self.open.lock().unwrap().values() { if t.who.borrow().as_ref().is_some_and(&which) { t.link.close(code::DONE, why) } }
    }
}

impl Talk {
    async fn say(&self, m: &Value) -> Result<()> { Ok(self.link.send_async(Data::Text(m.to_string())).await?) }
    /// Say who we are, once and before anything else.
    async fn greet(&self) -> Result<()> { self.greeted.get_or_try_init(|| self.say(&self.hello)).await.map(|_| ()) }
    async fn ask(&self, body: &Value) -> Result<Value> {
        let (tx, rx) = oneshot::channel();
        let n = {
            let mut g = self.going.lock().unwrap();
            if g.over { return Err(anyhow!("connection lost")) }
            g.last += 1;
            let n = g.last;
            g.asked.insert(n, tx);
            n
        };
        let reply = tokio::time::timeout(T, async {
            self.greet().await?;
            self.say(&json!({"q": n, "m": body})).await?;
            // Not "or the connection closed": a stranger's is closed right behind the reply, which may still wait to be read.
            rx.await.map_err(|_| anyhow!("connection lost"))
        }).await;
        self.going.lock().unwrap().asked.remove(&n);
        reply.map_err(|_| anyhow!("no reply"))?
    }
}

#[derive(Clone)]
pub struct Incoming(Quic);
impl std::fmt::Debug for Incoming { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("Incoming") } }
impl ProtocolHandler for Incoming {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> { self.0.handle(conn).await; Ok(()) }
}
