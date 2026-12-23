//! Post for friends who are offline, and invite addresses, through CORVAX (github.com/sloev/CORVAX).
//!
//! Each swarm has a CORVAX identity (its seed is in link.corvax, see main.rs), and links it to its iroh ID: its Beacon carries
//! `g` = the iroh ID and `b` = the iroh key's signature over "goober-cx-bind:<corvax address>". Every message we post
//! carries the same pair, so the receiver knows which swarm wrote it (the CORVAX signature proves the address, the
//! bind proves the address belongs to that swarm).
//!
//! When a friend can't be reached over iroh, a message is sealed to their CORVAX keys and left in their post boxes
//! (kept up to 7 days at the anchors, `cx_hold`); their daemon picks it up when it comes back, even if we are offline
//! by then. Messages bigger than one sealed message are split into parts and put back together on arrival.
//! What arrives is handled exactly like a message over iroh: from friends, or a knock (an invite), nothing else.
use std::{collections::HashMap, sync::Arc, time::{Duration, Instant}};

use anyhow::{anyhow, Result};
use corvax::{crypto::{hkdf, Identity}, peer::{Event, Peer}, record::Anchor, text::{hex, unhex, z32}};
use iroh::{PublicKey, SecretKey, Signature};
use serde_json::{json, Value};

use crate::corvax::{anchors, Corvax};

const KEEP_MS: u64 = 7 * 86400 * 1000;
const PART: usize = 9000;                 // bytes of JSON per sealed message (≤ 16 KB sealed, even uncompressed)
const REPUBLISH: Duration = Duration::from_secs(1800);

pub fn bind_text(address: &str) -> String { format!("goober-cx-bind:{address}") }

/// The CORVAX seed of swarms from before it had a file of its own.
pub fn derived_seed(key: &SecretKey) -> [u8; 32] { hkdf(&key.to_bytes(), b"goober-swarm/corvax") }

pub struct Post {
    pub peer: Peer,
    bound: Value,                                                       // {"g","b"}: our iroh ID, tied to our address
    events: std::sync::Mutex<Option<std::sync::mpsc::Receiver<Event>>>,      // until `start` reads them
    cx: Corvax,
}

/// A message that arrived by post, from a verified swarm (iroh ID).
pub struct Arrived { pub from: PublicKey, pub address: String, pub body: Value }

impl Post {
    pub fn new(key: &SecretKey, seed: [u8; 32], cx: Corvax) -> Post {
        let (peer, events) = Peer::new(Identity::new(seed), cx.net.clone());
        let bind = hex(&key.sign(bind_text(&peer.address()).as_bytes()).to_bytes());
        peer.set_fields(vec![("g".into(), key.public().to_string()), ("b".into(), bind.clone())]);
        Post { peer, bound: json!({"g": key.public().to_string(), "b": bind}), events: std::sync::Mutex::new(Some(events)), cx }
    }

    /// Our iroh ID and the proof that it goes with our address, as `verify_bind` reads it.
    pub fn bound(&self) -> Value { self.bound.clone() }

