//! Which CORVAX address belongs to which swarm (its iroh ID).
//!
//! The orchestrator tells us what friends *say* their address is: a claim. An address is proven once we have seen the
//! signed record or post of that address name the swarm (post.rs, `verify_bind`). Only proven addresses are told to
//! the orchestrator.
use std::collections::HashMap;

use iroh::PublicKey;
use serde_json::Value;

#[derive(Clone, Debug, PartialEq)]
pub struct Address { pub a: String, pub x: String }

#[derive(Default)]
pub struct Book { claims: HashMap<PublicKey, Address>, proven: HashMap<PublicKey, String> }

/// Of swarms that aren't friends (invites, the plaza).
const MAX_OTHERS: usize = 1000;

impl Book {
    /// The `cx` of the orchestrator's friends message: {"<iroh ID>": {"a", "x"}}. Older ones have none.
    pub fn claim(&mut self, cx: &Value) {
        self.claims = cx.as_object().into_iter().flatten().filter_map(|(id, v)| {
            Some((id.parse().ok()?, Address { a: v["a"].as_str()?.into(), x: v["x"].as_str()?.into() }))
        }).collect();
    }

    /// The address's own signature named this swarm. True when that is news.
    pub fn prove(&mut self, id: PublicKey, a: &str) -> bool {
        if self.proven.get(&id).is_some_and(|x| x == a) { return false }
        self.proven.retain(|_, x| x != a);              // the same swarm, with a new iroh key
        if self.proven.len() >= MAX_OTHERS + self.claims.len() { let c = &self.claims; self.proven.retain(|id, _| c.contains_key(id)); }
        self.proven.insert(id, a.into());
        true
    }

    pub fn address(&self, id: &PublicKey) -> Option<&str> { self.proven.get(id).map(String::as_str) }
    pub fn swarm(&self, a: &str) -> Option<PublicKey> { self.proven.iter().find(|(_, x)| *x == a).map(|(id, _)| *id) }

    /// The only friend who says that this is their address.
    pub fn claimed(&self, a: &str) -> Option<PublicKey> {
        let mut who = self.claims.iter().filter(|(_, x)| x.a == a).map(|(id, _)| *id);
        who.next().filter(|_| who.next().is_none())
    }
    /// The key to seal post to, as this friend said with the address.
    pub fn post_key(&self, id: &PublicKey, a: &str) -> Option<&str> { self.claims.get(id).filter(|x| x.a == a).map(|x| x.x.as_str()) }

    /// Claims to check: (swarm, address).
    pub fn open(&self) -> Vec<(PublicKey, String)> {
        self.claims.iter().filter(|(id, x)| self.address(id) != Some(&x.a)).map(|(id, x)| (*id, x.a.clone())).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use iroh::SecretKey;
    use serde_json::json;

    fn id(n: u8) -> PublicKey { SecretKey::from_bytes(&[n; 32]).public() }
    fn claims(of: &[(u8, &str)]) -> Value { of.iter().map(|(n, a)| (id(*n).to_string(), json!({"a": a, "x": format!("x-{a}")}))).collect::<serde_json::Map<_, _>>().into() }

    #[test]
    fn a_claim_is_no_proof() {
        let mut b = Book::default();
        b.claim(&claims(&[(1, "one"), (2, "two")]));
        assert_eq!((b.address(&id(1)), b.swarm("one"), b.open().len()), (None, None, 2));
        assert_eq!((b.claimed("one"), b.post_key(&id(1), "one")), (Some(id(1)), Some("x-one")));
        assert!(b.prove(id(1), "one") && !b.prove(id(1), "one"));
        assert_eq!((b.address(&id(1)), b.swarm("one")), (Some("one"), Some(id(1))));
        assert_eq!(b.open(), [(id(2), "two".to_string())]);
        b.claim(&json!(null));                                   // an older orchestrator says nothing about addresses
        assert_eq!((b.claimed("two"), b.open().len()), (None, 0));
    }

    #[test]
    fn two_friends_with_one_address_have_none() {
        let mut b = Book::default();
        b.claim(&claims(&[(1, "one"), (2, "one")]));
        assert_eq!(b.claimed("one"), None);
    }

    #[test]
    fn an_address_belongs_to_one_swarm() {
        let mut b = Book::default();
        b.prove(id(1), "one");
        assert!(b.prove(id(2), "one"));                          // it has a new iroh key
        assert_eq!((b.swarm("one"), b.address(&id(1))), (Some(id(2)), None));
    }

    #[test]
    fn strangers_do_not_fill_it_up() {
        let mut b = Book::default();
        b.claim(&claims(&[(1, "one")]));
        b.prove(id(1), "one");
        for n in 0..MAX_OTHERS + 10 {
            let mut k = [9; 32]; k[..8].copy_from_slice(&n.to_be_bytes());
            b.prove(SecretKey::from_bytes(&k).public(), &format!("a{n}"));
        }
        assert!(b.proven.len() <= MAX_OTHERS + 1);
        assert_eq!(b.address(&id(1)), Some("one"));
    }
}
