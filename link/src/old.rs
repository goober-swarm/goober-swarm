//! The protocol of goober-link up to v2.11: plain iroh, one JSON message per stream and the reply on the same stream.
//!
//! Friends who haven't updated are still reached this way, and so is the swarm behind an old invite link (a ticket). It
//! is all in this file so that it can go once a release that speaks both has been out (#254). `ping` uses it too.
use std::{collections::HashMap, time::Duration};

use anyhow::{anyhow, Result};
use iroh::{endpoint::Connection, protocol::{AcceptError, ProtocolHandler}, Endpoint, EndpointAddr, PublicKey};
use serde_json::{json, Value};
use tokio::sync::Mutex;

use crate::net::{Answer, Handler, MAX_MSG, T};

pub struct Old { ep: Endpoint, proto: &'static [u8], open: Mutex<HashMap<PublicKey, Connection>> }

impl Old {
    pub fn new(ep: Endpoint, proto: &'static [u8]) -> Old { Old { ep, proto, open: Mutex::default() } }

    /// The connection to a swarm that is open already.
    async fn kept(&self, id: &PublicKey) -> Option<Connection> {
        self.open.lock().await.get(id).filter(|c| c.close_reason().is_none()).cloned()
    }
    pub async fn dial(&self, to: EndpointAddr) -> Result<Connection> {
        let id = to.id;
        let c = tokio::time::timeout(T, self.ep.connect(to, self.proto)).await
            .map_err(|_| anyhow!("timed out connecting"))?
            .map_err(|e| anyhow!("connect: {e}"))?;
        self.open.lock().await.insert(id, c.clone());
        Ok(c)
    }

    pub async fn request(&self, to: EndpointAddr, body: &Value) -> Result<Value> {
        if let Some(c) = self.kept(&to.id).await {
            match Self::ask(&c, body).await {
                // They were closing it just then (after a refusal, or a restart): use a new one. If they did get the
                // message, they get it twice, and their orchestrator knows it by its ID.
                Err(_) if c.close_reason().is_some() => {}
                done => return done,
            }
        }
        Self::ask(&self.dial(to).await?, body).await
    }
    async fn ask(c: &Connection, body: &Value) -> Result<Value> {
        let (mut send, mut recv) = c.open_bi().await?;
        send.write_all(body.to_string().as_bytes()).await?;
        send.finish()?;
        let reply = tokio::time::timeout(T, recv.read_to_end(MAX_MSG)).await.map_err(|_| anyhow!("no reply"))??;
        Ok(serde_json::from_slice(&reply).unwrap_or(json!({})))
    }

    pub async fn path(&self, id: &PublicKey) -> Option<String> { self.open.lock().await.get(id).filter(|c| c.close_reason().is_none()).map(path_of) }
    pub async fn forget(&self, id: &PublicKey) { self.open.lock().await.remove(id); }
    pub async fn close_except(&self, keep: impl Fn(&PublicKey) -> bool, why: &str) {
        self.open.lock().await.retain(|id, c| { let k = keep(id); if !k { c.close(0u32.into(), why.as_bytes()); } k });
    }
}

fn path_of(conn: &Connection) -> String {
    match conn.paths().iter().find(|p| p.is_selected()) {
        Some(p) => format!("{} {}ms", if p.is_relay() { "relay" } else { "direct" }, p.rtt().as_millis()),
        None => "no path yet".into(),
    }
}

#[derive(Clone)]
pub struct Incoming(pub Handler);
impl std::fmt::Debug for Incoming { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("Incoming") } }
impl ProtocolHandler for Incoming {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> {
        let from = conn.remote_id();
        loop {
            let Ok((mut send, mut recv)) = conn.accept_bi().await else { break };
            let Ok(raw) = recv.read_to_end(MAX_MSG).await else { break };
            let (reply, last) = match (self.0)(from, serde_json::from_slice(&raw).unwrap_or(json!(null))).await {
                Answer::Reply(r) | Answer::Stranger(r) => (r, false),
                Answer::Refuse(r) => (r, true),
                Answer::Nothing => break,
            };
            if send.write_all(reply.to_string().as_bytes()).await.is_err() || send.finish().is_err() { break; }
            if last {
                let _ = tokio::time::timeout(Duration::from_secs(5), send.stopped()).await;   // closing now would lose the reply
                break;
            }
        }
        Ok(())
    }
}
