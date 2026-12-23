//! Two real `goober-link daemon` processes talk to each other on this machine (#246), each with a small stand-in for
//! its orchestrator on the Unix socket. The CORVAX anchor is the one from the crate's test tools, behind plain HTTP.
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::{TcpListener, TcpStream, UdpSocket},
    os::unix::net::{UnixListener, UnixStream},
    path::PathBuf,
    process::{Child, Command},
    sync::mpsc,
    time::{Duration, Instant},
};

use corvax::{net::Net, testing::LocalAnchor};
use iroh::SecretKey;
use serde_json::{json, Value};

const WAIT: Duration = Duration::from_secs(60);

/// Serve a `LocalAnchor` over HTTP; returns its URL.
fn anchor() -> String {
    let (store, listener) = (LocalAnchor::new(), TcpListener::bind("127.0.0.1:0").unwrap());
    let port = listener.local_addr().unwrap().port();
    let line = store.line().replace("@127.0.0.1:1", &format!("@127.0.0.1:{port}"));
    std::thread::spawn(move || for stream in listener.incoming().flatten() {
        let (store, line) = (store.clone(), line.clone());
        std::thread::spawn(move || answer(stream, &store, &line));
    });
    format!("http://127.0.0.1:{port}")
}

fn answer(stream: TcpStream, store: &LocalAnchor, line: &str) -> Option<()> {
    let mut r = BufReader::new(stream.try_clone().ok()?);
    let (mut head, mut length) = (String::new(), 0);
    r.read_line(&mut head).ok()?;
    loop {
        let mut h = String::new();
        if r.read_line(&mut h).ok()? <= 2 { break }
        if let Some(n) = h.to_lowercase().strip_prefix("content-length:") { length = n.trim().parse().ok()? }
    }
    let mut body = vec![0; length];
    r.read_exact(&mut body).ok()?;
    let (status, out) = if head.starts_with("GET") { ("200 OK", line.as_bytes().to_vec()) } else {
        match store.post("", &body, WAIT) { Ok(b) => ("200 OK", b), Err(_) => ("400 Bad Request", vec![]) }
    };
    let mut w = stream;
    write!(w, "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", out.len()).ok()?;
    w.write_all(&out).ok()
}

