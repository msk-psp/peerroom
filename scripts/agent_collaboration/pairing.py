"""Pinned per-contact identities and session-gated, on-demand Peer delivery."""

import hashlib
import hmac
import json
import re
import socket
import ssl
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import direct, native, p2p
from .direct import Stop

ACTIONS = ("identity", "pair", "paired", "policy", "unpair", "online")
DAYS = 365


def room_key(card):
    # Stable across policy edits. A new pairing with the same alias is distinct.
    return hashlib.sha256(
        ("room/" + card["key"] + "/" + card["peer_pin"]).encode()
    ).hexdigest()


RETRIES = (0.5, 1, 2, 4, 8, 8)
STATES = {
    "ask": ("queued",),
    "received": ("received", "reply_review"),
    "cancel": ("cancelled",),
    "decline": ("declined",),
    "answer": ("answered",),
}


def options(sub):
    identity = sub.add_parser(
        "identity", help="Create a per-contact public certificate without connecting"
    )
    identity.add_argument("name")
    identity.add_argument("--with", required=True, dest="contact")
    identity.add_argument("--out", type=Path, required=True)
    for action, description in (
        (
            "pair",
            "Pin a peer certificate and approved endpoints without opening a socket",
        ),
        ("policy", "Replace this contact's sharing policy and stop the active window"),
        ("paired", "Check one contact without connecting"),
        ("unpair", "Stop this contact, revoke trust and remove its dedicated key"),
        (
            "online",
            "Participate in this window only. Automatically connect for approved traffic",
        ),
    ):
        cmd = sub.add_parser(action, help=description)
        cmd.add_argument("contact")
        if action == "pair":
            cmd.add_argument("--peer-cert", type=Path, required=True)
            cmd.add_argument("--pin", required=True)
        if action in ("pair", "policy"):
            cmd.add_argument(
                "--local",
                required=action == "pair",
                help="Allowed local private IPv4:port",
            )
            cmd.add_argument(
                "--remote",
                required=action == "pair",
                help="Allowed remote private IPv4:port",
            )
        if action == "online":
            cmd.add_argument("--minutes", type=int, default=30)
        if action in ("pair", "policy", "online"):
            group = cmd.add_mutually_exclusive_group(required=action == "policy")
            group.add_argument(
                "--topic", action="append", help="Exact approved topic, repeatable"
            )
            group.add_argument(
                "--review", action="store_true", help="Review each question and answer"
            )


def topics(args):
    values = [native.label(s, 120) for s in (args.topic or [])]
    if len(values) > 8 or len(set(values)) != len(values):
        raise Stop("invalid_topics")
    return values


def describe(card):
    return {
        "status": "paired" if "peer_pem" in card else "identity",
        **{
            k: card[k]
            for k in (
                "name",
                "contact",
                "host",
                "until",
                "sha256",
                "peer_pin",
                "topics",
                "local",
                "remote",
            )
            if k in card
        },
    }


def read_card(session, peer, path):
    if not p2p.reserved(session.root, peer):
        raise Stop("not_paired")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise Stop("invalid_pair")
    raw = path.read_bytes()
    card = json.loads(raw)
    if card["host"] != session.host or card["contact"] != peer:
        raise Stop("wrong_pair")
    return card, hashlib.sha256(raw).hexdigest()


def contexts(folder, card):
    cert, private = p2p.paths(folder, card["key"])
    for path in (cert, private):
        if path.is_symlink() or not path.is_file():
            raise Stop("invalid_identity")
    if stat.S_IMODE(private.stat().st_mode) != 0o600:
        raise Stop("invalid_identity")
    p2p.read_certificate(cert, card["sha256"])
    expected = ssl.PEM_cert_to_DER_cert(card["peer_pem"])
    if not hmac.compare_digest(hashlib.sha256(expected).hexdigest(), card["peer_pin"]):
        raise Stop("peer_pin_mismatch")
    return expected, *(
        p2p.context_for(folder, card["key"], expected, server)
        for server in (True, False)
    )


