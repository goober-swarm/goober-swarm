# Sourced by the provision scripts: installs only what this folder pins (#353). A download that doesn't match its checksum
# stops the build. One that can't be fetched only warns when the caller says so with `|| ...`.
PINS="${PINS:-/tmp/pins}"

pin() { python3 -c 'import json,sys
x = json.load(open(sys.argv[1]))
for k in sys.argv[2:]: x = x[k]
print(" ".join(x) if isinstance(x, list) else x)' "$PINS/pins.json" "$@"; }

pinned_file() {   # pinned_file <name in pins.json> <destination>
  local arch kind url
  arch="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
  url="$(pin files "$1" "$arch" url)"
  kind=sha256; pin files "$1" "$arch" sha256 >/dev/null 2>&1 || kind=sha512
  curl -fsSL --retry 3 -o "$2" "$url" || { echo "[!] could not download $1 from $url"; return 1; }
  matches "$2" "$kind" "$(pin files "$1" "$arch" "$kind")"
}

matches() {       # matches <file> <sha256|sha512> <checksum>: stops the build if it doesn't
  echo "$3  $1" | "${2}sum" -c --status - && return
  rm -f "$1"; echo "[!] STOPPED: $1 is not the file that is pinned (wrong $2)."; exit 1
}

apt_key() {       # apt_key <name in pins.json> <url> <keyring>: the key has to be the publisher's known one
  local tmp got
  tmp="$(mktemp)"
  curl -fsSL --retry 3 -o "$tmp" "$2"
  got="$(gpg --show-keys --with-colons "$tmp" | awk -F: '$1 == "pub" {p = 1} $1 == "fpr" && p {print $10; p = 0}')"
  [[ -n "$got" ]] || { echo "[!] STOPPED: no key at $2"; exit 1; }
  for k in $got; do
    [[ " $(pin apt_keys "$1") " == *" $k "* ]] || { echo "[!] STOPPED: $2 has a key that isn't pinned: $k"; exit 1; }
  done
  if grep -q "BEGIN PGP" "$tmp"; then gpg --dearmor < "$tmp"; else cat "$tmp"; fi | sudo tee "$3" >/dev/null
  sudo chmod go+r "$3"; rm -f "$tmp"
}
