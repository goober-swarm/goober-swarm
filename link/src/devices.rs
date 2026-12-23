//! Paired devices: the phone app's way into this swarm (#290), through CORVAX (SPEC §16) and the CORVAX app on the
//! device.
//!
//! The swarm has a CORVAX address of its own for this, apart from the Gooberverse: a friend can't come in here, and a
//! device can't pose as a friend. Its keys are derived from the swarm's key, so they stay the same after a rebuild.
//! CORVAX proves the address of whoever connects. This file only decides who may talk at all:
//!   - paired devices, as the orchestrator lists them;
//!   - strangers, but only while the orchestrator says that a device is being paired: a few, with small messages.
//!
//! What they say goes to the orchestrator, which decides everything else. It is never run or read here.
//!
//! Protocol (lines on the same socket as daemon.rs; `c` numbers a connection, `m` is a `goober-app/1` message):
//!   daemon -> orchestrator: {"t":"dev_addr","a"} | {"t":"dev_open","c","a"} | {"t":"dev","c","m"} | {"t":"dev_gone","c"}
//!   orchestrator -> daemon: {"t":"devices","ids":[...],"pairing"} | {"t":"dev","c","m"} | {"t":"dev_close","c","refuse"?}
use std::{collections::{HashMap, HashSet}, sync::{Arc, Mutex}, time::{Duration, Instant}};

use anyhow::{anyhow, Result};
use corvax::{conn::{code, Connection, Data}, crypto::{hkdf, Identity}, Peer};
use corvax_iroh::{Config, Link, Network, Quic};
use iroh::SecretKey;
use serde_json::{json, Value};
use tokio::sync::mpsc;

use crate::corvax::{anchors, Corvax};

/// The app protocol a device asks for (docs-src/phone-app.md).
pub const AP: &str = "goober-app/1";
const PUBLISH_EVERY: Duration = Duration::from_secs(1200);
const MAX_CONNECTIONS: usize = 48;
const MAX_MSG: usize = 256 * 1024;                        // from a paired device
const MAX_STRANGER_MSG: usize = 4 * 1024;                 // it only has to say hello
const STRANGERS_PER_MIN: usize = 10;
const MAX_STRANGERS: usize = 8;
const MAX_QUEUED: usize = 256;                            // messages waiting for a slow device

