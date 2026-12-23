//! Finding plaza members through CORVAX (github.com/sloev/CORVAX), the universal signalling network.
//! We use its topics only: every swarm in the plaza publishes a signed presence record (10-minute lease) whose key is
//! its iroh endpoint id, and reads the others' records. Records are verified by the corvax crate; anchors are only a
//! meeting point and can't forge anyone. The plaza's messages themselves travel over iroh-gossip, never via CORVAX.
use std::{sync::Arc, time::{Duration, SystemTime, UNIX_EPOCH}};

use anyhow::{anyhow, Result};
use corvax::{net::Net, topic};
use iroh::{PublicKey, SecretKey};

/// Anchors with topic storage and post boxes over HTTPS (the Cloudflare Worker anchor). GOOBER_CORVAX_ANCHORS
/// (comma-separated URLs) replaces them, e.g. to test against a local anchor.
pub fn anchors() -> Vec<String> {
    std::env::var("GOOBER_CORVAX_ANCHORS").ok().filter(|v| !v.trim().is_empty())
        .map(|v| v.split(',').map(|x| x.trim().trim_end_matches('/').to_string()).collect())
        .unwrap_or_else(|| vec!["https://corvax.sloev.workers.dev".to_string()])
}
pub use corvax::topic::LEASE_MS;
const T: Duration = Duration::from_secs(10);

pub fn now_ms() -> u64 { SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0) }

/// corvax's blocking `Net`, over our async HTTPS client (called from spawn_blocking).
pub(crate) struct Https { pub(crate) http: reqwest::Client, rt: tokio::runtime::Handle }
impl Net for Https {
    fn post(&self, url: &str, body: &[u8], timeout: Duration) -> std::io::Result<Vec<u8>> {
        // On the runtime's threads: corvax calls this from threads with a small stack (its inbox poll has 96 KB).
        let (tx, rx) = std::sync::mpsc::channel();
        let request = self.http.post(url).header("content-type", "text/plain").body(body.to_vec()).timeout(timeout);
        self.rt.spawn(async move {
            let answer = async {
                let res = request.send().await.map_err(std::io::Error::other)?;
                if !res.status().is_success() { return Err(std::io::Error::other(format!("HTTP {}", res.status()))) }
                Ok(res.bytes().await.map_err(std::io::Error::other)?.to_vec())
            }.await;
            let _ = tx.send(answer);
        });
        rx.recv().map_err(std::io::Error::other)?
    }
}

#[derive(Clone)]
pub struct Corvax { pub(crate) net: Arc<Https> }

impl Corvax {
    pub fn new() -> Result<Self> {
        let roots = rustls::RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
        let tls = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
            .with_safe_default_protocol_versions()?.with_root_certificates(roots).with_no_client_auth();
        let http = reqwest::Client::builder().tls_backend_preconfigured(tls).user_agent("goober-link").build()?;
        Ok(Corvax { net: Arc::new(Https { http, rt: tokio::runtime::Handle::current() }) })
    }

    /// Publish (or renew) our presence; Ok if at least one anchor took it.
    pub async fn publish(&self, key: &SecretKey, topic: [u8; 32], seq: u64) -> Result<()> {
        let (net, key) = (self.net.clone(), key.clone());
        tokio::task::spawn_blocking(move || {
            let rec = topic::Record::make(topic, *key.public().as_bytes(), seq, now_ms() + LEASE_MS, |m| key.sign(m).to_bytes());
            let mut last = anyhow!("no anchors");
            for a in &anchors() {
                match topic::publish(&*net, &a, &[rec.clone()], T) {
                    Ok(s) if s.first().is_some_and(|x| x == "ok" || x == "dup") => return Ok(()),
                    Ok(s) => last = anyhow!("{a}: {s:?}"),
                    Err(e) => last = anyhow!("{a}: {e}"),
                }
            }
            Err(last)
        }).await?
    }

    /// Everyone else with a live presence in the topic.
    pub async fn find(&self, topic: [u8; 32], me: PublicKey) -> Vec<PublicKey> {
        let net = self.net.clone();
        tokio::task::spawn_blocking(move || {
            let mut out: Vec<PublicKey> = Vec::new();
            for a in &anchors() {
                for r in topic::find(&*net, &a, &[topic], now_ms(), T).unwrap_or_default() {
                    if let Ok(k) = PublicKey::from_bytes(&r.k) { if k != me && !out.contains(&k) { out.push(k) } }
                }
            }
            out
        }).await.unwrap_or_default()
    }
}

pub fn topic_id(name: &str) -> [u8; 32] { topic::topic_id(name).expect("topic name") }
