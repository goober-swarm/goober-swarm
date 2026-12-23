//! The daemon's iroh endpoint: on the internet, or on this machine only for tests.
//!
//! GOOBER_LINK_LOCAL="<swarm ID>@127.0.0.1:<port>,..." keeps everything on this machine: no relay and no address
//! lookup. It says where each swarm listens, this one included. It only says where; who answers there is still
//! proven by its key.
use std::{net::SocketAddr, time::Duration};

use anyhow::{anyhow, Context, Result};
use iroh::{address_lookup::memory::MemoryLookup, endpoint::presets, Endpoint, EndpointAddr, EndpointId, RelayMode, SecretKey};

pub fn local() -> Option<String> { std::env::var("GOOBER_LINK_LOCAL").ok().filter(|v| !v.trim().is_empty()) }

fn parse(places: &str) -> Result<Vec<(EndpointId, SocketAddr)>> {
    places.split(',').map(|p| {
        let (id, at) = p.trim().split_once('@').with_context(|| format!("GOOBER_LINK_LOCAL: not ID@address: {p}"))?;
        let at: SocketAddr = at.parse().with_context(|| format!("GOOBER_LINK_LOCAL: bad address: {at}"))?;
        if !at.ip().is_loopback() { return Err(anyhow!("GOOBER_LINK_LOCAL: not an address on this machine: {at}")) }
        Ok((id.parse().map_err(|_| anyhow!("GOOBER_LINK_LOCAL: bad swarm ID: {id}"))?, at))
    }).collect()
}

pub async fn endpoint(key: &SecretKey, alpns: Vec<Vec<u8>>) -> Result<Endpoint> {
    let bound = |e| anyhow!("bind: {e}");
    let Some(places) = local() else {
        let ep = Endpoint::builder(presets::N0).secret_key(key.clone()).alpns(alpns).bind().await.map_err(bound)?;
        let _ = tokio::time::timeout(Duration::from_secs(15), ep.online()).await;
        return Ok(ep);
    };
    let places = parse(&places)?;
    let me = key.public();
    let at = places.iter().find(|(id, _)| *id == me).context("GOOBER_LINK_LOCAL doesn't name this swarm")?.1;
    let others = MemoryLookup::new();
    for (id, at) in places.iter().filter(|(id, _)| *id != me) { others.add_endpoint_info(EndpointAddr::new(*id).with_ip_addr(*at)) }
    Endpoint::builder(presets::Minimal).relay_mode(RelayMode::Disabled).clear_ip_transports().bind_addr(at).map_err(|e| anyhow!("{e}"))?
        .address_lookup(others).secret_key(key.clone()).alpns(alpns).bind().await.map_err(bound)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn places_are_on_this_machine() {
        let id = SecretKey::from_bytes(&[1; 32]).public();
        assert_eq!(parse(&format!("{id}@127.0.0.1:7, {id}@[::1]:8")).unwrap().len(), 2);
        for bad in [format!("{id}@192.0.2.1:7"), format!("{id}"), "x@127.0.0.1:7".into(), format!("{id}@127.0.0.1")] {
            assert!(parse(&bad).is_err(), "{bad}");
        }
    }
}