enum Out { Say(String), Close(u32, &'static str) }
struct Conn { address: String, link: Arc<Link>, out: mpsc::Sender<Out> }
#[derive(Default)]
struct State {
    /// Paired devices, and whether one is being paired. None: the orchestrator hasn't said yet, or it is away.
    allowed: Option<(HashSet<String>, bool)>,
    conns: HashMap<u64, Conn>,
    strangers: Vec<Instant>,
    next: u64,
}

type Tell = Arc<dyn Fn(Value) + Send + Sync>;

pub struct Devices { address: String, tell: Tell, state: Mutex<State> }

/// The CORVAX identity's seed and the endpoint's key: two different keys, both made from the swarm's own.
fn keys(key: &SecretKey) -> ([u8; 32], [u8; 32]) {
    (hkdf(&key.to_bytes(), b"goober-swarm/devices"), hkdf(&key.to_bytes(), b"goober-swarm/devices/endpoint"))
}

impl Devices {
    fn new(address: String, tell: Tell) -> Arc<Devices> { Arc::new(Devices { address, tell, state: Mutex::default() }) }

    /// Listen for devices. It comes back at once; joining CORVAX is tried until an anchor answers.
    pub async fn start(key: &SecretKey, tell: Tell) -> Result<Arc<Devices>> {
        let (seed, endpoint) = keys(key);
        let cx = Corvax::new()?;
        let peer = Peer::new(Identity::new(seed), cx.net.clone()).0;
        let me = Devices::new(peer.address(), tell);
        let quic = me.listen(&peer, endpoint, Network::Internet).await?;
        tokio::spawn(async move {
            let _open = quic;
            let mut wait = 5;
            loop {
                match join(&cx, &peer).await {
                    Ok(()) => { wait = 5; tokio::time::sleep(PUBLISH_EVERY).await }
                    Err(e) => { eprintln!("devices: CORVAX: {e}; retrying in {wait}s"); tokio::time::sleep(Duration::from_secs(wait)).await; wait = (wait * 2).min(600) }
                }
            }
        });
        Ok(me)
    }

    async fn listen(self: &Arc<Self>, peer: &Peer, endpoint: [u8; 32], network: Network) -> Result<Quic> {
        // idle: the device decides how long it stays; CORVAX notices when it is really gone
        let config = Config { network, listen: Some(vec![AP.into()]), max_connections: MAX_CONNECTIONS, idle: None, ..Default::default() };
        let quic = Quic::start(peer, endpoint, config).await?;
        let (me, q) = (self.clone(), quic.clone());
        tokio::spawn(async move { while let Ok(link) = q.accept_async().await { me.clone().admit(link) } });
        Ok(quic)
    }

    /// What the orchestrator should know when it (re)connects.
    pub fn hello(&self) -> Value { json!({"t": "dev_addr", "a": self.address}) }

    fn admit(self: Arc<Self>, link: Arc<Link>) {
        if link.ap() != Some(AP) { return link.close(code::REFUSED, "not for you") }
        let address = link.address().to_string();
        let (tx, rx) = mpsc::channel(MAX_QUEUED);
        let c = {
            let mut s = self.state.lock().unwrap();
            let Some((ids, pairing)) = &s.allowed else { return link.close(code::BUSY, "the swarm is starting") };
            if !ids.contains(&address) {
                if !pairing { drop(s); return refuse(link) }
                let unknown = s.conns.values().filter(|x| !ids.contains(&x.address)).count();
                s.strangers.retain(|t| t.elapsed() < Duration::from_secs(60));
                if unknown >= MAX_STRANGERS || s.strangers.len() >= STRANGERS_PER_MIN { return link.close(code::BUSY, "try again in a minute") }
                s.strangers.push(Instant::now());
            }
            s.next += 1;
            let c = s.next;
            s.conns.insert(c, Conn { address: address.clone(), link: link.clone(), out: tx });
            // told while the list is locked, so that nothing about this connection can come before it
            (self.tell)(json!({"t": "dev_open", "c": c, "a": address}));
            c
        };
        tokio::spawn(write(link.clone(), rx));
        tokio::spawn(async move {
            self.read(c, &address, &link).await;
            self.state.lock().unwrap().conns.remove(&c);
            (self.tell)(json!({"t": "dev_gone", "c": c}));
        });
    }

    async fn read(&self, c: u64, address: &str, link: &Link) {
        while let Ok(data) = link.recv_async().await {
            let paired = matches!(&self.state.lock().unwrap().allowed, Some((ids, _)) if ids.contains(address));
            let max = if paired { MAX_MSG } else { MAX_STRANGER_MSG };
            let m = match data { Data::Text(t) if t.len() <= max => serde_json::from_str::<Value>(&t).ok(), _ => None };
            let Some(m) = m.filter(Value::is_object) else { return link.close(code::PROTOCOL, "not a goober-app message") };
            (self.tell)(json!({"t": "dev", "c": c, "m": m}));
            // a steady flood waits at the device's end, not in the orchestrator's memory
            tokio::time::sleep(Duration::from_millis(if paired { 10 } else { 200 })).await;
        }
    }

    /// A message from the orchestrator. False: it isn't about devices.
    pub fn handle(&self, v: &mut Value) -> bool {
        let c = v["c"].as_u64().unwrap_or(0);
        match v["t"].as_str() {
            Some("devices") => {
                let ids: HashSet<String> = v["ids"].as_array().into_iter().flatten().filter_map(|x| x.as_str().map(String::from)).collect();
                let pairing = v["pairing"].as_bool().unwrap_or(false);
                let mut s = self.state.lock().unwrap();
                for x in s.conns.values().filter(|x| !pairing && !ids.contains(&x.address)) { x.end(code::REFUSED, "not paired") }
                s.allowed = Some((ids, pairing));
            }
            Some("dev") => if let Some(x) = self.state.lock().unwrap().conns.get(&c) {
                if x.out.try_send(Out::Say(v["m"].take().to_string())).is_err() { x.link.close(code::BUSY, "too slow") }
            },
            Some("dev_close") => if let Some(x) = self.state.lock().unwrap().conns.get(&c) {
                if v["refuse"] == true { x.end(code::REFUSED, "not paired") } else { x.end(code::DONE, "") }
            },
            _ => return false,
        }
        true
    }

    /// The orchestrator went away: nobody can be answered, so devices come back when it does.
    pub fn away(&self) {
        let mut s = self.state.lock().unwrap();
        s.allowed = None;
        for x in s.conns.values() { x.end(code::DONE, "the swarm restarts") }
    }
}

impl Conn {
    /// Close it, after what was already said to it.
    fn end(&self, code: u32, why: &'static str) { if self.out.try_send(Out::Close(code, why)).is_err() { self.link.close(code, why) } }
}

/// The hello is over by now, so the CORVAX app on the device takes the end for a lost connection and tries again. Say it
/// in `goober-app/1` as well, for the person.
fn refuse(link: Arc<Link>) {
    tokio::spawn(async move {
        let _ = link.send_async(Data::Text(r#"{"t":"unknown"}"#.into())).await;
        link.close(code::REFUSED, "not paired");
    });
}

async fn write(link: Arc<Link>, mut rx: mpsc::Receiver<Out>) {
    loop {
        let next = tokio::select! { m = rx.recv() => m, _ = link.closed_async() => return };
        match next {
            Some(Out::Say(t)) => if link.send_async(Data::Text(t)).await.is_err() { return },
            Some(Out::Close(code, why)) => return link.close(code, why),
            None => return,
        }
    }
}

/// Learn the anchors and publish where we are.
async fn join(cx: &Corvax, peer: &Peer) -> Result<()> {
    let mut lines = String::new();
    for a in anchors() {
        if let Ok(r) = cx.net.http.get(format!("{a}/")).header("accept", "text/plain").timeout(Duration::from_secs(20)).send().await {
            lines += &r.text().await.unwrap_or_default(); lines.push('\n');
        }
    }
    let p = peer.clone();
    tokio::task::spawn_blocking(move || {
        if p.join(&lines) == 0 { return Err(anyhow!("no anchor answered")) }
        p.publish(None).map_err(|e| anyhow!("publish: {e}"))
    }).await?
}

#[cfg(test)]
mod tests {
    use super::*;
    use corvax::testing::LocalAnchor;
    use std::io::ErrorKind;

    const T: Duration = Duration::from_secs(10);

    struct Phone { peer: Peer, quic: Quic }
    struct World { anchor: LocalAnchor, devices: Arc<Devices>, quic: Quic, told: mpsc::UnboundedReceiver<Value> }

    impl World {
        async fn new() -> World {
            let anchor = LocalAnchor::new();
            let peer = joined(&anchor, [9; 32]).await;
            let (tx, told) = mpsc::unbounded_channel();
            let devices = Devices::new(peer.address(), Arc::new(move |v| { let _ = tx.send(v); }));
            let quic = devices.listen(&peer, [8; 32], Network::Loopback).await.unwrap();
            tokio::task::spawn_blocking(move || peer.publish(None).unwrap()).await.unwrap();
            World { anchor, devices, quic, told }
        }
        async fn phone(&self, n: u8) -> Phone {
            let peer = joined(&self.anchor, [n; 32]).await;
            let quic = Quic::start(&peer, [n + 100; 32], Config { network: Network::Loopback, ..Default::default() }).await.unwrap();
            quic.add_route(self.quic.endpoint_id(), &self.quic.local_addresses());
            Phone { peer, quic }
        }
        fn say(&self, mut v: Value) { assert!(self.devices.handle(&mut v)) }
        fn allow(&self, ids: &[&Phone], pairing: bool) { self.say(json!({"t": "devices", "ids": ids.iter().map(|p| p.peer.address()).collect::<Vec<_>>(), "pairing": pairing})) }
        async fn told(&mut self) -> Value { tokio::time::timeout(T, self.told.recv()).await.expect("told in time").unwrap() }
        async fn dial(&self, p: &Phone) -> std::io::Result<Arc<Link>> { p.quic.connect_async(&self.devices.address, Some(AP), T).await }
        /// Dial, and the code it is closed with: at once, or right after the hello.
        async fn refused(&self, p: &Phone) -> u32 {
            match self.dial(p).await {
                Ok(l) => tokio::time::timeout(T, l.closed_async()).await.unwrap().code,
                Err(e) if e.kind() == ErrorKind::ConnectionRefused => code::REFUSED,
                Err(e) if e.kind() == ErrorKind::ResourceBusy => code::BUSY,
                Err(e) => panic!("{e}"),
            }
        }
    }
    async fn joined(anchor: &LocalAnchor, seed: [u8; 32]) -> Peer {
        let a = anchor.clone();
        tokio::task::spawn_blocking(move || a.peer_with(Identity::new(seed), vec![]).0).await.unwrap()
    }
    async fn heard(l: &Link) -> Value {
        match tokio::time::timeout(T, l.recv_async()).await.unwrap().unwrap() { Data::Text(t) => serde_json::from_str(&t).unwrap(), _ => panic!("binary") }
    }
    async fn send(l: &Link, text: &str) { l.send_async(Data::Text(text.into())).await.unwrap() }

    #[test]
    fn keys_are_stable_and_different() {
        let k = SecretKey::from_bytes(&[7; 32]);
        let (a, b) = keys(&k);
        assert_eq!((a, b), keys(&k));
        assert!(a != b && a != k.to_bytes() && b != k.to_bytes());
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn pairs_and_talks_both_ways() {
        let mut w = World::new().await;
        let p = w.phone(1).await;
        assert_eq!(w.refused(&p).await, code::BUSY);                       // the orchestrator hasn't said anything yet
        w.allow(&[], true);
        let l = w.dial(&p).await.unwrap();
        assert_eq!(w.told().await, json!({"t": "dev_open", "c": 1, "a": p.peer.address()}));
        send(&l, r#"{"t":"hello","v":1}"#).await;
        assert_eq!(w.told().await, json!({"t": "dev", "c": 1, "m": {"t": "hello", "v": 1}}));
        w.allow(&[&p], false);                                             // allowed: the same connection stays
        w.say(json!({"t": "dev", "c": 1, "m": {"t": "welcome", "name": "æøå 🫠"}}));
        assert_eq!(heard(&l).await, json!({"t": "welcome", "name": "æøå 🫠"}));
        send(&l, &json!({"t": "do", "x": "a".repeat(100_000)}).to_string()).await;
        assert_eq!(w.told().await["m"]["x"].as_str().unwrap().len(), 100_000);
        w.allow(&[&p], false);
        w.say(json!({"t": "dev", "c": 1, "m": {"t": "unknown"}}));
        w.allow(&[], false);                                               // removed: it hears the last word, then the end
        assert_eq!(heard(&l).await, json!({"t": "unknown"}));
        assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::REFUSED);
        assert_eq!(w.told().await, json!({"t": "dev_gone", "c": 1}));
        assert_eq!(w.refused(&p).await, code::REFUSED);
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn strangers_stay_out_unless_one_is_being_paired() {
        let mut w = World::new().await;
        let (p, q) = (w.phone(1).await, w.phone(2).await);
        w.allow(&[&p], false);
        let l = w.dial(&q).await.unwrap();
        assert_eq!(heard(&l).await, json!({"t": "unknown"}));
        assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::REFUSED);
        assert!(w.told.try_recv().is_err());                               // the orchestrator never heard of it
        w.allow(&[&p], true);
        let l = w.dial(&q).await.unwrap();
        assert_eq!(w.told().await["a"], q.peer.address());
        send(&l, &json!({"t": "hello", "name": "a".repeat(MAX_STRANGER_MSG)}).to_string()).await;
        assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::PROTOCOL);
        assert_eq!(w.told().await["t"], "dev_gone");
        let mut codes = vec![];
        for _ in 0..STRANGERS_PER_MIN { match w.dial(&q).await { Ok(l) => { tokio::time::sleep(Duration::from_millis(50)).await; l.close(code::DONE, ""); codes.push(l.closed_async().await.code) } Err(_) => codes.push(code::BUSY) } }
        assert_eq!(codes.last(), Some(&code::BUSY));
        assert!(w.dial(&p).await.is_ok());                                 // the paired one still gets in
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn only_messages_of_the_protocol_get_through() {
        let mut w = World::new().await;
        let p = w.phone(1).await;
        w.allow(&[&p], false);
        for bad in ["nonsense", "[1]", "\"x\""] {
            let l = w.dial(&p).await.unwrap();
            assert_eq!(w.told().await["t"], "dev_open");
            send(&l, bad).await;
            assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::PROTOCOL);
            assert_eq!(w.told().await["t"], "dev_gone");
        }
        let l = p.quic.connect_async(&w.devices.address, None, T).await;   // a connection for nothing in particular
        if let Ok(l) = l { assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::REFUSED) }
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn comes_back_after_the_orchestrator_restarts() {
        let mut w = World::new().await;
        let p = w.phone(1).await;
        w.allow(&[&p], false);
        let l = w.dial(&p).await.unwrap();
        w.told().await;
        w.devices.away();
        assert_eq!(tokio::time::timeout(T, l.closed_async()).await.unwrap().code, code::DONE);     // not refused: it retries
        assert_eq!(w.told().await["t"], "dev_gone");
        assert_eq!(w.refused(&p).await, code::BUSY);
        w.allow(&[&p], false);
        assert!(w.dial(&p).await.is_ok());
        assert_eq!(w.told().await["c"], 2);
    }
}
