"""Small, dependency-free credential and browser-session primitives.

This module deliberately does not install middleware or expose an endpoint. Callers must
explicitly wire authentication across HTTP, WebSocket, and MCP before claiming the service
is authenticated.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path


MAX_SESSION_SECONDS = 30 * 86400  # #62: a browser login lasts up to 30 days

# scrypt parameters for the web app password (#62): OWASP's recommended N=2^17, r=8, p=1 (128 MiB, a fraction of a
# second). Stored with each hash so they can be raised later without breaking existing passwords.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1
PASSWORD_MIN, PASSWORD_MAX = 10, 256


class AuthConfigurationError(RuntimeError):
    """Credential storage is unsafe or malformed; fail closed rather than replacing it."""


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError("invalid encoded value")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def load_or_create_secret(path) -> bytes:
    """Load a 256-bit secret or create it atomically in a private config directory.

    Existing symlinks, non-regular files, permissive modes, malformed JSON, and invalid
    secrets are rejected. The secret is intentionally stored locally for server-side use.
    """
    path = Path(path).expanduser()
    parent = path.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        parent.chmod(0o700)
    except OSError as exc:
        raise AuthConfigurationError("cannot secure credential directory") from exc

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        secret = secrets.token_bytes(32)
        payload = json.dumps({"version": 1, "secret": _encode(secret)}, separators=(",", ":")).encode()
        tmp_name = None
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".auth-", dir=str(parent))
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(tmp_name, path, follow_symlinks=False)
            except FileExistsError:
                pass
        except OSError as exc:
            raise AuthConfigurationError("cannot create credential file safely") from exc
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except FileNotFoundError:
                    pass
        return load_or_create_secret(path)
    except OSError as exc:
        raise AuthConfigurationError("cannot open credential file safely") from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise AuthConfigurationError("credential file must be regular and mode 0600 or stricter")
        with os.fdopen(fd, "rb") as handle:
            fd = -1   # the handle owns it now: closing it again could close another thread's file (EBADF there)
            raw = handle.read(4097)
        if len(raw) > 4096:
            raise AuthConfigurationError("credential file is too large")
        data = json.loads(raw)
        if set(data) != {"version", "secret"} or data["version"] != 1:
            raise AuthConfigurationError("unsupported credential file format")
        secret = _decode(data["secret"])
        if len(secret) != 32:
            raise AuthConfigurationError("credential secret must be 256 bits")
        return secret
    except AuthConfigurationError:
        raise
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise AuthConfigurationError("credential file is malformed") from exc
    finally:
        if fd >= 0:
            os.close(fd)


def format_bearer_token(secret: bytes) -> str:
    """Return the printable bearer representation for an explicit local operator setup flow."""
    if not isinstance(secret, bytes) or len(secret) != 32:
        raise ValueError("credential secret must be 256 bits")
    return _encode(secret)


def verify_bearer_token(secret: bytes, supplied: str) -> bool:
    """Constant-time verification for the raw 256-bit bearer token representation."""
    try:
        candidate = _decode(supplied)
    except (ValueError, TypeError):
        return False
    return len(candidate) == 32 and hmac.compare_digest(secret, candidate)


def create_session(secret: bytes, *, now=None, ttl_seconds=3600):
    """Return a signed opaque session token and its CSRF token."""
    if not isinstance(ttl_seconds, int) or not 60 <= ttl_seconds <= MAX_SESSION_SECONDS:
        raise ValueError("session lifetime must be between 60 seconds and 30 days")
    issued = int(time.time() if now is None else now)
    claims = {"v": 1, "iat": issued, "exp": issued + ttl_seconds, "csrf": _encode(secrets.token_bytes(24))}
    payload = _encode(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    signature = _encode(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())
    return payload + "." + signature, claims["csrf"]


def verify_session(secret: bytes, token: str, *, now=None):
    """Return validated session claims or None; malformed and expired sessions fail closed."""
    if not isinstance(token, str) or len(token) > 2048 or token.count(".") != 1:
        return None
    payload, signature = token.split(".", 1)
    expected = _encode(hmac.new(secret, payload.encode("ascii", "ignore"), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        claims = json.loads(_decode(payload))
        current = int(time.time() if now is None else now)
        if set(claims) != {"v", "iat", "exp", "csrf"} or claims["v"] != 1:
            return None
        if not isinstance(claims["iat"], int) or not isinstance(claims["exp"], int):
            return None
        if claims["iat"] > current + 30 or claims["exp"] <= current or claims["exp"] - claims["iat"] > MAX_SESSION_SECONDS:
            return None
        if len(_decode(claims["csrf"])) != 24:
            return None
        return claims
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def verify_csrf_token(claims, supplied: str) -> bool:
    """Constant-time comparison of a request CSRF token against its signed session claim."""
    if not isinstance(supplied, str) or not isinstance(claims, dict):
        return False
    expected = claims.get("csrf")
    return isinstance(expected, str) and hmac.compare_digest(expected, supplied)


# ---------------- web app password (#62) ----------------

def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32,
                          maxmem=256 * 1024 * 1024)


def password_problem(password) -> str:
    """Why a new password is not acceptable, or '' when it is."""
    if not isinstance(password, str):
        return "The password must be text."
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX} characters."
    if password.strip() != password:
        return "The password can't start or end with spaces."
    return ""


def hash_password(password: str, *, generation: int = 0) -> dict:
    """A password record: scrypt hash, salt, parameters and the session generation it belongs to."""
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    salt = secrets.token_bytes(16)
    return {"version": 1, "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _encode(salt),
            "hash": _encode(_scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)), "generation": generation}


def verify_password(record, password) -> bool:
    """Constant-time check of a password against a stored record; anything malformed is a mismatch."""
    if not isinstance(record, dict) or not isinstance(password, str) or not 0 < len(password) <= PASSWORD_MAX:
        return False
    try:
        n, r, p = record["n"], record["r"], record["p"]
        if not all(isinstance(x, int) for x in (n, r, p)) or n > 2 ** 20 or r > 16 or p > 4:
            return False
        expected = _decode(record["hash"])
        return hmac.compare_digest(expected, _scrypt(password, _decode(record["salt"]), n, r, p))
    except (KeyError, ValueError, TypeError, MemoryError):
        return False


_PASSWORD_KEYS = {"version", "n", "r", "p", "salt", "hash", "generation"}


def load_password(path):
    """The stored password record, or None when no password has been set. Unsafe files fail closed."""
    path = Path(path).expanduser()
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AuthConfigurationError("cannot open password file safely") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise AuthConfigurationError("password file must be regular and mode 0600 or stricter")
        with os.fdopen(fd, "rb") as handle:
            fd = None
            raw = handle.read(4097)
        if len(raw) > 4096:
            raise AuthConfigurationError("password file is too large")
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != _PASSWORD_KEYS or record["version"] != 1 \
                or not isinstance(record["generation"], int) or record["generation"] < 0:
            raise AuthConfigurationError("unsupported password file format")
        return record
    except AuthConfigurationError:
        raise
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise AuthConfigurationError("password file is malformed") from exc
    finally:
        if fd is not None:
            os.close(fd)


def store_password(path, record: dict, *, create_only: bool) -> bool:
    """Write a password record atomically (mode 0600). create_only: succeed only if no password exists yet, so two
    first-visit setups can't both win. Returns False when create_only finds one already there."""
    path = Path(path).expanduser()
    parent = path.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps(record, separators=(",", ":"), sort_keys=True).encode()
    fd, tmp_name = tempfile.mkstemp(prefix=".password-", dir=str(parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if create_only:
            try:
                os.link(tmp_name, path, follow_symlinks=False)
            except FileExistsError:
                return False
        else:
            os.replace(tmp_name, path)
            tmp_name = None
        return True
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass


def session_key(secret: bytes, generation: int) -> bytes:
    """The key sessions are signed with. Each password change bumps the generation, which ends every older session.
    Generation 0 signs with the secret itself, so sessions from before #62 stay valid until they expire."""
    if generation == 0:
        return secret
    return hmac.new(secret, b"goober-session:" + str(generation).encode(), hashlib.sha256).digest()
