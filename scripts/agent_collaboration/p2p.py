"""Short-lived direct links between two explicitly paired native sessions."""

import hashlib
import hmac
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import time
from pathlib import Path

from . import direct, native
from .direct import Stop

PRIVATE = tuple(
    ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
MAX_FRAME = 16384
HEARTBEAT = 12
WAIT = 120
CERTIFICATE_CONFIG = b"""[req]
distinguished_name=dn
prompt=no
x509_extensions=peer_cert
[dn]
CN=peer.invalid
[peer_cert]
basicConstraints=critical,CA:FALSE
subjectAltName=DNS:peer.invalid
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth,serverAuth
subjectKeyIdentifier=hash
"""


def options(sub):
    prepare = sub.add_parser(
        "prepare", help="Prepare one temporary Codex ↔ Claude Code link (no sockets)"
    )
    prepare.add_argument("name")
    prepare.add_argument("--with", dest="contact", required=True)
    prepare.add_argument(
        "--topic", help="Omit on both computers to review every message"
    )
    prepare.add_argument("--minutes", type=int, default=30)
    prepare.add_argument(
        "--out",
        type=Path,
        required=True,
        help="New file for your public certificate (.pem)",
    )
    for action in ("listen", "connect"):
        cmd = sub.add_parser(
            action, help="Keep a single authenticated P2P link open in this process"
        )
        cmd.add_argument("address", help="Explicit private IPv4:port (1024-65535)")
        cmd.add_argument("--peer-cert", type=Path, required=True)
        cmd.add_argument(
            "--pin",
            required=True,
            help="SHA-256 fingerprint confirmed by the other owner",
        )


def endpoint(value):
    try:
        address, port = value.split(":")
        ip = ipaddress.IPv4Address(address)
        if (
            (address == "127.0.0.1" or any(ip in n for n in PRIVATE))
            and re.fullmatch("[0-9]{4,5}", port)
            and 1024 <= int(port) <= 65535
        ):
            return address, int(port)
    except ValueError:
        pass
    raise Stop("invalid_private_endpoint")


def card_path(root, peer):
    return root / "pairs" / (hashlib.sha256(peer.encode()).hexdigest() + ".json")


def reserved(root, peer):
    path = card_path(root, peer)
    return path.parent.is_symlink() or path.is_symlink() or path.exists()


def current(root, peer, revision):
    path = card_path(root, peer)
    try:
        direct.files(path.parent)
        return (
            not path.is_symlink()
            and path.stat().st_size <= 16384
            and hashlib.sha256(path.read_bytes()).hexdigest() == revision
        )
    except (OSError, Stop):
        return False


def paths(root, lease):
    if not re.fullmatch("[a-f0-9]{24}", lease):
        raise Stop("invalid_link")
    return (root / f"p2p-{lease}.crt", root / f"p2p-{lease}.key")


def discard_keys(root, lease):
    for path in paths(root, lease):
        path.unlink(missing_ok=True)


def generate(root, lease, output, *, days=1):
    cert, private = paths(root, lease)
    if output.suffix != ".pem" or output.exists() or output.is_symlink():
        raise Stop("new_public_pem_required")
    try:
        # Never put the key, owner name, session ID, or topic on the command line.
        subprocess.run(
            [
                "/usr/bin/openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-config",
                "/dev/stdin",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-sha256",
                "-nodes",
                "-days",
                str(days),
                "-keyout",
                str(private),
                "-out",
                str(cert),
            ],
            env={},
            input=CERTIFICATE_CONFIG,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=6,
        )
        private.chmod(0o600)
        pem = cert.read_text("ascii")
        pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
        with output.open("x", encoding="ascii") as fp:
            fp.write(pem)
        return pin
    except (OSError, ValueError, subprocess.SubprocessError):
        discard_keys(root, lease)
        raise Stop("certificate_creation_failed") from None


def reserve(session, live, catalog, who, peer, topic, minutes, lease, link):
    if who == peer or not 1 <= minutes <= 60:
        raise Stop("invalid_pair")
    if session.bound(live):
        raise Stop("already_joined")
    if any(n in live or native.provider(n, catalog) for n in (who, peer)):
        raise Stop("name_busy")
    other = link["peer_host"] = "claude" if session.host == "codex" else "codex"
    until = int(time.time()) + minutes * 60
    common = {
        "topic": topic,
        "allow_new": False,
        "until": until,
        "profiles": {who: None, peer: None},
    }
    live[who] = dict(
        common,
        host=session.host,
        session=session.token,
        lease=lease,
        contacts=[peer],
        p2p=link,
    )
    # A reservation has no usable local session ID.
    live[peer] = dict(
        common,
        host=other,
        session=None,
        lease=direct.uid(),
        contacts=[who],
        bridge=lease,
    )
    return until


def prepare(session, args):
    who, peer = native.alias(args.name), native.alias(args.contact)
    topic = native.label(args.topic, 120) if args.topic is not None else None
    with native.transaction(session.root) as (live, _, catalog):
        if any(reserved(session.root, n) for n in (who, peer)):
            raise Stop("name_busy")
        lease = direct.uid()
        link = {"stage": "prepared"}
        until = reserve(
            session, live, catalog, who, peer, topic, args.minutes, lease, link
        )
        pin = generate(session.root, lease, args.out)
    return {
        "status": "prepared",
        "name": who,
        "contact": peer,
        "peer_host": link["peer_host"],
        "certificate": str(args.out),
        "sha256": pin,
        "until": until,
        "listening": False,
    }


def drop(root, live, requests, who):
    owner = live.pop(who)
    peer = owner["contacts"][0]
    if live.get(peer, {}).get("bridge") == owner["lease"]:
        del live[peer]
    for key, item in list(requests.items()):
        if owner["lease"] in (item["sender"], item["recipient"]):
            del requests[key]
    discard_keys(root, owner["lease"])


def prune(root, live, requests, catalog, now):
    from . import participation

    for name, entry in list(live.items()):
        if "p2p" not in entry:
            continue
        link = entry["p2p"]
        if (
            entry["until"] <= now
            or link.get("heartbeat", entry["until"]) <= now
            or (
                "automatic" in link
                and not participation.matches(
                    link["automatic"], link["automatic"]["path"]
                )
            )
            or (
                "pair" in link and not current(root, entry["contacts"][0], link["pair"])
            )
            or name in catalog
            or entry["contacts"][0] in catalog
        ):
            drop(root, live, requests, name)


def read_certificate(path, pin):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2048:
        raise Stop("invalid_peer_certificate")
    try:
        pem = path.read_text(encoding="ascii")
        if pem.count("-----BEGIN") != 1 or pem.count("-----END") != 1:
            raise ValueError
        expected = ssl.PEM_cert_to_DER_cert(pem)
        if not re.fullmatch("[a-fA-F0-9]{64}", pin) or not hmac.compare_digest(
            hashlib.sha256(expected).hexdigest(), pin.lower()
        ):
            raise Stop("peer_pin_mismatch")
        return expected
    except (OSError, ValueError):
        raise Stop("invalid_peer_certificate") from None


def context_for(root, lease, expected, server):
    try:
        cert, private = paths(root, lease)
        if expected == ssl.PEM_cert_to_DER_cert(cert.read_text("ascii")):
            raise Stop("own_certificate")
        context = ssl.SSLContext(
            ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
        )
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cadata=expected)
        context.load_cert_chain(cert, private)
        if server:
            context.num_tickets = 0
        return context
    except (OSError, ValueError):
        raise Stop("invalid_peer_certificate") from None


