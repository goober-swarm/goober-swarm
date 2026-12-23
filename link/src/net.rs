//! Connections to other swarms. The only file that knows they are iroh's (plaza.rs uses its gossip, for now).
//!
//! `Links` opens a connection to a swarm by its ID or ticket and keeps it for the next message. A message is one JSON
//! value on a stream of its own, at most MAX_MSG bytes, and so is the reply to it. Who may say what is up to the
//! `Handler`.
//!
//! GOOBER_LINK_LOCAL="<swarm ID>@127.0.0.1:<port>,..." is for tests. It keeps everything on this machine: no relay and
//! no address lookup. It says where each swarm listens, this one included. It only says where; who answers there is
//! still proven by its key.
use std::{collections::HashMap, future::Future, net::SocketAddr, pin::Pin, sync::{Arc, OnceLock}, time::Duration};

use anyhow::{anyhow, Context, Result};
use iroh::{
    address_lookup::memory::MemoryLookup,
    endpoint::{presets, Connection},
    protocol::{AcceptError, ProtocolHandler, Router},
    Endpoint, EndpointAddr, PublicKey, RelayMode, SecretKey,
};
use iroh_gossip::Gossip;
use iroh_tickets::endpoint::EndpointTicket;
use serde_json::{json, Value};
use tokio::sync::Mutex;

/// Between daemons.
pub const VERSE: &[u8] = b"goober/verse/1";
/// For `goober-link serve` and `ping`.
pub const PING: &[u8] = b"goober/link/0";
const MAX_MSG: usize = 256 * 1024;
const T: Duration = Duration::from_secs(20);

/// What to do with a message from another swarm.
pub enum Answer {
    Reply(Value),
    /// Say this, then close the connection.
    Refuse(Value),
    /// Close without a word: it can't be answered now, so the sender should use the post box.
    Nothing,
}
pub type Handler = Arc<dyn Fn(PublicKey, Value) -> Pin<Box<dyn Future<Output = Answer> + Send>> + Send + Sync>;

/// Where to send something: a swarm's ID, or the ticket of an invite, which also says where it was last.
pub struct Target(EndpointAddr);
impl Target {
    pub fn parse(to: &str) -> Result<Target> {
        if let Ok(id) = to.parse::<PublicKey>() { return Ok(id.into()); }
        Ok(Target(to.parse::<EndpointTicket>().map_err(|e| anyhow!("not an ID or ticket: {e}"))?.into()))
    }
    pub fn id(&self) -> PublicKey { self.0.id }
}
impl From<PublicKey> for Target { fn from(id: PublicKey) -> Self { Target(id.into()) } }

pub struct Links { ep: Endpoint, proto: &'static [u8], open: Mutex<HashMap<PublicKey, Connection>>, router: OnceLock<Router> }

impl Links {
    pub async fn bind(key: SecretKey, proto: &'static [u8]) -> Result<Arc<Links>> {
        Ok(Self::on(endpoint(key).await?, proto))
    }
    fn on(ep: Endpoint, proto: &'static [u8]) -> Arc<Links> {
        Arc::new(Links { ep, proto, open: Mutex::default(), router: OnceLock::new() })
    }

    pub fn id(&self) -> PublicKey { self.ep.id() }
    pub fn ticket(&self) -> String { EndpointTicket::new(self.ep.addr()).to_string() }
    /// For the plaza. Pass it to `serve`.
    pub fn gossip(&self) -> Gossip { Gossip::builder().spawn(self.ep.clone()) }

    /// Take connections from now on.
    pub fn serve(&self, handler: Handler, gossip: Option<Gossip>) {
        let mut r = Router::builder(self.ep.clone()).accept(self.proto, Incoming(handler));
        if let Some(g) = gossip { r = r.accept(iroh_gossip::ALPN, g); }
        let _ = self.router.set(r.spawn());
    }

    /// The connection to a swarm that is open already.
    async fn kept(&self, id: &PublicKey) -> Option<Connection> {
        self.open.lock().await.get(id).filter(|c| c.close_reason().is_none()).cloned()
    }
    async fn dial(&self, to: Target) -> Result<Connection> {
        let id = to.id();
        let c = tokio::time::timeout(T, self.ep.connect(to.0, self.proto)).await
            .map_err(|_| anyhow!("timed out connecting"))?
            .map_err(|e| anyhow!("connect: {e}"))?;
        self.open.lock().await.insert(id, c.clone());
        Ok(c)
    }
    pub async fn connect(&self, to: Target) -> Result<()> { self.dial(to).await.map(|_| ()) }