def configure(session, args, live, requests, catalog, path, peer):
    if args.action == "identity":
        name = native.alias(args.name)
        if name == peer or any(
            n in live or native.provider(n, catalog) or p2p.reserved(session.root, n)
            for n in (name, peer)
        ):
            raise Stop("name_busy")
        key = direct.uid()
        pin = p2p.generate(path.parent, key, args.out, days=DAYS)
        card = {
            "name": name,
            "contact": peer,
            "host": session.host,
            "key": key,
            "sha256": pin,
            "until": int(time.time()) + DAYS * 86400,
        }
        try:
            native._store(path, card)
        except OSError:
            p2p.discard_keys(path.parent, key)
            raise
        return dict(describe(card), certificate=str(args.out), listening=False)

    card, revision = read_card(session, peer, path)
    name = card["name"]
    if args.action == "paired":
        return describe(card)
    if args.action == "unpair" or args.action == "policy":
        if live.get(name, {}).get("p2p", {}).get("pair") == revision:
            p2p.drop(session.root, live, requests, name)
        if args.action == "unpair":
            path.unlink()
            p2p.discard_keys(path.parent, card["key"])
            if "automatic" in card:
                from . import participation

                participation.marker(session.root)
            return {"status": "unpaired", "contact": peer}

    if card["until"] <= time.time():
        raise Stop("identity_expired")
    if args.action == "pair":
        if "peer_pem" in card:
            raise Stop("already_paired")
        der = p2p.read_certificate(args.peer_cert, args.pin)
        card.update(peer_pem=ssl.DER_cert_to_PEM_cert(der), peer_pin=args.pin.lower())
    elif "peer_pem" not in card:
        raise Stop("not_paired")
    if any(native.provider(n, catalog) for n in (name, peer)) or p2p.reserved(
        session.root, name
    ):
        raise Stop("name_busy")
    if args.action == "online":
        return Online(session, live, catalog, card, revision, args)

    local = args.local or card["local"]
    remote = args.remote or card["remote"]
    a, b = p2p.endpoint(local), p2p.endpoint(remote)
    if a == b or (a[0] == "127.0.0.1") != (b[0] == "127.0.0.1"):
        raise Stop("invalid_pair_addresses")
    contexts(path.parent, card)
    was_auto = card.pop("automatic", None)
    card.update(local=local, remote=remote, topics=topics(args), owner=session.token)
    native._store(path, card)
    if was_auto:
        from . import participation

        participation.marker(session.root)
    return dict(describe(card), listening=False)


def run(session, args, emit=p2p.report):
    peer = native.alias(args.contact)
    path = p2p.card_path(session.root, peer)
    with native.transaction(session.root) as (live, requests, catalog):
        direct.files(path.parent)
        result = configure(session, args, live, requests, catalog, path, peer)
        if session.root == direct.ROOT and args.action in ("pair", "unpair", "online"):
            from . import journal

            journal.sync_peers(session.root)
    if args.action != "online":
        return result
    try:
        return result.serve(emit)
    except KeyboardInterrupt:
        return {"status": "stopped"}
    except OSError:
        raise Stop("listener_unavailable") from None
    finally:
        result.finish()


def scope_id(topic):
    return hashlib.sha256(topic.encode()).hexdigest() if topic else None