/// One swarm: a daemon process and our end of its socket.
struct Swarm {
    dir: PathBuf,
    env: [(&'static str, String); 2],
    program: String,
    listener: UnixListener,
    daemon: Child,
    socket: UnixStream,
    lines: mpsc::Receiver<Value>,
    held: Vec<Value>,                      // read while waiting for something else
    id: String,
    ticket: String,
    cx: Value,
}

impl Drop for Swarm {
    fn drop(&mut self) { self.stop(); let _ = std::fs::remove_dir_all(&self.dir); }
}

impl Swarm {
    fn start(program: String, key: &SecretKey, places: &str, anchor: &str) -> Swarm {
        let dir = std::env::temp_dir().join(format!("goober-link-{}", &key.public().to_string()[..12]));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("link.key"), key.to_bytes()).unwrap();
        let listener = UnixListener::bind(dir.join("sock")).unwrap();
        let env = [("GOOBER_LINK_LOCAL", places.to_string()), ("GOOBER_CORVAX_ANCHORS", anchor.to_string())];
        let (daemon, socket, lines) = Self::run(&program, &dir, &env, &listener);
        let mut s = Swarm { dir, env, program, listener, daemon, socket, lines, held: vec![], id: String::new(), ticket: String::new(), cx: json!(null) };
        s.hello();
        s
    }

    fn run(program: &str, dir: &std::path::Path, env: &[(&str, String)], listener: &UnixListener) -> (Child, UnixStream, mpsc::Receiver<Value>) {
        let daemon = Command::new(program).arg("daemon").arg("--key").arg(dir.join("link.key"))
            .arg("--socket").arg(dir.join("sock")).envs(env.iter().cloned()).spawn().unwrap();
        listener.set_nonblocking(true).unwrap();
        let until = Instant::now() + WAIT;
        let socket = loop {
            match listener.accept() {
                Ok((s, _)) => break s,
                Err(_) => { assert!(Instant::now() < until, "the daemon didn't connect"); std::thread::sleep(Duration::from_millis(20)) }
            }
        };
        socket.set_nonblocking(false).unwrap();
        let (tx, lines) = mpsc::channel();
        let r = BufReader::new(socket.try_clone().unwrap());
        std::thread::spawn(move || for l in r.lines().map_while(Result::ok) { if tx.send(serde_json::from_str(&l).unwrap()).is_err() { return } });
        (daemon, socket, lines)
    }

    /// Who the daemon says it is, once CORVAX is connected too.
    fn hello(&mut self) {
        let h = self.told("hello");
        (self.id, self.ticket, self.cx) = (h["id"].as_str().unwrap().into(), h["ticket"].as_str().unwrap().into(), h["cx"].clone());
        if self.cx.is_null() { let c = self.told("cx"); self.cx = json!({"a": c["a"], "x": c["x"]}); }
    }

    fn stop(&mut self) { let _ = self.daemon.kill(); let _ = self.daemon.wait(); }

    fn restart(&mut self) {
        self.held.clear();
        (self.daemon, self.socket, self.lines) = Self::run(&self.program, &self.dir, &self.env, &self.listener);
        self.hello();
    }

    fn say(&mut self, v: Value) { writeln!(self.socket, "{v}").unwrap() }

    /// The next line of this kind.
    fn told(&mut self, kind: &str) -> Value {
        if let Some(i) = self.held.iter().position(|v| v["t"] == kind) { return self.held.remove(i) }
        let until = Instant::now() + WAIT;
        loop {
            let v = self.lines.recv_timeout(until.saturating_duration_since(Instant::now())).unwrap_or_else(|_| panic!("no {kind} in time"));
            if v["t"] == kind { return v }
            self.held.push(v);
        }
    }

    /// Returns once the daemon knows: it takes lines in order, so it has read this one when it answers the next.
    fn friends(&mut self, ids: &[&str]) {
        self.say(json!({"t": "friends", "ids": ids}));
        self.say(json!({"t": "resolve", "ref": "read", "a": ""}));
        assert_eq!(self.told("resolved")["ref"], "read");
    }
    fn send(&mut self, to: &str, body: Value, post: Option<&Value>) {
        let mut m = json!({"t": "send", "ref": "r", "to": to, "body": body});
        if let Some(p) = post { m["post"] = p.clone() }
        self.say(m);
    }
    /// The next message from another swarm, answered with `reply`.
    fn answers(&mut self, reply: Value) -> Value {
        let m = self.told("msg");
        self.say(json!({"t": "verdict", "ref": m["ref"], "reply": reply}));
        m
    }
}

/// GOOBER_LINK_A and GOOBER_LINK_B: an earlier build for one of the two, to see that they still understand each other.
fn pair() -> (Swarm, Swarm) {
    let keys = [SecretKey::generate(), SecretKey::generate()];
    // Below the ports that systems hand out by themselves (from 32768): one of those could be taken before the daemon has it.
    let ports: Vec<UdpSocket> = keys.iter().map(|k| {
        let b = k.public();
        let start = 10_000 + u16::from_le_bytes([b.as_bytes()[0], b.as_bytes()[1]]) % 20_000;
        (start..).find_map(|p| UdpSocket::bind(("127.0.0.1", p)).ok()).unwrap()
    }).collect();
    let places: Vec<String> = keys.iter().zip(&ports).map(|(k, p)| format!("{}@{}", k.public(), p.local_addr().unwrap())).collect();
    let (places, anchor) = (places.join(","), anchor());
    drop(ports);
    let program = |x: &str| std::env::var(x).unwrap_or_else(|_| env!("CARGO_BIN_EXE_goober-link").into());
    (Swarm::start(program("GOOBER_LINK_A"), &keys[0], &places, &anchor), Swarm::start(program("GOOBER_LINK_B"), &keys[1], &places, &anchor))
}

#[test]
fn two_swarms_meet_and_talk() {
    let (mut a, mut b) = pair();
    a.friends(&[]);
    b.friends(&[]);

    // a stranger is refused, and the orchestrator never hears of it
    b.send(&a.id, json!({"t": "say", "text": "psst"}), None);
    let sent = b.told("sent");
    assert_eq!(sent["reply"]["t"], "refused", "{sent}");
    assert!(!a.held.iter().any(|v| v["t"] == "msg"));

    // an invite by CORVAX address: found, and the knock gets through
    let address = a.cx["a"].clone();
    b.say(json!({"t": "resolve", "ref": "r", "a": address}));
    let found = b.told("resolved");
    assert_eq!((&found["id"], &found["x"]), (&json!(a.id), &a.cx["x"]));
    b.send(&a.id, json!({"t": "knock", "secret": "s"}), None);
    let knock = a.answers(json!({"t": "ok"}));       // the first message A hears at all
    assert_eq!((&knock["from"], &knock["body"]), (&json!(b.id), &json!({"t": "knock", "secret": "s"})));
    let sent = b.told("sent");
    assert_eq!((&sent["ok"], &sent["reply"], &sent["peer"]), (&json!(true), &json!({"t": "ok"}), &json!(a.id)));

    // the same with the ticket of an older invite link
    let ticket = a.ticket.clone();
    b.send(&ticket, json!({"t": "knock", "secret": "old"}), None);
    assert_eq!(a.answers(json!({"t": "ok"}))["body"]["secret"], "old");
    assert_eq!(b.told("sent")["peer"], a.id);

    // friends: messages and replies, both ways
    a.friends(&[&b.id]);
    b.friends(&[&a.id]);
    for (from_a, text) in [(true, "hej"), (false, "æøå 🫠")] {
        let (x, y) = if from_a { (&mut a, &mut b) } else { (&mut b, &mut a) };
        x.send(&y.id, json!({"t": "say", "text": text}), None);
        let m = y.answers(json!({"t": "ok", "n": 1}));
        assert_eq!((&m["from"], &m["body"]), (&json!(x.id), &json!({"t": "say", "text": text})));
        assert_eq!(x.told("sent")["reply"], json!({"t": "ok", "n": 1}));
    }
}

#[test]
fn addresses_are_told_once_they_are_proven() {
    let (mut a, mut b) = pair();
    // an older orchestrator: a plain list. Nobody's address is known.
    a.friends(&[&b.id]);
    b.friends(&[&a.id]);
    let peer = loop { let p = a.told("peer"); if p["online"] == true { break p } };
    assert_eq!((&peer["id"], peer.get("a")), (&json!(b.id), None));

    // B says it has A's own address: its record names another swarm, so nothing comes of it
    let claim = |id: &str, cx: &Value| json!({"t": "friends", "ids": [id], "cx": {id: cx}});
    a.say(claim(&b.id, &a.cx.clone()));
    let of_a = a.cx["a"].as_str().unwrap().to_string();
    a.send(&b.id, json!({"t": "say", "text": "1"}), None);
    assert_eq!(b.answers(json!({"t": "ok"})).get("a"), None);
    assert_eq!(a.told("sent").get("a"), None);
    a.send(&of_a, json!({"t": "say", "text": "for myself"}), None);
    assert!(a.told("sent")["peer"] != json!(b.id), "never to the one who only says so");

    // its own address: checked, and told with everything about B
    a.say(claim(&b.id, &b.cx.clone()));
    let of_b = b.cx["a"].clone();
    let via = if std::env::var("GOOBER_LINK_B").is_ok() { "iroh" } else { "corvax" };
    loop {
        let p = a.told("peer");
        if p.get("a") == Some(&of_b) && p["via"] == via { break }
    }
    a.send(of_b.as_str().unwrap(), json!({"t": "say", "text": "2"}), None);        // and it is enough to reach it
    assert_eq!(b.answers(json!({"t": "ok"}))["body"]["text"], "2");
    let sent = a.told("sent");
    assert_eq!((&sent["ok"], &sent["peer"], &sent["a"]), (&json!(true), &json!(b.id), &of_b));
    b.send(&a.id, json!({"t": "say", "text": "3"}), None);
    assert_eq!(a.answers(json!({"t": "ok"}))["a"], of_b);

    // offline: the address is all it takes to leave post
    b.stop();
    a.send(of_b.as_str().unwrap(), json!({"t": "say", "text": "4"}), None);
    assert_eq!(a.told("sent")["reply"]["posted"], true);
}

#[test]
fn the_plaza_names_addresses_too() {
    let (mut a, mut b) = pair();
    for s in [&mut a, &mut b] { s.friends(&[]); s.say(json!({"t": "plaza", "on": true})); }
    for s in [&mut a, &mut b] { while s.told("plaza_state")["neighbors"].as_i64().unwrap_or(0) == 0 {} }
    a.say(json!({"t": "plaza_say", "ref": "p", "body": {"t": "say", "text": "hello all"}}));
    assert_eq!(a.told("plaza_sent")["ok"], true);
    let m = b.told("plaza_msg");
    assert_eq!((&m["from"], &m["body"]["text"]), (&json!(a.id), &json!("hello all")));
    if !["GOOBER_LINK_A", "GOOBER_LINK_B"].iter().any(|x| std::env::var(x).is_ok()) { assert_eq!(m["a"], a.cx["a"]) }
    b.say(json!({"t": "plaza_say", "ref": "p", "body": {"t": "say", "text": "hello you"}}));
    assert_eq!(a.told("plaza_msg")["body"]["text"], "hello you");
}

#[test]
fn post_waits_for_a_friend_who_is_away() {
    let (mut a, mut b) = pair();
    a.friends(&[&b.id]);
    b.friends(&[&a.id]);
    let (id, cx) = (b.id.clone(), b.cx.clone());
    b.stop();
    let big = "x".repeat(25_000);         // more than one part
    a.send(&id, json!({"t": "say", "text": big}), Some(&cx));
    let sent = a.told("sent");
    assert_eq!((&sent["ok"], &sent["reply"]), (&json!(true), &json!({"t": "ok", "posted": true})), "{sent}");

    b.restart();
    assert_eq!((&b.id, &b.cx), (&id, &cx), "the same swarm after a restart");
    // the post is fetched before the orchestrator has said who its friends are: it waits for that
    std::thread::sleep(Duration::from_secs(2));
    b.friends(&[&a.id]);
    let m = b.told("msg");
    assert_eq!((&m["from"], &m["body"]), (&json!(a.id), &json!({"t": "say", "text": big, "by_post": true})));
}
