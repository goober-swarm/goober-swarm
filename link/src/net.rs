//! Connections to other swarms: one iroh endpoint, with two protocols on it.
//!
//!   - cx.rs: CORVAX connections, by CORVAX address. This is what swarms use.
//!   - old.rs: what goober-link spoke up to v2.11, for friends who haven't updated.
//!
//! `Links` picks one, and the rest of the daemon doesn't know which. A message is one JSON value of at most MAX_MSG
//! bytes, and so is the reply to it. Who may say what is up to the `Handler`.
//!
//! GOOBER_LINK_LOCAL="<swarm ID>@127.0.0.1:<port>,..." is for tests. It keeps everything on this machine: no relay and
//! no address lookup. It says where each swarm listens, this one included. It only says where; who answers there is
//! still proven by its key.
use std::{future::Future, net::SocketAddr, pin::Pin, sync::{Arc, OnceLock}, time::Duration};

use anyhow::{anyhow, Context, Result};
use iroh::{address_lookup::memory::MemoryLookup, endpoint::presets, protocol::Router, Endpoint, EndpointAddr, PublicKey, RelayMode, SecretKey};
use iroh_gossip::Gossip;
use iroh_tickets::endpoint::EndpointTicket;
use serde_json::Value;

use crate::{cx::{Cx, Missed}, old::{Incoming, Old}, post::Post};

/// Between daemons, up to v2.11.
pub const VERSE: &[u8] = b"goober/verse/1";
/// For `goober-link serve` and `ping`.
pub const PING: &[u8] = b"goober/link/0";
pub const MAX_MSG: usize = 256 * 1024;
pub const T: Duration = Duration::from_secs(20);

/// What to do with a message from another swarm.
pub enum Answer {
    Reply(Value),
    /// The same, to a swarm that isn't a friend: a CORVAX connection isn't kept for it.
    Stranger(Value),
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

pub struct Links { ep: Endpoint, proto: &'static [u8], old: Old, cx: OnceLock<Arc<Cx>>, router: OnceLock<Router> }

impl Links {
    pub async fn bind(key: SecretKey, proto: &'static [u8]) -> Result<Arc<Links>> { Ok(Self::on(endpoint(key).await?, proto)) }
    fn on(ep: Endpoint, proto: &'static [u8]) -> Arc<Links> {
        Arc::new(Links { old: Old::new(ep.clone(), proto), ep, proto, cx: OnceLock::new(), router: OnceLock::new() })
    }

    pub fn id(&self) -> PublicKey { self.ep.id() }
    pub fn ticket(&self) -> String { EndpointTicket::new(self.ep.addr()).to_string() }
    /// For the plaza. Pass it to `serve`.
    pub fn gossip(&self) -> Gossip { Gossip::builder().spawn(self.ep.clone()) }

    /// Take connections from now on. With `post`, CORVAX connections too: our address has to be published after this.
    pub fn serve(&self, handler: Handler, gossip: Option<Gossip>, post: Option<&Post>) {
        let mut r = Router::builder(self.ep.clone()).accept(self.proto, Incoming(handler.clone()));
        if let Some(g) = gossip { r = r.accept(iroh_gossip::ALPN, g); }
        if let Some(p) = post {
            let cx = Cx::start(p, self.ep.clone(), handler);
            for alpn in Cx::alpns() { r = r.accept(alpn, cx.incoming()); }
            let _ = self.cx.set(cx);
        }
        let _ = self.router.set(r.spawn());
    }

    pub async fn connect(&self, to: Target) -> Result<()> { self.old.dial(to.0).await.map(|_| ()) }

    /// Send a message and wait for the reply to it. `address`: the swarm's CORVAX address, when we know it.
    pub async fn request(&self, to: Target, address: Option<&str>, body: &Value) -> Result<Value> {
        if let (Some(cx), Some(a)) = (self.cx.get(), address) {
            match cx.request(a, body).await {
                Err(Missed::Older) => {}
                Err(Missed::Failed(e)) => return Err(e),
                Ok(reply) => return Ok(reply),
            }
        }
        self.old.request(to.0, body).await
    }

    /// "direct 12ms" / "relay 48ms": how the connection to a swarm runs right now. Empty without one.
    pub async fn path(&self, id: &PublicKey) -> String { self.route(id).await.1 }
    /// The same with the protocol: "corvax", or "iroh" for the older one. Only to show, and for tests.
    pub async fn route(&self, id: &PublicKey) -> (&'static str, String) {
        if let Some(p) = self.cx.get().and_then(|c| c.path(id)) { return ("corvax", p) }
        self.old.path(id).await.map(|p| ("iroh", p)).unwrap_or_default()
    }

    /// Forget a connection that doesn't answer; the next message opens a new one.
    pub async fn forget(&self, id: &PublicKey) {
        if let Some(c) = self.cx.get() { c.close_if(|x| x == id, "no answer"); }
        self.old.forget(id).await;
    }

    /// Close the connections to every swarm except these.
    pub async fn close_except(&self, keep: impl Fn(&PublicKey) -> bool, why: &'static str) {
        if let Some(c) = self.cx.get() { c.close_if(|id| !keep(id), why); }
        self.old.close_except(keep, why).await;
    }

    /// Close everything.
    pub async fn shutdown(&self) {
        self.close_except(|_| false, "bye").await;
        if let Some(r) = self.router.get() { let _ = r.shutdown().await; }
        self.ep.close().await;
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
        // iroh's network checks would reach every relay it knows, about 12 MB an hour
        let relays = corvax_iroh::Relays::default();
        let ep = Endpoint::builder(presets::N0).relay_mode(relays.mode()).secret_key(key).bind().await.map_err(bound)?;
        relays.follow(&ep);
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
    use serde_json::json;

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
        b.serve(handler, None, None);
        (Links::on(a, VERSE), b)
    }

    /// The other side closes the connection after a refusal, and that may only reach us while we send the next message.
    #[tokio::test(flavor = "multi_thread")]
    async fn a_message_right_after_a_refusal_arrives() {
        let (a, b) = two(Arc::new(|_, m| Box::pin(async { Answer::Refuse(m) }))).await;
        for n in 0..200 { assert_eq!(a.request(b.id().into(), None, &json!(n)).await.unwrap(), json!(n)) }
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