    /// Join the anchors, publish our Beacon (with g and b), listen to our inboxes. Arrivals go to `tell`. When no anchor
    /// answers it fails, and can be called again.
    pub async fn start(&self, tell: Arc<dyn Fn(Arrived) + Send + Sync>) -> Result<()> {
        let peer = self.peer.clone();
        let mut lines = String::new();
        for a in anchors() {
            if let Ok(r) = self.cx.net.http.get(format!("{a}/")).header("accept", "text/plain").send().await {
                lines += &r.text().await.unwrap_or_default(); lines.push('\n');
            }
        }
        let p = peer.clone();
        let joined = tokio::task::spawn_blocking(move || p.join(&lines)).await?;
        if joined == 0 { return Err(anyhow!("no CORVAX anchor answered")); }
        let p = peer.clone();
        tokio::task::spawn_blocking(move || { if let Err(e) = p.publish(None) { eprintln!("gooberverse: publish: {e}"); } p.listen(); }).await?;
        let Some(events) = self.events.lock().unwrap().take() else { return Ok(()) };
        // Arrivals: verify who wrote it, put parts together, hand over.
        std::thread::spawn(move || {
            let mut parts: HashMap<String, (Vec<Option<String>>, Instant)> = HashMap::new();
            while let Ok(ev) = events.recv() {
                let Event::Message { from, body } = ev;
                let Some(sender) = verify_bind(&from, &body) else { continue };
                let whole = if let Some(m) = body.get("m") { Some(m.clone()) } else if let Some(p) = body.get("p") {
                    reassemble(&mut parts, &from, p)
                } else { None };
                if let Some(b) = whole { tell(Arrived { from: sender, address: from, body: b }) }
            }
        });
        let p = peer.clone();
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(REPUBLISH).await;
                let p = p.clone();
                let _ = tokio::task::spawn_blocking(move || p.publish(None)).await;
            }
        });
        Ok(())
    }

    pub fn address(&self) -> String { self.peer.address() }
    pub fn x_hex(&self) -> String { hex(&self.peer.x_pub()) }

    /// Seal `body` to a friend's CORVAX keys and leave it in their post boxes (split when big).
    pub async fn send(&self, address: &str, x_hex: &str, body: &Value) -> Result<()> {
        let to: [u8; 32] = corvax::text::key32(address).ok_or_else(|| anyhow!("bad CORVAX address"))?;
        let x: [u8; 32] = unhex(x_hex).and_then(|v| v.try_into().ok()).ok_or_else(|| anyhow!("bad CORVAX x key"))?;
        let me = &self.bound;
        let text = body.to_string();
        let msgs: Vec<Value> = if text.len() <= PART {
            vec![json!({"g": me["g"], "b": me["b"], "m": body})]
        } else {
            let id = hex(&corvax::crypto::random::<8>());
            let chunks = split(&text, PART);
            let n = chunks.len();
            if n > 60 { return Err(anyhow!("too big to post ({} KB)", text.len() / 1000)); }
            chunks.into_iter().enumerate().map(|(i, c)| json!({"g": me["g"], "b": me["b"], "p": [id, i, n, c]})).collect()
        };
        let peer = self.peer.clone();
        tokio::task::spawn_blocking(move || -> Result<()> {
            // Their inboxes from their Beacon when we can find it; else ours (all goober swarms share the anchors).
            let inboxes: Vec<Anchor> = peer.resolve(&z32(&to)).map(|b| b.field("c").iter().filter_map(|l| Anchor::parse(l)).collect())
                .unwrap_or_default();
            for m in msgs { peer.post(&to, &x, &inboxes, m, Some(KEEP_MS)).map_err(|e| anyhow!("post: {e}"))?; }
            Ok(())
        }).await?
    }

    /// The iroh ID and CORVAX x key behind an address (from its Beacon, with the bind checked). None: no record found.
    pub async fn resolve(&self, address: &str) -> Result<Option<(PublicKey, String)>> {
        let peer = self.peer.clone();
        let a = address.to_string();
        let Some(b) = tokio::task::spawn_blocking(move || peer.resolve(&a)).await? else { return Ok(None) };
        let g = b.field("g").first().cloned().unwrap_or_default();
        let sig = b.field("b").first().cloned().unwrap_or_default();
        let id = verify_bind(address, &json!({"g": g, "b": sig})).ok_or_else(|| anyhow!("that address isn't a Goober Swarm"))?;
        let x = b.x_pub().ok_or_else(|| anyhow!("record has no x key"))?;
        Ok(Some((id, hex(&x))))
    }
}

/// The iroh ID behind a CORVAX address, if the bind signature checks out.
pub fn verify_bind(address: &str, body: &Value) -> Option<PublicKey> {
    let id: PublicKey = body.get("g")?.as_str()?.parse().ok()?;
    let sig: [u8; 64] = unhex(body.get("b")?.as_str()?)?.try_into().ok()?;
    id.verify(bind_text(address).as_bytes(), &Signature::from_bytes(&sig)).ok()?;
    Some(id)
}

fn split(s: &str, max: usize) -> Vec<String> {
    let (mut out, mut cur) = (Vec::new(), String::new());
    for ch in s.chars() {
        if cur.len() + ch.len_utf8() > max { out.push(std::mem::take(&mut cur)); }
        cur.push(ch);
    }
    if !cur.is_empty() { out.push(cur); }
    out
}