class Online(p2p.Link):
    """One window. Both directions can dial without an always-connected channel."""

    def __init__(self, session, live, catalog, card, revision, args):
        self.root, self.host = session.root, session.host
        self.who, self.peer = card["name"], card["contact"]
        self.local, self.remote = (
            p2p.endpoint(card["local"]),
            p2p.endpoint(card["remote"]),
        )
        self.lease, self.window = direct.uid(), direct.uid()
        self.topic = None
        self.automatic = getattr(args, "automatic", False)
        self.topics = topics(args)
        if card.get("automatic") and not self.automatic and self.topics:
            raise Stop("automatic_folder_required")
        if not self.topics and not args.review and session.token == card["owner"]:
            self.topics = card["topics"]
        if not set(self.topics) <= set(card["topics"]):
            raise Stop("topic_not_allowed")
        self.scopes = {scope_id(t): t for t in self.topics}
        self.sent, self.incoming = {}, set()
        self.bindings, self.accepted = {}, {}
        self.stopped = threading.Event()
        self.expected, self.server, self.client = contexts(self.root / "pairs", card)
        link = {
            "pair": revision,
            "room_contact": room_key(card),
            "stage": "starting",
            "topics": self.topics,
            "connections": 0,
            "delivery": "idle",
            "heartbeat": int(time.time()) + p2p.HEARTBEAT,
        }
        if self.automatic:
            link.update(automatic=card["automatic"], identity_until=card["until"])
        until = p2p.reserve(
            session,
            live,
            catalog,
            self.who,
            self.peer,
            None,
            args.minutes,
            self.lease,
            link,
        )
        self.until = min(until, card["until"])
        for n in (self.who, self.peer):
            live[n]["until"] = self.until
        self.recipient, self.peer_host = live[self.peer]["lease"], link["peer_host"]

    def update(self, **fields):
        with native.transaction(self.root) as (live, _, _):
            link = self.check(live)["p2p"]
            if fields.pop("delivered", False):
                link["connections"] += 1
            link.update(fields)

    def hello(self, scope):
        return {
            "protocol": "peer/2",
            "host": self.host,
            "name": self.who,
            "contact": self.peer,
            "window": self.window,
            "scope": scope,
        }

    def verify(self, stream):
        if not hmac.compare_digest(stream.getpeercert(binary_form=True), self.expected):
            raise Stop("peer_pin_mismatch")
        self.update()

    def negotiate(self, hello, scope):
        window = hello.get("window")
        if (
            not isinstance(window, str)
            or not re.fullmatch("[0-9a-f]{24}", window)
            or hello
            != dict(
                self.hello(scope),
                host=self.peer_host,
                name=self.peer,
                contact=self.who,
                window=window,
            )
        ):
            raise Stop("peer_mismatch")
        return window

    def inbound(self, raw):
        raw.settimeout(4)
        with self.server.wrap_socket(raw, server_side=True) as stream:
            self.verify(stream)
            hello = p2p.receive(stream)
            scope = hello.get("scope")
            window = self.negotiate(hello, scope)
            if scope is not None and (
                not isinstance(scope, str) or scope not in self.scopes
            ):
                p2p.send(stream, {"error": "scope_mismatch"})
                return
            p2p.send(stream, self.hello(scope))
            msg = p2p.receive(stream)
            try:
                self.record(msg, window, scope)
            except Stop:
                p2p.send(stream, {"error": "delivery_refused"})
                return
            p2p.send(stream, {"accepted": msg["id"]})

    def check_binding(self, key, kind, window, scope):
        if key not in self.bindings:
            if kind != "ask":
                raise Stop("invalid_request")
            return
        expected_window, expected_scope = self.bindings[key]
        if expected_window != window:
            raise Stop("window_changed")
        if expected_scope != scope:
            raise Stop("scope_mismatch")

    def record(self, msg, window, scope):
        key, kind = msg.get("id"), msg.get("kind")
        if (
            not isinstance(key, str)
            or not re.fullmatch("[0-9a-f]{24}", key)
            or not isinstance(kind, str)
            or kind not in STATES
        ):
            raise Stop("invalid_frame")
        if kind == "ask" and msg.get("scoped") is not (scope is not None):
            raise Stop("scope_mismatch")
        # A lost acknowledgement can only repeat an identical event in the same window.
        digest = hashlib.sha256(
            json.dumps([scope, msg], sort_keys=True).encode()
        ).digest()
        self.check_binding(key, kind, window, scope)
        if (key, kind) in self.accepted:
            if self.accepted[key, kind] != digest:
                raise Stop("invalid_transition")
            return
        if kind == "ask":
            if key in self.bindings:
                raise Stop("invalid_request")
            self.bindings[key] = (window, scope)
        try:
            self.accept(msg, scope=self.scopes.get(scope))
        except Stop:
            if kind == "ask" and key not in self.incoming:
                self.bindings.pop(key, None)
            raise
        self.accepted[key, kind] = digest
        self.update(delivered=True)

    def incoming_loop(self, listener):
        while not self.stopped.is_set():
            try:
                raw, address = listener.accept()
            except TimeoutError:
                continue
            with raw:
                if address[0] != self.remote[0]:
                    continue
                try:
                    self.inbound(raw)
                except (OSError, ValueError, Stop, RecursionError):
                    # A rejected caller cannot change the local trust policy or kill the listener.
                    continue

    def eligible(self, requests, msg):
        key, kind = msg["id"], msg["kind"]
        item = requests.get(key)
        if not item or item["status"] not in STATES[kind]:
            return None
        if kind != "ask" and key not in self.bindings:
            return None
        return item

    def transmit(self, msg):
        with native.transaction(self.root) as (live, requests, _):
            self.check(live)
            item = self.eligible(requests, msg)
            if not item:
                return "cancelled"
            scope = scope_id(item["topic"]) if item["topic"] in self.topics else None
        with (
            socket.create_connection(
                self.remote, timeout=3, source_address=(self.local[0], 0)
            ) as raw,
            self.client.wrap_socket(raw, server_hostname="peer.invalid") as stream,
        ):
            self.verify(stream)
            p2p.send(stream, self.hello(scope))
            hello = p2p.receive(stream)
            if hello == {"error": "scope_mismatch"}:
                raise Stop("scope_mismatch")
            window = self.negotiate(hello, scope)
            key = msg["id"]
            self.check_binding(key, msg["kind"], window, scope)
            # Serialize the final grant check and the bounded write with leave/unpair.
            # Never hold the state lock while waiting for a network response.
            with native.transaction(self.root) as (live, requests, _):
                self.check(live)
                if not self.eligible(requests, msg):
                    return "cancelled"
                self.bindings[key] = (window, scope)
                p2p.send(stream, msg)
            if p2p.receive(stream) != {"accepted": key}:
                raise Stop("delivery_refused")
            self.record_sent(msg)
            return "delivered"

    def failed(self, msg, reason):
        with native.transaction(self.root) as (live, requests, _):
            self.check(live)["p2p"]["delivery"] = reason
            item = self.eligible(requests, msg)
            if (
                item
                and self.automatic
                and msg["kind"] == "ask"
                and reason == "scope_mismatch"
                and msg["id"] not in self.bindings
                and item["topic"] in self.topics
            ):
                # The peer refused the scope before any body left this Mac.
                # Only an explicit one-off review can send it as unscoped text.
                item.update(status="ask_review", topic=None, scope_refused=True)
                self.sent.pop(msg["id"], None)
                return
            if item and msg["kind"] in ("ask", "answer"):
                item.update(status="failed", error=reason)

    def deliver(self, msg):
        for delay in (*RETRIES, None):
            try:
                result = self.transmit(msg)
                self.update(delivery=result, delivered=result == "delivered")
                return
            except ssl.SSLError:
                return self.failed(msg, "tls_authentication_failed")
            except Stop as exc:
                if str(exc) not in ("link_closed", "link_timeout"):
                    return self.failed(msg, str(exc))
            except OSError:
                pass
            if delay is None:
                return self.failed(msg, "peer_unavailable")
            self.update(delivery="retrying")
            end = time.monotonic() + delay
            while time.monotonic() < end:
                self.stopped.wait(min(0.25, max(0, end - time.monotonic())))
                with native.transaction(self.root) as (live, requests, _):
                    link = self.check(live)["p2p"]
                    if not self.eligible(requests, msg):
                        link["delivery"] = "idle"
                        return

    def serve(self, emit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(self.local)
            listener.listen(4)
            listener.settimeout(0.25)
            self.update(stage="online")
            emit(
                {
                    "status": "online",
                    "contact": self.peer,
                    "topics": self.topics,
                    "until": self.until,
                }
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                incoming = pool.submit(self.incoming_loop, listener)
                try:
                    while not incoming.done():
                        msg = self.outgoing()
                        if msg:
                            self.deliver(msg)
                        else:
                            self.stopped.wait(0.2)
                    incoming.result()
                except Stop as exc:
                    if str(exc) != "link_revoked":
                        raise
                finally:
                    self.stopped.set()
        return {"status": "closed"}