    /// Send a message and wait for the reply to it.
    pub async fn request(&self, to: Target, body: &Value) -> Result<Value> {
        if let Some(c) = self.kept(&to.id()).await {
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

    /// "direct 12ms" / "relay 48ms": how the connection we opened to a swarm runs right now. Empty without one.
    pub async fn path(&self, id: &PublicKey) -> String { self.open.lock().await.get(id).map(path_of).unwrap_or_default() }

    /// Forget a connection that doesn't answer; the next message opens a new one.
    pub async fn forget(&self, id: &PublicKey) { self.open.lock().await.remove(id); }

    /// Close every connection we opened, except to these swarms.
    pub async fn close_except(&self, keep: impl Fn(&PublicKey) -> bool, why: &str) {
        self.open.lock().await.retain(|id, c| { let k = keep(id); if !k { c.close(0u32.into(), why.as_bytes()); } k });
    }

    /// Close everything.
    pub async fn shutdown(&self) {
        self.close_except(|_| false, "bye").await;
        if let Some(r) = self.router.get() { let _ = r.shutdown().await; }
        self.ep.close().await;
    }
}

fn path_of(conn: &Connection) -> String {
    match conn.paths().iter().find(|p| p.is_selected()) {
        Some(p) => format!("{} {}ms", if p.is_relay() { "relay" } else { "direct" }, p.rtt().as_millis()),
        None => "no path yet".into(),
    }
}

#[derive(Clone)]
struct Incoming(Handler);
impl std::fmt::Debug for Incoming { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("Incoming") } }
impl ProtocolHandler for Incoming {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> {
        let from = conn.remote_id();
        loop {
            let Ok((mut send, mut recv)) = conn.accept_bi().await else { break };
            let Ok(raw) = recv.read_to_end(MAX_MSG).await else { break };
            let (reply, last) = match (self.0)(from, serde_json::from_slice(&raw).unwrap_or(json!(null))).await {
                Answer::Reply(r) => (r, false),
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

pub fn local() -> Option<String> { std::env::var("GOOBER_LINK_LOCAL").ok().filter(|v| !v.trim().is_empty()) }

fn parse(places: &str) -> Result<Vec<(PublicKey, SocketAddr)>> {
    places.split(',').map(|p| {
        let (id, at) = p.trim().split_once('@').with_context(|| format!("GOOBER_LINK_LOCAL: not ID@address: {p}"))?;
        let at: SocketAddr = at.parse().with_context(|| format!("GOOBER_LINK_LOCAL: bad address: {at}"))?;
        if !at.ip().is_loopback() { return Err(anyhow!("GOOBER_LINK_LOCAL: not an address on this machine: {at}")) }
        Ok((id.parse().map_err(|_| anyhow!("GOOBER_LINK_LOCAL: bad swarm ID: {id}"))?, at))
    }).collect()
}

async fn endpoint(key: SecretKey) -> Result<Endpoint> {
    let bound = |e| anyhow!("bind: {e}");
    let Some(places) = local() else {
        let ep = Endpoint::builder(presets::N0).secret_key(key).bind().await.map_err(bound)?;
        // online = connected to a home relay, so others can reach us; don't hang forever without network
        if tokio::time::timeout(Duration::from_secs(15), ep.online()).await.is_err() {
            eprintln!("warning: no relay connection after 15s (offline?); direct addresses only");
        }
        return Ok(ep);
    };
    let (me, places, others) = (key.public(), parse(&places)?, MemoryLookup::new());
    let mut here = SocketAddr::from(([127, 0, 0, 1], 0));
    for (id, at) in places { if id == me { here = at } else { others.add_endpoint_info(EndpointAddr::new(id).with_ip_addr(at)) } }
    Endpoint::builder(presets::Minimal).relay_mode(RelayMode::Disabled).clear_ip_transports().bind_addr(here).map_err(|e| anyhow!("{e}"))?
        .address_lookup(others).secret_key(key).bind().await.map_err(bound)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Two swarms on this machine; the first knows where the second is.
    async fn two(handler: Handler) -> (Arc<Links>, Arc<Links>) {
        let at = |n: u8| async move {
            Endpoint::builder(presets::Minimal).relay_mode(RelayMode::Disabled).clear_ip_transports().bind_addr("127.0.0.1:0").unwrap()
                .secret_key(SecretKey::from_bytes(&[n; 32])).bind().await.unwrap()
        };
        let (a, b) = (at(1).await, at(2).await);
        let place = MemoryLookup::new();
        place.add_endpoint_info(b.bound_sockets().iter().fold(EndpointAddr::new(b.id()), |x, s| x.with_ip_addr(*s)));
        a.address_lookup().unwrap().add(place);
        let b = Links::on(b, VERSE);
        b.serve(handler, None);
        (Links::on(a, VERSE), b)
    }

    /// The other side closes the connection after a refusal, and that may only reach us while we send the next message.
    #[tokio::test(flavor = "multi_thread")]
    async fn a_message_right_after_a_refusal_arrives() {
        let (a, b) = two(Arc::new(|_, m| Box::pin(async { Answer::Refuse(m) }))).await;
        for n in 0..200 { assert_eq!(a.request(b.id().into(), &json!(n)).await.unwrap(), json!(n)) }
    }

    #[test]
    fn places_are_on_this_machine() {
        let id = SecretKey::from_bytes(&[1; 32]).public();
        assert_eq!(parse(&format!("{id}@127.0.0.1:7, {id}@[::1]:8")).unwrap().len(), 2);
        for bad in [format!("{id}@192.0.2.1:7"), format!("{id}"), "x@127.0.0.1:7".into(), format!("{id}@127.0.0.1")] {
            assert!(parse(&bad).is_err(), "{bad}");
        }
    }
}
