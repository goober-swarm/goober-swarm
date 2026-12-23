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
use std::{path::PathBuf, sync::Arc, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

use anyhow::{anyhow, bail, Context, Result};
use iroh::SecretKey;
use serde_json::{json, Value};

mod corvax;
mod daemon;
mod devices;
mod net;
mod plaza;
mod post;

use net::{Answer, Links, Target};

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

fn now() -> u64 { SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0) }

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("id") => {
            let links = Links::bind(load_key(&key_path(&args))?, net::PING).await?;
            println!("{}", links.ticket());
            links.shutdown().await;
        }
        Some("serve") => {
            let name = arg(&args, "--name").unwrap_or_else(|| "a goober swarm".into());
            let links = Links::bind(load_key(&key_path(&args))?, net::PING).await?;
            println!("ticket: {}", links.ticket());
            println!("id: {}  (waiting for pings, Ctrl+C to stop)", links.id());
            links.serve(Arc::new(move |from, req: Value| {
                println!("ping {} from {}", req["ping"], from.fmt_short());
                let reply = json!({"pong": req.get("ping"), "name": name, "time": now()});
                Box::pin(async { Answer::Reply(reply) })
            }), None);
            tokio::signal::ctrl_c().await?;
            links.shutdown().await;
        }
        Some("daemon") => {
            let socket = arg(&args, "--socket").unwrap_or_else(|| "/run/goober/link.sock".into());
            daemon::run(load_key(&key_path(&args))?, socket).await?;
        }
        Some("ping") => {
            let target = args.get(1).context("usage: goober-link ping TICKET|ID [--n 5]")?;
            let id = Target::parse(target)?.id();
            let n: usize = arg(&args, "--n").and_then(|v| v.parse().ok()).unwrap_or(5);
            let links = Links::bind(SecretKey::generate(), net::PING).await?;   // a throwaway identity is enough to ping
            let t0 = Instant::now();
            links.connect(Target::parse(target)?).await?;
            println!("connected in {}ms via {}", t0.elapsed().as_millis(), links.path(&id).await);
            let mut direct = false;
            for i in 0..n {
                let t = Instant::now();
                let reply = links.request(id.into(), &json!({"ping": i})).await?;
                let path = links.path(&id).await;
                direct |= path.starts_with("direct");
                println!("#{i} {}ms round trip · {} · from {:?}", t.elapsed().as_millis(), path, reply["name"].as_str().unwrap_or("?"));
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            println!("result: {}", if direct { "DIRECT (hole punched)" } else { "RELAYED only" });
            links.shutdown().await;
        }
        _ => bail!("usage: goober-link id|serve|daemon|ping TICKET   (see the top of src/main.rs)"),
    }
    Ok(())
}
