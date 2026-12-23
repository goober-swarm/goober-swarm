//! goober-link: connects Goober Swarms to each other over iroh (QUIC, dial by public key, hole punching, relays).
//!
//! Phase 0 (connectivity spike):
//!   goober-link id   [--key FILE]            print this swarm's ticket (its address, to share in an invite)
//!   goober-link serve [--key FILE] [--name N] answer pings from other swarms
//!   goober-link daemon [--key FILE] [--socket /run/goober/link.sock]
//!                                            the Gooberverse link: a service in the VM (see daemon.rs)
//!   goober-link ping TICKET|ID [--n 5]       connect, measure round trips and report direct vs relayed path
//!                                            (a bare ID is looked up through iroh's address lookup: no IPs needed)
//!
//! The key (~/.config/goober/link.key by default) is the swarm's identity: its public half is the address.
use std::{path::PathBuf, str::FromStr, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

use anyhow::{anyhow, bail, Context, Result};
use iroh::{
    endpoint::{presets, Connection},
    protocol::{AcceptError, ProtocolHandler, Router},
    Endpoint, EndpointAddr, EndpointId, SecretKey,
};
use iroh_tickets::endpoint::EndpointTicket;
use serde_json::json;

mod corvax;
mod daemon;
mod devices;
mod net;
mod plaza;
mod post;

const ALPN: &[u8] = b"goober/link/0";
pub(crate) const VERSE_ALPN: &[u8] = b"goober/verse/1";
const MAX_MSG: usize = 64 * 1024;

fn arg(args: &[String], flag: &str) -> Option<String> {
    args.iter().position(|a| a == flag).and_then(|i| args.get(i + 1).cloned())
}

pub(crate) fn key_path(args: &[String]) -> PathBuf {
    arg(args, "--key").map(PathBuf::from).unwrap_or_else(|| {
        PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into())).join(".config/goober/link.key")
    })
}

/// Load the swarm's secret key, creating it (mode 0600) on first use.
pub(crate) fn load_key(path: &PathBuf) -> Result<SecretKey> {
    if let Ok(bytes) = std::fs::read(path) {
        let arr: [u8; 32] = bytes.as_slice().try_into().map_err(|_| anyhow!("{} is not a 32-byte key", path.display()))?;
        return Ok(SecretKey::from_bytes(&arr));
    }
    let key = SecretKey::generate();
    if let Some(dir) = path.parent() { std::fs::create_dir_all(dir)?; }
    std::fs::write(path, key.to_bytes())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    }
    Ok(key)
}

async fn bind(key: Option<SecretKey>, accept: bool) -> Result<Endpoint> {
    let mut b = Endpoint::builder(presets::N0);
    if let Some(k) = key { b = b.secret_key(k); }
    if accept { b = b.alpns(vec![ALPN.to_vec()]); }
    let ep = b.bind().await.map_err(|e| anyhow!("bind: {e}"))?;
    // online = connected to a home relay, so others can reach us; don't hang forever without network
    if tokio::time::timeout(Duration::from_secs(15), ep.online()).await.is_err() {
        eprintln!("warning: no relay connection after 15s (offline?); direct addresses only");
    }
    Ok(ep)
}

/// "direct 12ms" / "relay 48ms": the path the connection uses right now.
pub(crate) fn path_of(conn: &Connection) -> String {
    let paths = conn.paths();
    let sel = paths.iter().find(|p| p.is_selected());
    match sel {
        Some(p) => format!("{} {}ms", if p.is_relay() { "relay" } else { "direct" }, p.rtt().as_millis()),
        None => "no path yet".into(),
    }
}

fn now() -> u64 { SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0) }

#[derive(Debug, Clone)]
struct Pong { name: String }

impl ProtocolHandler for Pong {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> {
        let who = conn.remote_id();
        println!("connected: {} ({})", who.fmt_short(), path_of(&conn));
        loop {   // one bi-stream per message: read a JSON request, answer with a JSON reply
            let Ok((mut send, mut recv)) = conn.accept_bi().await else { break };
            let Ok(req) = recv.read_to_end(MAX_MSG).await else { break };
            let req: serde_json::Value = serde_json::from_slice(&req).unwrap_or(json!(null));
            let reply = json!({"pong": req.get("ping"), "name": self.name, "time": now()});
            if send.write_all(reply.to_string().as_bytes()).await.is_err() || send.finish().is_err() { break; }
        }
        println!("closed: {} (last path: {})", who.fmt_short(), path_of(&conn));
        Ok(())
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("id") => {
            let ep = bind(Some(load_key(&key_path(&args))?), false).await?;
            println!("{}", EndpointTicket::new(ep.addr()));
            ep.close().await;
        }
        Some("serve") => {
            let name = arg(&args, "--name").unwrap_or_else(|| "a goober swarm".into());
            let ep = bind(Some(load_key(&key_path(&args))?), true).await?;
            println!("ticket: {}", EndpointTicket::new(ep.addr()));
            println!("id: {}  (waiting for pings, Ctrl+C to stop)", ep.id());
            let router = Router::builder(ep).accept(ALPN, Pong { name }).spawn();
            tokio::signal::ctrl_c().await?;
            router.shutdown().await.map_err(|e| anyhow!("shutdown: {e}"))?;
        }
        Some("daemon") => {
            let socket = arg(&args, "--socket").unwrap_or_else(|| "/run/goober/link.sock".into());
            daemon::run(load_key(&key_path(&args))?, socket).await?;
        }
        Some("ping") => {
            let target = args.get(1).context("usage: goober-link ping TICKET|ID [--n 5]")?;
            let addr: EndpointAddr = match EndpointId::from_str(target) {
                Ok(id) => id.into(),
                Err(_) => EndpointTicket::from_str(target).map_err(|e| anyhow!("not a ticket or ID: {e}"))?.into(),
            };
            let n: usize = arg(&args, "--n").and_then(|v| v.parse().ok()).unwrap_or(5);
            let ep = bind(None, false).await?;   // a throwaway identity is enough to ping
            let t0 = Instant::now();
            let conn = ep.connect(addr, ALPN).await.map_err(|e| anyhow!("connect: {e}"))?;
            println!("connected in {}ms via {}", t0.elapsed().as_millis(), path_of(&conn));
            let mut direct = false;
            for i in 0..n {
                let t = Instant::now();
                let (mut send, mut recv) = conn.open_bi().await?;
                send.write_all(json!({"ping": i}).to_string().as_bytes()).await?;
                send.finish()?;
                let reply: serde_json::Value = serde_json::from_slice(&recv.read_to_end(MAX_MSG).await?)?;
                let path = path_of(&conn);
                direct |= path.starts_with("direct");
                println!("#{i} {}ms round trip · {} · from {:?}", t.elapsed().as_millis(), path,
                         reply.get("name").and_then(|v| v.as_str()).unwrap_or("?"));
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            println!("result: {}", if direct { "DIRECT (hole punched)" } else { "RELAYED only" });
            conn.close(0u32.into(), b"bye");
            ep.close().await;
        }
        _ => bail!("usage: goober-link id|serve|daemon|ping TICKET   (see the top of src/main.rs)"),
    }
    Ok(())
}