fn reassemble(parts: &mut HashMap<String, (Vec<Option<String>>, Instant)>, from: &str, p: &Value) -> Option<Value> {
    let a = p.as_array()?;
    let (id, i, n, c) = (a.first()?.as_str()?, a.get(1)?.as_u64()? as usize, a.get(2)?.as_u64()? as usize, a.get(3)?.as_str()?);
    if n == 0 || n > 60 || i >= n { return None; }
    parts.retain(|_, (_, t)| t.elapsed() < Duration::from_secs(7 * 86400));
    if parts.len() > 64 { return None; }
    let key = format!("{from}/{id}");
    let e = parts.entry(key.clone()).or_insert_with(|| (vec![None; n], Instant::now()));
    if e.0.len() != n { return None; }
    e.0[i] = Some(c.to_string());
    if e.0.iter().all(|x| x.is_some()) {
        let text: String = parts.remove(&key)?.0.into_iter().map(|x| x.unwrap_or_default()).collect();
        return serde_json::from_str(&text).ok();
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key(b: u8) -> SecretKey { SecretKey::from_bytes(&[b; 32]) }

    fn bound(k: &SecretKey, address: &str) -> Value {
        json!({"g": k.public().to_string(), "b": hex(&k.sign(bind_text(address).as_bytes()).to_bytes())})
    }

    #[test]
    fn verify_bind_accepts_the_right_key_only() {
        let k = key(1);
        assert_eq!(verify_bind("addr-a", &bound(&k, "addr-a")), Some(k.public()));
        // signed by another key, but claiming k's ID
        let mut forged = bound(&key(2), "addr-a");
        forged["g"] = json!(k.public().to_string());
        assert_eq!(verify_bind("addr-a", &forged), None);
        // the right key, but bound to a different address
        assert_eq!(verify_bind("addr-b", &bound(&k, "addr-a")), None);
        assert_eq!(verify_bind("addr-a", &json!({"g": k.public().to_string()})), None);
    }

    #[test]
    fn split_keeps_parts_small_and_whole_characters() {
        let text = "aé€😀".repeat(50);
        let parts = split(&text, 7);
        assert!(parts.iter().all(|p| p.len() <= 7 && !p.is_empty()));
        assert_eq!(parts.concat(), text);
        assert!(split("", 7).is_empty());
    }

    fn feed(parts: &mut HashMap<String, (Vec<Option<String>>, Instant)>, from: &str, id: &str, chunks: &[String],
            order: &[usize]) -> Option<Value> {
        let n = chunks.len();
        let mut out = None;
        for &i in order { out = reassemble(parts, from, &json!([id, i, n, chunks[i]])); }
        out
    }

    #[test]
    fn reassemble_out_of_order() {
        let body = json!({"text": "x".repeat(100), "n": 7});
        let chunks = split(&body.to_string(), 30);
        assert!(chunks.len() >= 3);
        let mut order: Vec<usize> = (0..chunks.len()).rev().collect();
        order.swap(0, 1);
        let mut parts = HashMap::new();
        assert_eq!(feed(&mut parts, "peer", "id1", &chunks, &order), Some(body));
        assert!(parts.is_empty());
    }

    #[test]
    fn reassemble_waits_for_a_missing_part() {
        let body = json!({"text": "y".repeat(100)});
        let chunks = split(&body.to_string(), 30);
        let mut parts = HashMap::new();
        let all_but_first: Vec<usize> = (1..chunks.len()).collect();
        assert_eq!(feed(&mut parts, "peer", "id2", &chunks, &all_but_first), None);
        // another sender's part 0 does not complete it
        assert_eq!(reassemble(&mut parts, "other", &json!(["id2", 0, chunks.len(), chunks[0]])), None);
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id2", 0, chunks.len(), chunks[0]])), Some(body));
    }

    #[test]
    fn reassemble_rejects_bad_part_counts() {
        let mut parts = HashMap::new();
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id3", 0, 61, "x"])), None);   // too many parts
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id3", 0, 0, "x"])), None);
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id3", 2, 2, "x"])), None);    // index past the end
        assert!(parts.is_empty());
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id4", 0, 2, "{"])), None);
        assert_eq!(reassemble(&mut parts, "peer", &json!(["id4", 1, 3, "}"])), None);    // count changed mid-way
    }
}
