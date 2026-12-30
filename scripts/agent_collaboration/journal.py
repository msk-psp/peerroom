"""Owner-only Mac projection. This module has no authority to send Peer messages."""

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

from . import direct

FEED = "room-exchanges.json"
AGENTS = "room-agents.json"
PEERS = "room-peers.json"
PREFERENCE = "room-days"
HISTORY = "room-history.sqlite3"
MANUAL = -1
LIMIT = 300
APP = Path.home() / "Applications/Peer Room.app/Contents/MacOS/PeerRoom"
REVIEW = {"ask_review": "ask", "reply_review": "reply"}


def enabled(root):
    # Rebinding direct.ROOT in a checkout or test must never reach the Mac app.
    home = Path.home()
    return (
        sys.platform == "darwin"
        and root == direct.ROOT == home / ".local/state/agent-peer"
        and Path(__file__).resolve().parent.parent
        == (home / ".local/bin/agent-peer").resolve()
        and APP.is_file()
    )


def invoke(action, kind, ticket, until):
    """Use only a one-way identifier, a deadline and a fixed category."""
    try:
        if (
            APP.is_symlink()
            or APP.stat().st_uid != os.getuid()
            or APP.stat().st_mode & 0o022
        ):
            return False
        token = hashlib.sha256(
            ("peer-room/" + kind + "/" + ticket).encode()
        ).hexdigest()
        result = subprocess.run(
            [str(APP), "--alerts", action],
            input=json.dumps({"token": token, "kind": kind, "expiry": int(until)}),
            text=True,
            capture_output=True,
            check=False,
            timeout=3,
            env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"},
        )
        return (
            result.returncode == 0
            and json.loads(result.stdout).get(
                "submitted" if action == "post" else "cleared"
            )
            is True
        )
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def team_review(root, ticket, until, pending):
    if enabled(root):
        invoke("post" if pending else "clear", "team", ticket, until)


def read_private(path, limit):
    if path.is_symlink():
        raise ValueError("invalid_room_path")
    if not path.exists():
        return None
    s = path.stat()
    if (
        not stat.S_ISREG(s.st_mode)
        or s.st_uid != os.getuid()
        or s.st_mode & 0o077
        or s.st_size > limit
    ):
        raise ValueError("invalid_room_path")
    return path.read_bytes()


def days(root):
    try:
        value = read_private(root / PREFERENCE, 8)
        return {b"1": 1, b"7": 7, b"-1": MANUAL}.get(value, 0)
    except (OSError, ValueError):
        return 0


@contextlib.contextmanager
def archive(root):
    """Only the owner CLI writes history, serialized by native.lock."""
    direct.files(root)
    path = root / HISTORY
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if (
            st.st_uid != os.getuid()
            or st.st_mode & 0o077
            or st.st_nlink != 1
            or not stat.S_ISREG(st.st_mode)
        ):
            raise ValueError("invalid_history")
    finally:
        os.close(fd)
    with contextlib.closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        db.execute(
            "CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY, "
            "id TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
        )
        yield db


def erase(root, ids):
    """Remove only the displayed rows the owner explicitly selected."""
    from . import native

    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= LIMIT
        or any(not isinstance(i, str) or len(i) != 25 for i in ids)
    ):
        raise direct.Stop("invalid_selection")
    with native.transaction(root), archive(root) as db:
        deleted = db.executemany("DELETE FROM messages WHERE id=?", [(i,) for i in ids])
        return {"status": "deleted", "count": deleted.rowcount}


def actor(kind, key, name, provider):
    # Display identifiers never grant access or disclose an internal profile ID.
    return {
        "id": kind + "-" + hashlib.sha256(key.encode()).hexdigest()[:32],
        "kind": kind,
        "name": name,
        "provider": provider,
    }


def local_actor(name, provider, profile=None):
    if profile:
        return actor("profile", profile["id"], name, provider)
    return actor("local", provider + "/" + name, name, provider)


def write_list(path, rows):
    from .native import _store

    prior = read_private(path, 2_000_000)
    rows.sort(key=lambda a: (a["name"], a["id"]))
    if prior is None or prior != json.dumps(rows, ensure_ascii=False).encode():
        _store(path, rows)


def sync_agents(root, profiles):
    if not enabled(root):
        return
    from . import native, personas

    try:
        rows = [local_actor(p["name"], p["provider"], p) for p in profiles]
        names = {personas.unique_key(a["name"]) for a in rows}
        for host in native.CLIENTS:
            # Match the actual local executables used by connect.command.
            if host not in names and shutil.which("agy" if host == "gemini" else host):
                rows.append(local_actor(host, host))
        write_list(root / AGENTS, rows)
    except (OSError, KeyError, TypeError, ValueError):
        pass


def sync_peers(root):
    if not enabled(root):
        return
    from . import native, p2p, pairing

    # Only completed, unexpired registrations. Never export keys, endpoints or topics.
    rows = []
    folder = root / "pairs"
    try:
        if not folder.is_symlink() and folder.is_dir():
            for path in folder.glob("*.json"):
                try:
                    card = json.loads(read_private(path, 16384))
                    if (
                        not card.get("peer_pem")
                        or card["until"] <= time.time()
                        or card["host"] not in native.HOSTS
                        or path != p2p.card_path(root, native.alias(card["contact"]))
                    ):
                        continue
                    host = "claude" if card["host"] == "codex" else "codex"
                    peer = actor(
                        "paired", pairing.room_key(card), card["contact"], host
                    )
                    rows.append(dict(peer, expires=card["until"]))
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    AttributeError,
                    KeyError,
                    direct.Stop,
                ):
                    continue
        write_list(root / PEERS, rows)
    except (OSError, ValueError):
        pass