def tls_context(root, lease, args):
    expected = read_certificate(args.peer_cert, args.pin)
    return context_for(root, lease, expected, args.action == "listen"), expected


def send(stream, data):
    wire = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(wire) > MAX_FRAME:
        raise Stop("frame_too_large")
    stream.settimeout(4)
    stream.sendall(len(wire).to_bytes(4, "big") + wire)


def receive(stream):
    deadline = time.monotonic() + 4

    def read_exact(length):
        buf = bytearray()
        while len(buf) < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Stop("link_timeout")
            stream.settimeout(remaining)
            chunk = stream.recv(length - len(buf))
            if not chunk:
                raise Stop("link_closed")
            buf.extend(chunk)
        return buf

    size = int.from_bytes(read_exact(4), "big")
    if not 0 < size <= MAX_FRAME:
        raise Stop("invalid_frame")
    data = read_exact(size)
    try:
        msg = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Stop("invalid_frame") from None
    if not isinstance(msg, dict):
        raise Stop("invalid_frame")
    return msg


class Link:
    """Only approved text and delivery transitions cross this one TLS connection."""

    def __init__(self, session, args):
        self.root = session.root
        self.sent = {}
        self.incoming = set()
        with native.transaction(self.root) as (live, _, _):
            self.who = session._me(live)
            entry = live.get(self.who, {})
            if entry.get("p2p", {}).get("stage") != "prepared":
                raise Stop("prepare_required")
            self.lease = entry["lease"]
            self.peer = entry["contacts"][0]
            self.recipient = live[self.peer]["lease"]
            self.topic = entry["topic"]
            self.topics = (self.topic,) if self.topic else ()
            self.host, self.peer_host = session.host, entry["p2p"]["peer_host"]
            self.until = entry["until"]
            self.context, self.expected = tls_context(self.root, self.lease, args)
            discard_keys(self.root, self.lease)
            entry["p2p"].update(stage="waiting", heartbeat=int(time.time()) + HEARTBEAT)

    def finish(self):
        with native.transaction(self.root) as (live, requests, _):
            if live.get(self.who, {}).get("lease") == self.lease:
                drop(self.root, live, requests, self.who)

    def check(self, live):
        entry = live.get(self.who)
        if (
            not entry
            or entry["lease"] != self.lease
            or live.get(self.peer, {}).get("lease") != self.recipient
        ):
            raise Stop("link_revoked")
        now = int(time.time())
        self.until = entry["until"]
        if entry["p2p"]["heartbeat"] <= now + HEARTBEAT // 2:
            entry["p2p"]["heartbeat"] = now + HEARTBEAT
        return entry

    def handshake(self, stream):
        if not hmac.compare_digest(stream.getpeercert(binary_form=True), self.expected):
            raise Stop("peer_pin_mismatch")
        with native.transaction(self.root) as (live, _, _):
            self.check(live)
        hello = {
            "protocol": "peer/1",
            "name": self.who,
            "contact": self.peer,
            "host": self.host,
            "topic": hashlib.sha256(self.topic.encode()).hexdigest()
            if self.topic
            else None,
        }
        send(stream, hello)
        reply = receive(stream)
        if reply != dict(hello, name=self.peer, contact=self.who, host=self.peer_host):
            raise Stop("peer_or_topic_mismatch")
        with native.transaction(self.root) as (live, _, _):
            self.check(live)["p2p"]["stage"] = "connected"

    def outgoing(self):
        with native.transaction(self.root) as (live, requests, _):
            self.check(live)
            for key, item in requests.items():
                if item["route"] != "p2p" or {item["sender"], item["recipient"]} != {
                    self.lease,
                    self.recipient,
                }:
                    continue
                state = item["status"]
                previous = self.sent.get(key)
                if item["sender"] == self.lease:
                    if state == "queued" and not previous:
                        data = {
                            "kind": "ask",
                            "text": item["question"],
                            "scoped": item["topic"] in self.topics,
                            "expires": item["until"],
                        }
                    elif state == "cancelled" and previous == "ask":
                        data = {"kind": "cancel"}
                    else:
                        continue
                elif state in ("received", "reply_review"):
                    data = {"kind": "received"}
                elif state == "answered":
                    data = {"kind": "answer", "text": item["answer"]}
                elif state == "declined":
                    data = {"kind": "decline"}
                else:
                    continue
                if data["kind"] != previous:
                    self.sent[key] = data["kind"]
                    return dict(data, id=key)
        return {}

    def accept(self, msg, *, scope=None):
        if msg == {}:
            return
        key = msg.get("id")
        kind = msg.get("kind")
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{24}", key):
            raise Stop("invalid_frame")
        with native.transaction(self.root) as (live, requests, _):
            self.check(live)
            now = int(time.time())
            if kind == "ask":
                topic = self.topic if scope is None else scope
                if (
                    set(msg) != {"id", "kind", "text", "scoped", "expires"}
                    or type(msg["scoped"]) is not bool
                    or (msg["scoped"] and topic not in self.topics)
                    or type(msg["expires"]) is not int
                    or msg["expires"] <= now
                    or key in self.incoming
                    or key in requests
                    or key in self.sent
                    or len(self.incoming) >= direct.LIMIT
                ):
                    raise Stop("invalid_or_repeated_question")
                text = direct.clean(msg["text"], 1000)
                if not text or any(
                    item["sender"] == self.recipient
                    and item["status"] in native.PENDING
                    for item in requests.values()
                ):
                    raise Stop("invalid_or_pending_question")
                self.incoming.add(key)
                requests[key] = {
                    "id": key,
                    "room_id": direct.uid(),
                    "from": self.peer,
                    "to": self.who,
                    "route": "p2p",
                    "sender": self.recipient,
                    "recipient": self.lease,
                    "profiles": {self.who: None, self.peer: None},
                    "topic": topic if msg["scoped"] else None,
                    "provider": self.peer_host,
                    "question": text,
                    "status": "queued",
                    "until": min(msg["expires"], now + direct.TTL, self.until),
                }
                return
            expected = {"id", "kind", "text"} if kind == "answer" else {"id", "kind"}
            if set(msg) != expected or kind not in (
                "received",
                "answer",
                "decline",
                "cancel",
            ):
                raise Stop("invalid_frame")
            item = requests.get(key)
            if kind == "cancel":
                if key not in self.incoming:
                    raise Stop("invalid_request")
                if item and item["sender"] == self.recipient:
                    del requests[key]
                return
            # Never accept replies to a draft or an unrelated local request.
            if self.sent.get(key) != "ask":
                raise Stop("invalid_request")
            if not item or item["status"] == "cancelled":
                return
            if item["sender"] != self.lease or item["status"] not in (
                "queued",
                "received",
            ):
                raise Stop("invalid_transition")
            if kind == "answer":
                text = direct.clean(msg["text"], 1000)
                if not text:
                    raise Stop("invalid_text")
                item.update(status="answered", answer=text)
            elif kind == "decline":
                item.update(status="declined", question="")
            else:
                item["status"] = "received"

    def record_sent(self, frame):
        if frame.get("kind") not in ("ask", "answer") or self.root != direct.ROOT:
            return
        with native.transaction(self.root) as (live, requests, _):
            self.check(live)
            item = requests.get(frame["id"])
            if item and {item["sender"], item["recipient"]} == {
                self.lease,
                self.recipient,
            }:
                item["room_sent"] = True

    def communicate(self, raw, server, emit):
        raw.settimeout(4)
        with self.context.wrap_socket(
            raw, server_side=server, server_hostname=None if server else "peer.invalid"
        ) as stream:
            self.handshake(stream)
            emit(
                {
                    "status": "connected",
                    "contact": self.peer,
                    "host": self.peer_host,
                }
            )
            while True:
                try:
                    outgoing = self.outgoing()
                except Stop as exc:
                    if str(exc) != "link_revoked":
                        raise
                    send(stream, {"kind": "closed"})
                    # Consume the peer's already-sent frame before closing TCP.
                    receive(stream)
                    return {"status": "closed", "reason": "local_ended"}
                send(stream, outgoing)
                message = receive(stream)
                if message == {"kind": "closed"}:
                    return {"status": "closed", "reason": "peer_ended"}
                self.record_sent(outgoing)
                self.accept(message)
                time.sleep(0.35)

    def listen(self, address, emit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(address)
            listener.listen(1)
            listener.settimeout(0.5)
            end = time.monotonic() + WAIT
            ip, port = listener.getsockname()
            emit({"status": "listening", "address": f"{ip}:{port}"})
            while time.monotonic() < end:
                with native.transaction(self.root) as (live, _, _):
                    self.check(live)
                try:
                    raw, _ = listener.accept()
                except TimeoutError:
                    continue
                listener.close()
                with raw:
                    return self.communicate(raw, True, emit)
            raise Stop("invitation_timeout")


def report(event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def run(session, args, emit=report):
    address = endpoint(args.address)
    link = Link(session, args)
    try:
        if args.action == "listen":
            return link.listen(address, emit)
        with socket.create_connection(address, timeout=4) as raw:
            return link.communicate(raw, False, emit)
    except ssl.SSLError:
        raise Stop("tls_authentication_failed") from None
    except (OSError, EOFError):
        raise Stop("link_interrupted") from None
    except KeyboardInterrupt:
        return {"status": "stopped"}
    finally:
        link.finish()
