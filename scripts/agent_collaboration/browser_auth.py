"""Opt-in trust for one local browser profile. Only the CLI can change trust."""

import base64
import hmac
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
import textwrap
import threading
import time
from pathlib import Path

from . import direct

REQUEST_TTL = 120
CHALLENGE_TTL = 30
RECORD = "console.browser"


def forget(root):
    (root / RECORD).unlink(missing_ok=True)


def valid_public(public):
    # Web Crypto's 2048-bit RSA public key (SPKI), base64, no PEM headers.
    return isinstance(public, str) and re.fullmatch(r"[A-Za-z0-9+/]{392}", public)


def verify(root, public, message, signature):
    """Use macOS's system verifier without loading code from the checkout."""
    if not isinstance(signature, str) or not re.fullmatch(
        r"[A-Za-z0-9+/]{342}==", signature
    ):
        return False
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        pub, sig = Path(tmp) / "key.pem", Path(tmp) / "signature"
        pub.write_text(
            "-----BEGIN PUBLIC KEY-----\n"
            + textwrap.fill(public, 64)
            + "\n-----END PUBLIC KEY-----\n"
        )
        sig.write_bytes(base64.b64decode(signature, validate=True))
        try:
            result = subprocess.run(
                [
                    "/usr/bin/openssl",
                    "dgst",
                    "-sha256",
                    "-verify",
                    str(pub),
                    "-signature",
                    str(sig),
                    "-sigopt",
                    "rsa_padding_mode:pss",
                    "-sigopt",
                    "rsa_pss_saltlen:32",
                ],
                input=message.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={},
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0


class BrowserAuth:
    def __init__(self, root, origin):
        self.root, self.origin = root, origin
        self.path = root / RECORD
        self.control = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.requests = {}
        self.challenges = {}
        self.session = None

    def registered(self):
        try:
            st = self.path.lstat()
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
                or st.st_nlink != 1
                or st.st_size > 1024
            ):
                return None
            record = json.loads(self.path.read_text())
            if (
                isinstance(record, dict)
                and record.get("origin") == self.origin
                and isinstance(record.get("id"), str)
                and re.fullmatch("[0-9a-f]{16}", record["id"])
                and valid_public(record.get("public"))
            ):
                return record
        except (ValueError, OSError):
            pass
        return None

    def accepts(self, auth):
        with self.lock:
            if not self.session or not hmac.compare_digest(
                auth, "Bearer " + self.session[1]
            ):
                return False
            return self.session[0] == self.registered()

    def reset(self):
        self.session = None
        self.requests.clear()
        self.challenges.clear()

    def handle(self, path, data, auth):
        # Bind each approval and challenge to exactly one request, including
        # across concurrent tabs. Drop a challenge even on a failed proof.
        with self.lock:
            now = time.monotonic()
            for entries in (self.requests, self.challenges):
                for key, (deadline, _) in list(entries.items()):
                    if deadline <= now:
                        del entries[key]
            if path in ("/browser/remember", "/browser/forget"):
                if not hmac.compare_digest(auth, "Bearer " + self.control):
                    return None
                if path == "/browser/forget" and not data:
                    forget(self.root)
                    self.reset()
                    return {"ok": True}
                if path != "/browser/remember" or set(data) != {"id"}:
                    return None
                code = data["id"]
                if not isinstance(code, str) or code not in self.requests:
                    return None
                _, public = self.requests.pop(code)
                record = {"id": code, "public": public, "origin": self.origin}
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as out:
                    json.dump(record, out)
                self.reset()
                return {"ok": True}
            if path == "/browser/request" and set(data) == {"public"}:
                if self.path.is_symlink() or self.path.exists():
                    raise direct.Stop("browser_registered")
                if len(self.requests) >= 8 or not valid_public(data["public"]):
                    return None
                code = secrets.token_hex(8)
                self.requests[code] = (now + REQUEST_TTL, data["public"])
                return {"id": code}
            record = self.registered()
            if not record:
                return None
            if path == "/browser/challenge" and data == {"id": record["id"]}:
                if len(self.challenges) >= 16:
                    return None
                nonce = secrets.token_urlsafe(32)
                self.challenges[nonce] = (now + CHALLENGE_TTL, record)
                return {"challenge": nonce}
            if path == "/browser/verify" and set(data) == {"challenge", "signature"}:
                nonce = data["challenge"]
                if not isinstance(nonce, str) or nonce not in self.challenges:
                    return None
                _, expected = self.challenges.pop(nonce)
                message = f"Peer browser v1\n{self.origin}\n{record['id']}\n{nonce}"
                if record != expected or not verify(
                    self.root, record["public"], message, data["signature"]
                ):
                    return None
                # Per-server credential for this profile, independent of the
                # standard launcher. Other tabs must also prove possession.
                if not self.session or self.session[0] != record:
                    self.session = (record, secrets.token_urlsafe(32))
                return {"session": self.session[1]}
            return None