def participant(item, live, name):
    entry = live.get(name, {})
    provider = entry.get("host", item.get("provider", ""))
    if item["route"] == "p2p":
        other = item["to"] if name == item["from"] else item["from"]
        local = live.get(other, {})
        if "bridge" in entry and entry["bridge"] == local.get("lease"):
            link = local.get("p2p", {})
            if link.get("room_contact"):
                return actor("paired", link["room_contact"], name, provider)
            if "pair" not in link:
                return actor("temporary", entry["bridge"], name, provider)
            return None
        if "p2p" not in entry or local.get("bridge") != entry.get("lease"):
            return None
    return local_actor(name, provider, item["profiles"].get(name))


def reviews(requests):
    return {
        (item["room_id"], REVIEW[item["status"]]): item["until"]
        for item in requests.values()
        if item.get("room_id") and item["status"] in REVIEW
    }


def exchanged(item, live):
    """A P2P reply being composed on this computer still needs wire confirmation."""
    status = item["status"]
    remote = item["route"] == "p2p"
    inbound = remote and "bridge" in live.get(item["from"], {})
    if (
        inbound
        or item.get("room_sent")
        or status in ("received", "reply_review", "answered")
    ) and item["question"]:
        yield "question", item["from"], item["to"]
    if status == "answered" and (not inbound or item.get("room_sent")):
        yield "answer", item["to"], item["from"]


def project(root, live, requests, now):
    from .native import _store

    path = root / FEED
    raw = read_private(path, 16_000_000)
    prior = json.loads(raw) if raw is not None else {"messages": [], "pending": []}
    active = {
        item["room_id"]: item for item in requests.values() if item.get("room_id")
    }
    rows = {}
    for row in prior["messages"]:
        if (row["saved"] and row["expires"] > now) or (
            not row["saved"] and row["id"][:-1] in active
        ):
            # Keep the on-disk snapshot intact for the comparison below. A
            # heartbeat can be the only change keeping an active line visible.
            retained = row.copy()
            retained.pop("waitingUntil", None)
            rows[row["id"]] = retained
    pending = []
    waiting = {}
    additions = []
    keep = days(root)
    for key, item in active.items():
        deadline = min(
            item["until"],
            *(
                live.get(n, {}).get("p2p", {}).get("heartbeat", item["until"])
                for n in (item["from"], item["to"])
            ),
        )
        if item["status"] in REVIEW:
            pending.append(deadline)
        for field, speaker, destination in exchanged(item, live):
            ident = key + field[0]
            if field in item.get("room_archived", ()):
                continue
            if ident in rows:
                if not rows[ident]["saved"]:
                    rows[ident]["expires"] = deadline
                continue
            row = {
                "id": ident,
                "speaker": speaker,
                "destination": destination,
                "senderInfo": participant(item, live, speaker),
                "recipientInfo": participant(item, live, destination),
                "time": now,
                "route": item["route"],
                "text": item[field],
                "answer": field == "answer",
                "saved": bool(keep),
                "expires": int(now) + keep * 86400 if keep > 0 else deadline,
            }
            if keep == MANUAL:
                # The durable copy has no lease or transient reply indicator.
                row.update(permanent=True, expires=253402300799)
                additions.append((item, field, row))
            else:
                rows[ident] = row
        # The answer may still need approval. Show only that an already
        # delivered question is outstanding, never the draft or its contents.
        question = rows.get(key + "q")
        if item["status"] in ("queued", "received", "reply_review"):
            if question:
                question["waitingUntil"] = deadline
            elif "question" in item.get("room_archived", ()) or (
                keep == MANUAL
                and any(i is item and f == "question" for i, f, _ in additions)
            ):
                waiting[key + "q"] = deadline
    if additions:
        with archive(root) as db:
            db.executemany(
                "INSERT OR IGNORE INTO messages (id, body) VALUES (?, ?)",
                [
                    (row["id"], json.dumps(row, ensure_ascii=False))
                    for _, _, row in additions
                ],
            )
        # Keep receipts in the live request, so deleting a row is final even
        # while its request keeps changing. Never use a display row as consent.
        for item, field, _ in additions:
            item.setdefault("room_archived", []).append(field)
    data = {"messages": list(rows.values())[-LIMIT:], "pending": pending}
    if waiting:
        data["waiting"] = waiting
    if not data["messages"] and not pending and not waiting:
        path.unlink(missing_ok=True)
    elif data != prior:
        _store(path, data)


def changed(root, previous, state):
    if not enabled(root):
        return
    old = reviews(previous["requests"])
    new = reviews(state["requests"])
    try:
        project(root, state["live"], state["requests"], time.time())
    except (OSError, ValueError, TypeError, KeyError, RecursionError, sqlite3.Error):
        # A viewer failure cannot roll back or approve a committed transmission.
        pass
    for ticket, kind in old.keys() - new.keys():
        invoke("clear", kind, ticket, old[ticket, kind])
    for ticket, kind in new.keys() - old.keys():
        invoke("post", kind, ticket, new[ticket, kind])
