//! The plaza: a public Gooberverse lobby (opt-in). One iroh-gossip topic that every swarm in the plaza joins.
//! Swarms find each other through CORVAX topics (corvax.rs): each publishes a signed presence record whose key is its
//! iroh endpoint id, and joins the gossip with whoever else is there. Found in about a second, not minutes.
//!
//! Gossip only tells us which neighbour passed a message on, not who wrote it, so every message is signed with the
//! swarm's own key and checked here: {"m": "<json: {from, ts, body}>", "sig": "<hex>"}. Unsigned, forged, stale
//! (more than 5 minutes off) or oversized messages are dropped, and so are those that name a CORVAX address which isn't
//! theirs. The address is in the signed text as "a", with "c", the address's own signature over the iroh ID: so both keys
//! say that they belong together. Older swarms name none.
//! and each sender may post at most a few a minute.
//! Valid ones go to the orchestrator as {"t":"plaza_msg","from","ts","body"}; it decides what to show. The daemon
//! never acts on what it receives.
use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use anyhow::{anyhow, Result};
use futures_util::StreamExt;
use ::corvax::{crypto::Identity, text::key32};
use iroh::{PublicKey, SecretKey, Signature};
use iroh_gossip::{Event, Gossip, GossipSender, TopicId};

use crate::corvax::{self, Corvax};
use serde_json::{json, Value};
use tokio::{sync::Mutex, task::JoinHandle};

pub const TOPIC: &str = "goober-swarm/plaza/v1";
const RENEW: Duration = Duration::from_secs(240);       // presence lease is 10 min
const LOOK_ALONE: Duration = Duration::from_secs(15);   // search for members this often while we have no neighbour
const LOOK: Duration = Duration::from_secs(120);
const MAX_MSG: usize = 8 * 1024;
const PER_MIN: usize = 6;          // messages per sender per minute
const SKEW: u64 = 300;             // seconds

fn now() -> u64 { SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0) }

pub struct Plaza {
    gossip: Gossip,
    key: SecretKey,
    /// Our CORVAX address and its signature over our iroh ID.
    address: (String, String),
    tell: Arc<dyn Fn(Value) + Send + Sync>,
    sender: Mutex<Option<GossipSender>>,
    task: Mutex<Option<JoinHandle<()>>>,
}

impl Plaza {
    pub fn new(gossip: Gossip, key: SecretKey, seed: [u8; 32], tell: Arc<dyn Fn(Value) + Send + Sync>) -> Self {
        let address = address_of(&Identity::new(seed), &key.public().to_string());
        Plaza { gossip, key, address, tell, sender: Mutex::new(None), task: Mutex::new(None) }
    }

    pub async fn set(self: &Arc<Self>, on: bool) {
        let running = self.sender.lock().await.is_some();
        if on == running { return; }
        if !on {
            *self.sender.lock().await = None;
            if let Some(t) = self.task.lock().await.take() { t.abort(); }
            (self.tell)(json!({"t": "plaza_state", "on": false, "neighbors": 0}));
            return;
        }
        (self.tell)(json!({"t": "plaza_state", "on": true, "joining": true, "neighbors": 0}));
        let me = self.clone();
        let task = tokio::spawn(async move {
            if let Err(e) = me.run().await {
                eprintln!("plaza: {e}");
                *me.sender.lock().await = None;
                (me.tell)(json!({"t": "plaza_state", "on": false, "error": e.to_string()}));
            }
        });
        *self.task.lock().await = Some(task);
    }

    async fn run(self: &Arc<Self>) -> Result<()> {
        let cx = Corvax::new()?;
        let topic = corvax::topic_id(TOPIC);
        let me = self.key.public();
        let mut seq = corvax::now_ms();
        cx.publish(&self.key, topic, seq).await.map_err(|e| anyhow!("CORVAX: {e}"))?;
        let mut known = cx.find(topic, me).await;
        let (sender, mut receiver) = self.gossip.subscribe(TopicId::from_bytes(topic), known.clone()).await?.split();
        *self.sender.lock().await = Some(sender.clone());
        (self.tell)(json!({"t": "plaza_state", "on": true, "neighbors": 0, "found": known.len()}));
        let mut seen: HashMap<String, Vec<Instant>> = HashMap::new();
        let mut neighbors: i64 = 0;
        let (mut renew, mut look) = (tokio::time::Instant::now() + RENEW, tokio::time::Instant::now() + LOOK_ALONE);
        loop {
            tokio::select! {
                ev = receiver.next() => {
                    let ev = ev.ok_or_else(|| anyhow!("plaza stream ended"))?.map_err(|e| anyhow!("plaza: {e:?}"))?;
                    match ev {
                        Event::Received(msg) => {
                            if let Some(Said { from, address, ts, body }) = verify(&msg.content) {
                                let w = seen.entry(from.clone()).or_default();
                                w.retain(|t| t.elapsed() < Duration::from_secs(60));
                                if w.len() >= PER_MIN { continue; }
                                w.push(Instant::now());
                                let mut v = json!({"t": "plaza_msg", "from": from, "ts": ts, "body": body});
                                if let Some(a) = address { v["a"] = json!(a); }
                                (self.tell)(v);
                            }
                        }
                        Event::NeighborUp(_) => { neighbors += 1; (self.tell)(json!({"t": "plaza_state", "on": true, "neighbors": neighbors})); }
                        Event::NeighborDown(_) => { neighbors = (neighbors - 1).max(0); (self.tell)(json!({"t": "plaza_state", "on": true, "neighbors": neighbors})); }
                        _ => {}
                    }
                }
                _ = tokio::time::sleep_until(renew) => {
                    seq = seq.max(corvax::now_ms()) + 1;
                    if let Err(e) = cx.publish(&self.key, topic, seq).await { eprintln!("plaza: renew: {e}"); }
                    renew = tokio::time::Instant::now() + RENEW;
                }
                _ = tokio::time::sleep_until(look) => {
                    let found = cx.find(topic, me).await;
                    let new: Vec<PublicKey> = found.into_iter().filter(|k| !known.contains(k)).collect();
                    if !new.is_empty() { known.extend(new.iter().cloned()); let _ = sender.join_peers(new).await; }
                    look = tokio::time::Instant::now() + if neighbors == 0 { LOOK_ALONE } else { LOOK };
                }
            }
        }
    }

