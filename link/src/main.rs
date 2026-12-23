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
//! Its CORVAX identity is in a file next to it (link.corvax).
use std::{io::{ErrorKind, Write}, os::unix::fs::OpenOptionsExt, path::{Path, PathBuf}, sync::Arc, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

use anyhow::{bail, Context, Result};
use iroh::SecretKey;
use serde_json::{json, Value};

mod book;
mod corvax;
mod cx;
mod daemon;
mod devices;
mod net;
mod old;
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

/// Load the swarm's secret key, creating it on first use.
fn load_key(path: &Path) -> Result<SecretKey> { Ok(SecretKey::from_bytes(&load_secret(path, || SecretKey::generate().to_bytes())?)) }

/// The seed of the swarm's CORVAX identity, in a file of its own next to the key (link.key: link.corvax), so the
/// address stays the same whatever happens to the key. Swarms from before that file derived it from the key: they
/// save that one, and keep their address.
fn load_corvax(key_path: &Path, key: &SecretKey) -> Result<[u8; 32]> { load_secret(&key_path.with_extension("corvax"), || post::derived_seed(key)) }

/// 32 secret bytes from a file only we can read, made on first use. A file that is there but can't be right is an
/// error: a new secret would be a new swarm, and every friend would lose this one.
fn load_secret(path: &Path, make: impl FnOnce() -> [u8; 32]) -> Result<[u8; 32]> {
    let at = path.display();
    match std::fs::read(path) {
        Ok(b) => return match <[u8; 32]>::try_from(b.as_slice()) {
            Ok(s) if s != [0; 32] => Ok(s),
            _ => bail!("{at} is damaged ({} bytes, or empty ones). It holds this swarm's identity, so no new one is made: \
                        restore the file from a backup", b.len()),
        },
        Err(e) if e.kind() == ErrorKind::NotFound => {}
        Err(e) => bail!("can't read {at}, which holds this swarm's identity: {e}"),
    }
    let secret = make();
    if let Some(dir) = path.parent() { std::fs::create_dir_all(dir)?; }
    // whole or not at all, also when the machine stops halfway
    let new = path.with_added_extension("new");
    let _ = std::fs::remove_file(&new);
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&new).with_context(|| format!("can't write {}", new.display()))?;
    f.write_all(&secret)?;
    f.sync_all()?;
    std::fs::rename(&new, path)?;
    Ok(secret)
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
            }), None, None);
            tokio::signal::ctrl_c().await?;
            links.shutdown().await;
        }
        Some("daemon") => {
            let socket = arg(&args, "--socket").unwrap_or_else(|| "/run/goober/link.sock".into());
            let path = key_path(&args);
            let key = load_key(&path)?;
            daemon::run(key.clone(), load_corvax(&path, &key)?, socket).await?;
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
                let reply = links.request(id.into(), None, &json!({"ping": i})).await?;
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    struct Dir(PathBuf);
    impl Dir {
        fn new(name: &str) -> Dir {
            let d = std::env::temp_dir().join(format!("goober-link-{name}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&d);
            Dir(d)
        }
    }
    impl Drop for Dir { fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.0); } }

    #[test]
    fn the_corvax_identity_outlives_the_key() {
        let d = Dir::new("seed");
        let path = d.0.join("link.key");
        let key = load_key(&path).unwrap();
        assert_eq!(load_key(&path).unwrap().to_bytes(), key.to_bytes());
        let seed = load_corvax(&path, &key).unwrap();
        assert_eq!(seed, post::derived_seed(&key), "a swarm from before the file keeps its address");
        std::fs::remove_file(&path).unwrap();
        let new = load_key(&path).unwrap();
        assert_ne!(new.to_bytes(), key.to_bytes());
        assert_eq!(load_corvax(&path, &new).unwrap(), seed);
        for f in ["link.key", "link.corvax"] { assert_eq!(std::fs::metadata(d.0.join(f)).unwrap().permissions().mode() & 0o777, 0o600) }
        assert_eq!(std::fs::read_dir(&d.0).unwrap().count(), 2, "nothing left behind");
    }

    #[test]
    fn a_damaged_file_never_becomes_a_new_identity() {
        let d = Dir::new("damaged");
        let path = d.0.join("link.key");
        let key = load_key(&path).unwrap();
        let file = d.0.join("link.corvax");
        for bad in [&b""[..], &[1; 31], &[1; 33], &[0; 32]] {
            std::fs::write(&file, bad).unwrap();
            let e = load_corvax(&path, &key).unwrap_err().to_string();
            assert!(e.contains("link.corvax is damaged"), "{e}");
            assert_eq!(std::fs::read(&file).unwrap(), bad, "it is left as it was");
        }
        std::fs::remove_file(&file).unwrap();
        std::fs::create_dir(&file).unwrap();
        assert!(load_corvax(&path, &key).unwrap_err().to_string().contains("can't read"));
    }
}
