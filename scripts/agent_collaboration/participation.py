"""Owner-selected project participation for an existing pinned pair."""

import hashlib
import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from . import direct, journal, native, p2p, pairing
from .direct import Stop

MINUTES = 10
MARKER = "room-auto"


def folder(path):
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise Stop("invalid_folder")
    real = Path(path).resolve(strict=True)
    if (
        not real.is_dir()
        or real in (Path("/"), Path.home())
        or len(str(real).encode()) > 1024
    ):
        raise Stop("invalid_folder")
    st = real.stat()
    return {"path": str(real), "dev": st.st_dev, "ino": st.st_ino}


def matches(grant, cwd):
    try:
        return grant == folder(cwd)
    except (OSError, RuntimeError, ValueError, Stop):
        return False


def cards(root):
    base = root / "pairs"
    if base.is_symlink() or not base.is_dir():
        return
    direct.files(base)
    for path in base.glob("*.json"):
        raw = journal.read_private(path, 16384)
        if not raw:
            continue
        card = json.loads(raw)
        peer = native.alias(card["contact"])
        if (
            path == p2p.card_path(root, peer)
            and card.get("peer_pem")
            and card["until"] > time.time()
            and card["host"] in native.HOSTS
        ):
            yield card, hashlib.sha256(raw).hexdigest()


def marker(root):
    # This hint only avoids starting Python on unrelated tool calls. It never grants access.
    path = root / MARKER
    if any(c.get("automatic") for c, _ in cards(root)):
        native._store(path, True)
    else:
        path.unlink(missing_ok=True)


def identifier(card):
    return journal.actor("paired", pairing.room_key(card), card["contact"], "")["id"]


def settings(root, data):
    """Return only the selected contact's local preferences to the Mac app."""
    if data.get("action") == "erase":
        return journal.erase(root, data["ids"])
    if data.get("action") == "refresh":
        with native.transaction(root):
            journal.sync_peers(root)
        return {"status": "ready"}
    if data.get("action") not in ("get", "save"):
        raise Stop("invalid_action")
    with native.transaction(root) as (live, requests, _):
        pairs = list(cards(root))
        match = next(((c, r) for c, r in pairs if identifier(c) == data["id"]), None)
        if not match:
            raise Stop("pair_changed")
        card, revision = match
        who = card["name"]
        link = live.get(who, {}).get("p2p", {})
        active = link.get("pair") == revision
        if data["action"] == "get":
            return {
                "status": "ready",
                "revision": revision,
                "host": card["host"],
                "folder": card.get("automatic", {}).get("path", ""),
                "topics": card["topics"] if card.get("automatic") else [],
                "active": active and link["stage"] == "online",
            }
        if data["revision"] != revision:
            raise Stop("pair_changed")
        path = p2p.card_path(root, card["contact"])
        selected = data["topics"]
        if not isinstance(selected, list) or type(data["review"]) is not bool:
            raise Stop("invalid_topics")
        values = pairing.topics(SimpleNamespace(topic=selected))
        if data["review"] != (not values):
            raise Stop("invalid_topics")
        if data["folder"] == "":
            if values:
                raise Stop("invalid_folder")
            card.pop("automatic", None)
        else:
            chosen = folder(data["folder"])
            if any(
                c["host"] == card["host"]
                and r != revision
                and c.get("automatic") == chosen
                for c, r in pairs
            ):
                raise Stop("folder_busy")
            card["automatic"] = chosen
        # Do not allow an older editor or queued worker to restore a previous grant.
        card.update(owner="", topics=values, change=direct.uid())
        if active:
            p2p.drop(root, live, requests, who)
        native._store(path, card)
        marker(root)
        return {"status": "saved"}


def disable(root, entry):
    """Explicit leave also suppresses the PostToolUse that follows the command."""
    path = p2p.card_path(root, entry["contacts"][0])
    card = json.loads(journal.read_private(path, 16384))
    card.pop("automatic", None)
    card.update(owner="", topics=[], change=direct.uid())
    native._store(path, card)
    marker(root)


def select_card(session, cwd):
    options = [
        (c, r)
        for c, r in cards(session.root)
        if c["host"] == session.host
        and c.get("automatic")
        and matches(c["automatic"], cwd)
    ]
    if len(options) != 1:
        return None
    return options[0]


def touch(session, sid, cwd):
    """Refresh this window only. Another live window retains its own inbox."""
    with native.transaction(session.root) as (live, requests, _):
        who = session.bound(live)
        if who:
            entry = live[who]
            link = entry.get("p2p", {})
            if "automatic" not in link:
                return False
            if not matches(link["automatic"], cwd):
                p2p.drop(session.root, live, requests, who)
                return False
            until = min(int(time.time()) + MINUTES * 60, link["identity_until"])
            # Avoid rewriting state on every hook in a burst.
            if until > entry["until"] + 3:
                entry["until"] = live[entry["contacts"][0]]["until"] = until
            return "active"
        selected = select_card(session, cwd)
        if not selected:
            return False
        card, revision = selected
        if card["name"] in live or card["contact"] in live:
            return False
    return launch(session, sid, cwd, revision)


def launch(session, sid, cwd, revision):
    # No transcript, prompt, environment credentials, or session ID in argv.
    program = Path(sys.argv[0]).absolute()
    if (
        program.resolve() != Path(__file__).resolve().parent.parent
        or not program.is_file()
    ):
        return False
    prefix = ["native"] if program.name == "agent-peer" else []
    child = subprocess.Popen(
        [sys.executable, "-I", str(program), *prefix, "receive-window", session.host],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        cwd="/",
        close_fds=True,
        env={"HOME": str(Path.home()), "PATH": os.defpath},
    )
    with child.stdin:
        child.stdin.write(json.dumps([sid, cwd, revision]).encode())
    with child.stdout:
        if (
            select.select([child.stdout], [], [], 1.3)[0]
            and child.stdout.readline(8) == b"ready\n"
        ):
            return "started"
    return False


def receive(root, host, stream):
    """Revalidate the exact grant under lock before reserving the listener."""
    sid, cwd, expected = json.loads(stream.read(16384))
    session = native.Session(root, host, sid, cwd=cwd)
    with native.transaction(root) as (live, _, catalog):
        selected = select_card(session, cwd)
        if not selected or selected[1] != expected:
            raise Stop("pair_changed")
        card, revision = selected
        args = SimpleNamespace(
            minutes=MINUTES,
            topic=card["topics"],
            review=not card["topics"],
            automatic=True,
        )
        worker = pairing.Online(session, live, catalog, card, revision, args)
    try:
        worker.serve(lambda _: print("ready", flush=True))
    finally:
        worker.finish()
    return 0