    /// Sign and broadcast one message. Returns false when we're not in the plaza.
    pub async fn say(&self, body: Value) -> Result<()> {
        let m = json!({"from": self.key.public().to_string(), "a": self.address.0, "c": self.address.1, "ts": now(), "body": body}).to_string();
        if m.len() > MAX_MSG { return Err(anyhow!("message too long")); }
        let sig = self.key.sign(m.as_bytes());
        let wire = json!({"m": m, "sig": hex(&sig.to_bytes())}).to_string();
        let g = self.sender.lock().await;
        let s = g.as_ref().ok_or_else(|| anyhow!("not in the plaza"))?;
        s.broadcast(wire.into_bytes().into()).await?;
        Ok(())
    }
}

fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }

fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 { return None; }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(s.get(i..i + 2)?, 16).ok()).collect()
}

/// Our address, and the proof that our iroh ID is with it.
fn address_of(cx: &Identity, id: &str) -> (String, String) { (cx.address(), hex(&cx.sign(address_text(id).as_bytes()))) }
fn address_text(id: &str) -> String { format!("goober-cx-plaza:{id}") }

#[derive(Debug, PartialEq)]
struct Said { from: String, address: Option<String>, ts: u64, body: Value }

/// What was said, if the message is well-formed, recent, and signed by its author and by the address it names.
fn verify(raw: &[u8]) -> Option<Said> {
    if raw.len() > 2 * MAX_MSG { return None; }
    let wire: Value = serde_json::from_slice(raw).ok()?;
    let m = wire.get("m")?.as_str()?;
    let sig: [u8; 64] = unhex(wire.get("sig")?.as_str()?)?.try_into().ok()?;
    let inner: Value = serde_json::from_str(m).ok()?;
    let from = inner.get("from")?.as_str()?;
    let key: PublicKey = from.parse().ok()?;
    key.verify(m.as_bytes(), &Signature::from_bytes(&sig)).ok()?;
    let ts = inner.get("ts")?.as_u64()?;
    if ts.abs_diff(now()) > SKEW { return None; }
    let address = match inner.get("a") {
        None => None,
        Some(a) => {
            let a = a.as_str().filter(|a| a.len() == 52)?;
            let sig: [u8; 64] = unhex(inner.get("c")?.as_str()?)?.try_into().ok()?;
            if !::corvax::crypto::verify(&key32(a)?, &sig, address_text(from).as_bytes()) { return None; }
            Some(a.to_string())
        }
    };
    Some(Said { from: from.to_string(), address, ts, body: inner.get("body")?.clone() })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wire(key: &SecretKey, from: &str, ts: u64, body: Value) -> Vec<u8> {
        let m = json!({"from": from, "ts": ts, "body": body}).to_string();
        json!({"m": m, "sig": hex(&key.sign(m.as_bytes()).to_bytes())}).to_string().into_bytes()
    }

    #[test]
    fn verify_accepts_a_signed_recent_message() {
        let k = SecretKey::from_bytes(&[3; 32]);
        let from = k.public().to_string();
        let ts = now();
        assert_eq!(verify(&wire(&k, &from, ts, json!({"hi": 1}))), Some(Said { from, address: None, ts, body: json!({"hi": 1}) }));
    }

    #[test]
    fn an_address_needs_its_own_signature() {
        let (k, thief) = (SecretKey::from_bytes(&[3; 32]), SecretKey::from_bytes(&[4; 32]));
        let cx = Identity::new([5; 32]);
        let said = |k: &SecretKey, a: Value, c: Value| {
            let m = json!({"from": k.public().to_string(), "a": a, "c": c, "ts": now(), "body": 1}).to_string();
            verify(json!({"m": m, "sig": hex(&k.sign(m.as_bytes()).to_bytes())}).to_string().as_bytes())
        };
        let (a, c) = address_of(&cx, &k.public().to_string());
        assert_eq!(said(&k, json!(a), json!(c)).unwrap().address, Some(a.clone()));
        assert_eq!(said(&thief, json!(a), json!(c)), None);                               // someone else's, copied
        let other = Identity::new([6; 32]);
        assert_eq!(said(&thief, json!(a), json!(address_of(&other, &thief.public().to_string()).1)), None);
        for (a, c) in [(json!(a), json!(null)), (json!(7), json!(c)), (json!("x"), json!(c)), (json!(null), json!(c))] { assert_eq!(said(&k, a, c), None) }
    }

    #[test]
    fn verify_rejects_forged_old_and_oversized() {
        let k = SecretKey::from_bytes(&[3; 32]);
        let other = SecretKey::from_bytes(&[4; 32]);
        let from = k.public().to_string();
        assert_eq!(verify(&wire(&other, &from, now(), json!("x"))), None);                 // forged
        assert_eq!(verify(&wire(&k, &from, now() - SKEW - 60, json!("x"))), None);         // too old
        assert_eq!(verify(&wire(&k, &from, now() + SKEW + 60, json!("x"))), None);         // from the future
        assert_eq!(verify(&wire(&k, &from, now(), json!("x".repeat(2 * MAX_MSG)))), None); // too long
        assert_eq!(verify(b"not json"), None);
    }
}
