"""Session-scoped collaboration, independent of a browser or model credentials."""

import concurrent.futures
import io
import json
import os
import select
import socket
import ssl
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from scripts.agent_collaboration import (
    __version__,
    connect,
    direct,
    install_peer,
    journal,
    link_kit,
    native,
    p2p,
    pairing,
    personas,
)

TOPIC = "public seats"


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "state"
    direct.files(root)
    return root


def pair(root, *, topic=TOPIC, second=TOPIC, client=None):
    left = native.Session(root, "codex", "parent", client)
    right = native.Session(root, "claude", "worker")
    left.join("A", ["B"], topic, True)
    right.join("b", ["a"], second)
    return left, right


def profile(book, name, old=None, **kwargs):
    data = {
        "provider": "codex",
        "name": name,
        "specialty": "design",
        "persona": "private-" + name,
        "mode": "auto",
        "start": True,
        "color": "iris",
        "contacts": None,
    }
    res = book.save(
        {"ref": personas.reference(old) if old else None, "profile": data | kwargs}
    )
    return book.items[res["agent"]]


def test_existing_route_runs_no_clients_blocks_duplicate_and_separates_receipt(root):
    left, right = pair(root, client=lambda *_: pytest.fail("no second process"))
    status = left.ask("B", "what?", TOPIC)
    assert status["route"] == "existing" and status["provider"] == "claude"
    key = status["id"]
    other = native.Session(root, "claude", "unrelated")
    with pytest.raises(direct.Stop, match="name_busy"):
        other.join("b", ["a"])
    other.join("c", ["a"])
    assert not other.check()["items"]
    for operation in (
        lambda: other.check(key),
        lambda: other.reply(key, "fake"),
        lambda: other.cancel(key),
        lambda: other.confirm(key),
    ):
        with pytest.raises(direct.Stop, match="not_available"):
            operation()
    assert left.check(key)["status"] == "queued"
    with pytest.raises(direct.Stop, match="not_available"):
        right.reply(key, "too early", TOPIC)
    assert right.check()["items"][0]["untrusted_question"] == "what?"
    assert left.check(key)["status"] == "received"
    assert left.status()["outgoing"] == [
        {"id": key, "to": "b", "route": "existing", "status": "received"}
    ]
    with pytest.raises(direct.Stop, match="request_pending"):
        left.ask("b", "what?", TOPIC)
    assert right.reply(key, "ok", TOPIC)["status"] == "answered"
    assert left.check()["items"][0]["untrusted_answer"] == "ok"
    assert left.check()["items"] == []
    assert left.check(key)["untrusted_answer"] == "ok"
    with pytest.raises(direct.Stop, match="not_available"):
        right.reply(key, "twice", TOPIC)
    assert "worker" not in (root / "native.json").read_text()
    assert (root / "native.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "topic, second, sent",
    [
        (None, None, None),
        (TOPIC, None, TOPIC),
        (TOPIC, TOPIC, None),
        (TOPIC, TOPIC, "unrelated"),
    ],
)
def test_unscoped_or_out_of_scope_needs_confirmation_for_each_message(
    root, topic, second, sent
):
    left, right = pair(root, topic=topic, second=second)
    draft = left.ask("b", "outbound", sent)
    assert draft["status"] == "ask_review" and draft["draft"] == "outbound"
    key = draft["id"]
    assert not right.check()["items"] and not right.notify()
    with pytest.raises(direct.Stop, match="not_available"):
        right.confirm(key)
    assert left.confirm(key)["status"] == "queued"
    assert right.check()["items"][0]["untrusted_question"] == "outbound"
    with pytest.raises(direct.Stop, match="not_pending"):
        left.confirm(key)
    res = right.reply(key, "secret", TOPIC)
    assert res["status"] == "reply_review" and res["draft"] == "secret"
    assert "secret" not in json.dumps(left.check(key)) and not left.notify()
    with pytest.raises(direct.Stop, match="not_pending"):
        left.confirm(key)
    assert right.confirm(key)["status"] == "answered"
    assert left.check(key)["untrusted_answer"] == "secret"


def test_contact_scope_both_ways_and_host_binding(root):
    left = native.Session(root, "codex", "one")
    right = native.Session(root, "claude", "two")
    with pytest.raises(direct.Stop, match="wrong_provider"):
        left.join("claude", ["b"])
    left.join("codex", ["claude"], TOPIC, True)
    right.join("claude", ["c"], TOPIC)
    with pytest.raises(direct.Stop, match="contact_denied"):
        left.ask("claude", "no", TOPIC)
    right.leave()
    right.join("claude", ["codex"], "another")
    with pytest.raises(direct.Stop, match="topic_mismatch"):
        left.ask("claude", "no", TOPIC)
    with pytest.raises(direct.Stop, match="contact_denied"):
        left.ask("gemini", "no", TOPIC)
    for env in (
        {},
        {"CODEX_THREAD_ID": "a", "CLAUDE_CODE_SESSION_ID": "b"},
        {"CODEX_THREAD_ID": "a", "AGENT_PEER_LINK": "not-a-user"},
    ):
        with pytest.raises(direct.Stop, match="native_session_required"):
            native.host_session(env)


def test_fresh_only_absent_explicitly_allowed_never_gets_chat_or_other_persona(root):
    book = personas.AgentBook(root)
    dest = profile(book, "Luna", provider="gemini")
    profile(book, "Miro", contacts=[dest["id"]])
    book.append(dest["id"], "old secret", "private", True, [])
    called = []

    def generate(engine, job, link):
        called.append((engine, job, link))
        return "answer"

    left = native.Session(root, "codex", "a", generate)
    left.join("miro", ["luna"], TOPIC)
    with pytest.raises(direct.Stop, match="no_active_recipient"):
        left.ask("Luna", "hello", TOPIC)
    left.leave()
    left.join("miro", ["luna"], TOPIC, True)
    result = left.ask("Luna", "hello", TOPIC)
    assert result["route"] == "fresh" and result["untrusted_answer"] == "answer"
    assert called == [
        (
            "gemini",
            {
                "message": "hello",
                "history": [],
                "native": True,
                "agent": personas.identity(dest),
            },
            None,
        )
    ]
    assert not left.notify()
    with pytest.raises(direct.Stop, match="not_pending"):
        left.confirm(result["id"])
    profile(book, "Luna", dest, provider="gemini", mode="off")
    assert left.status()["status"] == "settings_changed"
    with pytest.raises(direct.Stop, match="not_available"):
        left.check(result["id"])
    with pytest.raises(direct.Stop, match="settings_changed"):
        left.ask("Luna", "again", TOPIC)
    assert len(called) == 1
    left.leave()
    with pytest.raises(direct.Stop, match="contact_denied"):
        left.join("miro", ["luna"], TOPIC, True)


def test_existing_restricted_profile_review_and_reply_only(root):
    book = personas.AgentBook(root)
    a = profile(book, "A", mode="review")
    profile(book, "B", contacts=[a["id"]], start=False)
    left = native.Session(root, "codex", "one")
    right = native.Session(root, "codex", "two")
    with pytest.raises(direct.Stop, match="contact_denied"):
        left.join("other", ["B"], TOPIC)
    left.join("A", ["B"], TOPIC, True)
    right.join("B", ["A"], TOPIC, True)
    with pytest.raises(direct.Stop, match="reply_only"):
        right.ask("A", "ping", TOPIC)
    draft = left.ask("B", "question", TOPIC)
    assert draft["status"] == "ask_review"
    left.confirm(draft["id"])
    assert right.check()["items"]
    assert right.reply(draft["id"], "ok", TOPIC)["status"] == "answered"


def test_no_automatic_reassignment_after_lease_ends_or_profile_changes(
    root, monkeypatch
):
    left, right = pair(root)
    key = left.ask("b", "ephemeral", TOPIC)["id"]
    right.leave()
    replacement = native.Session(root, "claude", "replacement")
    replacement.join("b", ["a"], TOPIC)
    assert replacement.check()["items"] == []
    with pytest.raises(direct.Stop, match="not_available"):
        left.check(key)
    left.ask("b", "ephemeral", TOPIC)
    clock = native.time.time()
    monkeypatch.setattr(native.time, "time", lambda: clock + 601)
    assert not replacement.check()["items"]
    assert "ephemeral" not in (root / "native.json").read_text()
    monkeypatch.setattr(native.time, "time", lambda: clock + 4000)
    assert left.status()["status"] == "not_joined"
    assert not (root / "native.json").exists()


def test_route_change_while_reviewing_needs_a_new_request(root):
    left = native.Session(root, "codex", "left", lambda *_: pytest.fail("must not run"))
    right = native.Session(root, "claude", "right")
    left.join("codex", ["claude"], allow_new=True)
    draft = left.ask("claude", "question")
    assert draft["route"] == "fresh" and draft["status"] == "ask_review"
    right.join("claude", ["codex"])
    with pytest.raises(direct.Stop, match="route_changed"):
        left.confirm(draft["id"])
    assert left.cancel(draft["id"])["status"] == "cancelled"
    assert not right.check()["items"]


def test_no_late_reply_or_automatic_retry_on_cancel_or_error(root):
    calls = []

    def simulate(*_):
        calls.append(1)
        if len(calls) == 1:
            raise direct.Stop("authentication")
        left.leave()
        return "late response"

    left = native.Session(root, "codex", "left", simulate)
    left.join("codex", ["claude"], TOPIC, True)
    result = left.ask("claude", "question", TOPIC)
    assert result["status"] == "failed" and result["error"] == "authentication"
    assert len(calls) == 1
    with pytest.raises(direct.Stop, match="not_available"):
        left.ask("claude", "next", TOPIC)
    assert len(calls) == 2 and not (root / "native.json").exists()


def test_wait_concurrent_reply_decline_and_budget(root):
    left, right = pair(root)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        pending = pool.submit(right.check, wait=2)
        key = left.ask("B", "q", TOPIC)["id"]
        assert pending.result(timeout=4)["items"][0]["id"] == key
        right.cancel(key)
        assert left.check(key, wait=1)["status"] == "declined"
    for _ in range(direct.LIMIT - 1):
        left.cancel(left.ask("B", "another", TOPIC)["id"])
    with pytest.raises(direct.Stop, match="limit"):
        left.ask("B", "another", TOPIC)


def test_notice_never_injects_peer_content_or_owner_information(root, capsys):
    left, right = pair(root)
    key = left.ask("b", "untrusted body", TOPIC)["id"]

    def hook(**kw):
        data = {
            "hook_event_name": "PostToolUse",
            "session_id": "worker",
            "tool_input": "internal",
            "prompt": "unrelated",
        }
        native.notice("claude", io.BytesIO(json.dumps(data | kw).encode()), root)
        return capsys.readouterr().out

    assert (
        hook(session_id="another")
        == hook(agent_id="child")
        == hook(hook_event_name="Stop")
        == ""
    )
    msg = hook()
    assert json.loads(msg)["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert all(
        s not in msg
        for s in ("worker", "untrusted body", "internal", "unrelated", TOPIC)
    )
    assert not hook() and left.check(key)["status"] == "queued"
    assert right.check()["items"]
    right.reply(key, "answer", TOPIC)
    assert left.notify() and not left.notify()
    assert left.check(key)["status"] == "answered" and not left.notify()


def test_patch_version_without_session_or_pairing(tmp_path):
    owner = tmp_path / "agent-peer"
    portable = tmp_path / "peer-link.pyz"
    install_peer.install(owner)
    install_peer.export_client(portable)
    assert len(__version__.split(".")) == 3
    assert all(part.isdigit() for part in __version__.split("."))
    for cmd in (
        [str(owner)],
        [str(owner), "native"],
        [sys.executable, "-I", str(portable)],
    ):
        got = subprocess.run(
            [*cmd, "--version"],
            env={"HOME": str(tmp_path), "PATH": os.defpath},
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        assert got.stdout.strip() == __version__
    assert not (tmp_path / ".local/state").exists()
    sources = dict(link_kit.sources())
    assert "v" + __version__ in sources["README.md"]
    assert sources["src/PeerRoom.icns"] == (link_kit.SOURCE / "peer/PeerRoom.icns").read_bytes()
    assert sources["src/PeerRoom.icns"].startswith(b"icns")
    assert (
        sources["src/peer/__init__.py"] == (link_kit.SOURCE / "__init__.py").read_text()
    )
    assert link_kit.package_version(link_kit.SOURCE) == __version__


def test_native_installer_and_packaged_clients_with_isolated_home(tmp_path):
    program = tmp_path / ".local/bin/agent-peer"
    install_peer.install(program)
    keep = {
        "other": True,
        "hooks": {
            "PostToolUse": [
                {"hooks": [{"type": "command", "command": "echo existing"}]}
            ]
        },
    }
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps(keep))
    assert len(install_peer.configure(tmp_path)) == 4
    assert install_peer.configure(tmp_path) == []
    installed = json.loads(settings.read_text())
    assert (
        installed["other"]
        and installed["hooks"]["PostToolUse"][0] == keep["hooks"]["PostToolUse"][0]
    )

    def invoke(host, *args, body=""):
        result = subprocess.run(
            [str(program), "native", *args],
            input=body,
            env={
                "PATH": os.defpath,
                "HOME": str(tmp_path),
                native.HOSTS[host]: host + "-session",
            },
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return json.loads(result.stdout)

    for host, other in (("codex", "claude"), ("claude", "codex")):
        assert (
            invoke(host, "join", host, "--with", other, "--topic", TOPIC)["status"]
            == "joined"
        )
    key = invoke("codex", "ask", "claude", "--topic", TOPIC, body="question")["id"]
    hook = installed["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"]
    out = subprocess.run(
        ["/bin/sh", "-c", hook],
        input=json.dumps(
            {"session_id": "claude-session", "hook_event_name": "UserPromptSubmit"}
        ),
        env={"HOME": str(tmp_path), "PATH": os.defpath},
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )
    assert (
        json.loads(out.stdout)["hookSpecificOutput"]["hookEventName"]
        == "UserPromptSubmit"
    )
    assert invoke("claude", "inbox")["items"][0]["untrusted_question"] == "question"
    invoke("claude", "reply", key, "--topic", TOPIC, body="answer")
    assert invoke("codex", "result", key)["untrusted_answer"] == "answer"
    assert not (tmp_path / ".local/state/agent-peer/console.session").exists()
    assert len(install_peer.configure(tmp_path, remove=True)) == 4
    assert json.loads(settings.read_text()) == keep
    assert not (tmp_path / ".codex/skills/peer/SKILL.md").exists()
    (tmp_path / ".claude/skills/peer/SKILL.md").write_text("other")
    with pytest.raises(ValueError, match="differs"):
        install_peer.configure(tmp_path)
    assert not (tmp_path / ".codex/skills/peer/SKILL.md").exists()


def packaged_peers(tmp_path):
    app, guest = tmp_path / "agent-peer", tmp_path / "peer.pyz"
    install_peer.install(app)
    install_peer.export_client(guest)
    left, right = tmp_path / "left", tmp_path / "right"
    for home in (left, right):
        home.mkdir()

    def cli(
        home, *args, body="", background=False, blocked=False, sid="fixture-session"
    ):
        codex = home == left
        command = [str(app), "native"] if codex else [sys.executable, "-I", str(guest)]
        env = {
            "HOME": str(home),
            "PATH": os.defpath,
            native.HOSTS["codex" if codex else "claude"]: sid,
        }
        if background:
            return subprocess.Popen(
                command + list(args),
                env=env,
                text=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        result = subprocess.run(
            command + list(args),
            env=env,
            text=True,
            input=body,
            capture_output=True,
            timeout=12,
            check=False,
        )
        assert result.returncode == (2 if blocked else 0), (
            result.stdout,
            result.stderr,
        )
        return json.loads(result.stdout)

    def event(proc, kind):
        assert select.select([proc.stdout], [], [], 10)[0], kind
        line = proc.stdout.readline()
        assert line and json.loads(line)["status"] == kind, line
        return json.loads(line)

    return left, right, cli, event


def test_p2p_packaged_codex_to_portable_claude(tmp_path):
    """Actual TLS and processes, separate fixture homes. No live model or LAN."""
    left, right, cli, event = packaged_peers(tmp_path)
    pins = {}
    for home, me, other in ((left, "alpha", "bravo"), (right, "bravo", "alpha")):
        info = cli(
            home,
            "prepare",
            me,
            "--with",
            other,
            "--topic",
            TOPIC,
            "--out",
            home / "public.pem",
        )
        assert info["status"] == "prepared" and not info["listening"]
        assert "PRIVATE" not in (home / "public.pem").read_text()
        pins[home] = info["sha256"]
        assert (
            cli(home, "ask", other, body="not yet", blocked=True)["reason"]
            == "peer_not_connected"
        )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{probe.getsockname()[1]}"

    def args(home):
        return ["--peer-cert", home / "public.pem", "--pin", pins[home]]

    bad = cli(
        left,
        "listen",
        address,
        "--peer-cert",
        right / "public.pem",
        "--pin",
        "0" * 64,
        blocked=True,
    )
    assert bad["reason"] == "peer_pin_mismatch"
    server = cli(left, "listen", address, *args(right), background=True)
    clients = [server]
    try:
        assert event(server, "listening")["address"] == address
        client = cli(right, "connect", address, *args(left), background=True)
        clients.append(client)
        for proc in clients:
            event(proc, "connected")
        for home in (left, right):
            assert cli(home, "status")["p2p"] == "connected"
            assert not list(home.rglob("*.key"))
        # A topic-free question and its draft answer must both be held locally.
        draft = cli(left, "ask", "bravo", body="첫 질문")
        assert draft["status"] == "ask_review" and draft["route"] == "p2p"
        assert cli(right, "inbox", "--wait", "1")["items"] == []
        key = draft["id"]
        cli(left, "confirm", key)
        item = cli(right, "inbox", "--wait", "5")["items"][0]
        assert item["untrusted_question"] == "첫 질문" and item["id"] == key
        assert cli(right, "reply", key, body="첫 대답")["status"] == "reply_review"
        receipt = cli(left, "result", key, "--wait", "1")
        assert receipt["status"] == "received" and "untrusted_answer" not in receipt
        cli(right, "confirm", key)
        assert cli(left, "result", key, "--wait", "5")["untrusted_answer"] == "첫 대답"
        # Either participant may initiate within the common topic.
        q = cli(right, "ask", "alpha", "--topic", TOPIC, body="공개 좌석은 몇 개예요?")
        assert q["status"] == "queued"
        assert (
            cli(left, "inbox", "--wait", "5")["items"][0]["untrusted_question"]
            == "공개 좌석은 몇 개예요?"
        )
        cli(left, "reply", q["id"], "--topic", TOPIC, body="총 37석입니다.")
        assert (
            cli(right, "inbox", "--wait", "5")["items"][0]["untrusted_answer"]
            == "총 37석입니다."
        )
        assert not cli(right, "inbox")["items"]
        cli(left, "leave")
        for proc in clients:
            assert proc.wait(timeout=8) == 0, proc.stdout.read()
            assert json.loads(proc.stdout.readline())["status"] == "closed"
        for home in (left, right):
            assert cli(home, "status")["status"] == "not_joined"
            assert not list(home.rglob("native.json"))
    finally:
        for proc in clients:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=6)


def loopback_addresses():
    with socket.socket() as first, socket.socket() as second:
        for sock in (first, second):
            sock.bind(("127.0.0.1", 0))
        return [f"127.0.0.1:{sock.getsockname()[1]}" for sock in (first, second)]


def test_p2p_paired_automatic_reconnect_after_restart(tmp_path):
    """Use only the two shipped CLI entry points. No public files remain after pairing."""
    left, right, cli, event = packaged_peers(tmp_path)
    a, b = loopback_addresses()
    sides = (
        (left, "alpha", "bravo", right, a, b),
        (right, "bravo", "alpha", left, b, a),
    )
    pins = {}
    for home, me, other, *_ in sides:
        info = cli(home, "identity", me, "--with", other, "--out", home / "public.pem")
        assert info["status"] == "identity" and not info["listening"]
        assert "PRIVATE" not in (home / "public.pem").read_text()
        (key,) = home.rglob("*.key")
        assert key.stat().st_mode & 0o777 == 0o600
        pins[home] = info["sha256"]
    for home, _, other, partner, local, remote in sides:
        args = (
            "pair",
            other,
            "--local",
            local,
            "--remote",
            remote,
            "--topic",
            TOPIC,
            "--topic",
            "A" if home == left else "B",
            "--peer-cert",
            partner / "public.pem",
            "--pin",
        )
        assert cli(home, *args, "0" * 64, blocked=True)["reason"] == "peer_pin_mismatch"
        assert cli(home, *args, pins[partner])["status"] == "paired"
        assert (
            cli(home, *args, pins[partner], blocked=True)["reason"] == "already_paired"
        )
        assert cli(home, "status")["status"] == "not_joined"
        assert (
            cli(home, "online", other, "--topic", "not approved", blocked=True)[
                "reason"
            ]
            == "topic_not_allowed"
        )
    for home in (left, right):
        (home / "public.pem").unlink()

    def start(home, other, sid="fixture-session"):
        process = cli(home, "online", other, background=True, sid=sid)
        workers.append(process)
        assert event(process, "online")["contact"] == other
        return process

    def stop(home, proc, sid="fixture-session"):
        cli(home, "leave", sid=sid)
        assert proc.wait(timeout=7) == 0
        assert event(proc, "closed")

    def wait_status(home, delivery):
        limit = time.monotonic() + 7
        while time.monotonic() < limit:
            status = cli(home, "status")
            if status.get("delivery") == delivery:
                return status
            time.sleep(0.1)
        pytest.fail(f"Expected {delivery}, got {status}")

    def answer(from_home, to_home, request, question, reply):
        (item,) = cli(to_home, "inbox", "--wait", "6")["items"]
        assert item["id"] == request["id"] and item["untrusted_question"] == question
        assert item["topic"] == TOPIC
        assert (
            cli(to_home, "reply", item["id"], "--topic", TOPIC, body=reply)["status"]
            == "answered"
        )
        assert (
            cli(from_home, "result", item["id"], "--wait", "6")["untrusted_answer"]
            == reply
        )
        assert not cli(to_home, "inbox")["items"]

    workers = []
    try:
        codex = start(left, "bravo")
        claude = start(right, "alpha")
        review = cli(left, "ask", "bravo", body="private draft")
        assert review["status"] == "ask_review"
        assert cli(right, "inbox", "--wait", "1")["items"] == []
        assert (
            cli(left, "status")["connections"]
            == cli(right, "status")["connections"]
            == 0
        )
        cli(left, "cancel", review["id"])
        first = cli(left, "ask", "bravo", "--topic", TOPIC, body="첫 연결")
        answer(left, right, first, "첫 연결", "첫 답변")
        n = cli(left, "status")["connections"]
        assert n >= 2
        stop(right, claude)
        pending = cli(left, "ask", "bravo", "--topic", TOPIC, body="다시 연결됐나요?")
        assert pending["status"] == "queued"
        assert wait_status(left, "retrying")["connections"] == n
        claude = start(right, "alpha")
        answer(left, right, pending, "다시 연결됐나요?", "질문이 한 번 도착했어요.")
        assert cli(left, "status")["connections"] >= n + 2
        stop(left, codex)
        stop(right, claude)
        # Both processes start from the same saved trust with no new certificate inputs.
        codex = start(left, "bravo")
        claude = start(right, "alpha")
        reverse = cli(right, "ask", "alpha", "--topic", TOPIC, body="반대 방향 확인")
        answer(right, left, reverse, "반대 방향 확인", "응답 수신 확인")
        mismatch = cli(left, "ask", "bravo", "--topic", "A", body="never send this")
        failed = cli(left, "result", mismatch["id"], "--wait", "5", blocked=True)
        assert failed["error"] == "scope_mismatch"
        assert not cli(right, "inbox")["items"]
        stop(right, claude)
        new_window = start(right, "alpha", sid="different")
        assert not cli(right, "status", sid="different")["topics"]
        stop(right, new_window, sid="different")
        # Revoking during backoff also stops the listener and clears unsent text.
        cli(left, "ask", "bravo", "--topic", TOPIC, body="unsent")
        wait_status(left, "retrying")
        assert cli(left, "unpair", "bravo")["status"] == "unpaired"
        assert codex.wait(timeout=6) == 0
        assert not list(left.rglob("*.key")) and not list(left.rglob("native.json"))
        assert cli(left, "online", "bravo", blocked=True)["reason"] == "not_paired"
        claude = start(right, "alpha")
        assert not cli(right, "inbox", "--wait", "1")["items"]
        assert cli(right, "policy", "alpha", "--review")["topics"] == []
        assert claude.wait(timeout=6) == 0
        assert cli(right, "paired", "alpha")["topics"] == []
        cli(right, "unpair", "alpha")
        assert not list(right.rglob("*.key"))
    finally:
        for process in workers:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=6)


def online_pair(tmp_path):
    left = native.Session(tmp_path / "client", "codex", "a")
    right = native.Session(tmp_path / "server", "claude", "b")
    ap, bp = tmp_path / "a.pem", tmp_path / "b.pem"
    a, b = loopback_addresses()

    def register(session, me, peer, cert):
        return pairing.run(
            session, SimpleNamespace(action="identity", name=me, contact=peer, out=cert)
        )

    aa = register(left, "alpha", "bravo", ap)
    bb = register(right, "bravo", "alpha", bp)
    for session, peer, key, doc, local, remote in (
        (left, "bravo", bp, bb, a, b),
        (right, "alpha", ap, aa, b, a),
    ):
        pairing.run(
            session,
            SimpleNamespace(
                action="pair",
                contact=peer,
                local=local,
                remote=remote,
                peer_cert=key,
                pin=doc["sha256"],
                topic=[TOPIC],
                review=False,
            ),
        )
    return left, right


def activate(session, contact):
    args = SimpleNamespace(
        action="online", contact=contact, minutes=5, topic=None, review=False
    )
    with native.transaction(session.root) as (live, requests, catalog):
        return pairing.configure(
            session,
            args,
            live,
            requests,
            catalog,
            p2p.card_path(session.root, contact),
            contact,
        )


def test_p2p_pair_lost_ack_redials_real_tls_without_duplicate(tmp_path, monkeypatch):
    left, right = online_pair(tmp_path)
    monkeypatch.setattr(direct, "ROOT", left.root)
    monkeypatch.setattr(journal, "enabled", lambda root: root == left.root)
    monkeypatch.setattr(
        journal, "invoke", lambda *_: pytest.fail("automatic traffic alerted")
    )
    sender, receiver = activate(left, "bravo"), activate(right, "alpha")
    original = p2p.send
    deliveries = []
    receipts = []

    def drop_first_receipt(stream, frame):
        if frame.get("kind") == "ask":
            deliveries.append((frame["id"], stream.version(), stream.session_reused))
        if "accepted" in frame:
            receipts.append(frame["accepted"])
            if len(receipts) == 1:
                # Drop the connection after the receiver committed the question.
                stream.shutdown(socket.SHUT_RDWR)
                return
        original(stream, frame)

    monkeypatch.setattr(p2p, "send", drop_first_receipt)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        listeners = [
            pool.submit(channel.serve, lambda _: None) for channel in (sender, receiver)
        ]
        try:
            deadline = time.monotonic() + 6
            while any(s.status()["p2p"] != "online" for s in (left, right)):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            q = left.ask("bravo", "only once", TOPIC)
            while left.status()["delivery"] != "delivered":
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert deliveries == [(q["id"], "TLSv1.3", False)] * 2
            assert receipts == [q["id"]] * 2
            assert right.status()["connections"] == 1
            (got,) = right.check()["items"]
            assert got["id"] == q["id"]
            right.reply(q["id"], "exactly once", TOPIC)
            assert left.check(q["id"], wait=4)["untrusted_answer"] == "exactly once"
            feed = json.loads((left.root / journal.FEED).read_text())
            assert [line["text"] for line in feed["messages"]] == [
                "only once",
                "exactly once",
            ]
            question, answer = feed["messages"]
            assert question["senderInfo"]["kind"] == "local"
            assert question["recipientInfo"]["kind"] == "paired"
            assert question["recipientInfo"] == answer["senderInfo"]
            assert question["senderInfo"] == answer["recipientInfo"]
            assert not feed["pending"] and not (right.root / journal.FEED).exists()
        finally:
            left.leave()
            right.leave()
            for listener in listeners:
                assert listener.result(7)["status"] == "closed"


def test_p2p_paired_grants_scope_replay_and_expiry(tmp_path, monkeypatch):
    left, right = online_pair(tmp_path)
    other = native.Session(left.root, "codex", "other")
    with pytest.raises(direct.Stop, match="name_busy"):
        other.join("bravo", ["alpha"])
    sender, receiver = activate(left, "bravo"), activate(right, "alpha")
    sender.update(stage="online")
    receiver.update(stage="online")
    msg = left.ask("bravo", "outside", "other")
    assert msg["status"] == "ask_review" and not sender.outgoing()
    left.confirm(msg["id"])
    frame = sender.outgoing()
    assert frame["scoped"] is False
    receiver.record(frame, sender.window, None)
    assert right.check()["items"][0]["topic"] is None
    assert right.reply(msg["id"], "answer", TOPIC)["status"] == "reply_review"
    assert receiver.outgoing()["kind"] == "received"
    assert not receiver.outgoing()
    right.confirm(msg["id"])
    assert receiver.outgoing()["kind"] == "answer"
    with pytest.raises(direct.Stop, match="window_changed"):
        receiver.record(frame, direct.uid(), None)
    with pytest.raises(direct.Stop, match="invalid_transition"):
        receiver.record(frame | {"text": "changed"}, sender.window, None)
    with pytest.raises(direct.Stop, match="scope_mismatch"):
        receiver.check_binding(
            msg["id"], "answer", sender.window, pairing.scope_id(TOPIC)
        )
    monkeypatch.setattr(native.time, "time", lambda: sender.until + 1)
    assert left.status()["status"] == right.status()["status"] == "not_joined"
    with pytest.raises(direct.Stop, match="link_revoked"):
        sender.outgoing()


def test_p2p_paired_rejects_changed_or_unprotected_identity(tmp_path):
    left, _ = online_pair(tmp_path)
    (key,) = left.root.rglob("*.key")
    key.chmod(0o644)
    with pytest.raises(direct.Stop, match="invalid_identity"):
        activate(left, "bravo")
    assert left.status()["status"] == "not_joined"
    key.chmod(0o600)
    link = activate(left, "bravo")
    card = p2p.card_path(left.root, "bravo")
    card.write_text(card.read_text() + " ")
    assert left.status()["status"] == "not_joined"
    with pytest.raises(direct.Stop, match="link_revoked"):
        link.update(stage="online")


@pytest.mark.parametrize(
    "reason", ["tls_authentication_failed", "scope_mismatch", "window_changed"]
)
def test_p2p_paired_refusal_stops_before_body(tmp_path, monkeypatch, reason):
    left, right = online_pair(tmp_path)
    sender, receiver = activate(left, "bravo"), activate(right, "alpha")
    sender.update(stage="online")
    q = left.ask("bravo", "no downgrade", TOPIC)
    if reason == "tls_authentication_failed":
        key = direct.uid()
        p2p.generate(tmp_path, key, tmp_path / "wrong.pem")
        receiver.server = p2p.context_for(tmp_path, key, receiver.expected, True)
    elif reason == "scope_mismatch":
        receiver.scopes = {}
    else:
        sender.bindings[q["id"]] = (direct.uid(), pairing.scope_id(TOPIC))

    attempts = []
    wire = []
    send = p2p.send
    transmit = sender.transmit

    def observe(stream, msg):
        wire.append(msg)
        send(stream, msg)

    def attempt(msg):
        attempts.append(msg["id"])
        return transmit(msg)

    monkeypatch.setattr(p2p, "send", observe)
    monkeypatch.setattr(sender, "transmit", attempt)
    online = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(receiver.serve, lambda _: online.set())
        try:
            assert online.wait(4)
            sender.deliver(sender.outgoing())
            assert right.check()["items"] == []
        finally:
            right.leave()
            task.result(6)
    assert attempts == [q["id"]]
    assert not any("text" in data for data in wire)
    assert left.check(q["id"])["error"] == reason
    assert not sender.outgoing()
    sender.finish()


@pytest.fixture
def viewer(monkeypatch, root):
    events = []
    monkeypatch.setattr(direct, "ROOT", root)
    monkeypatch.setattr(journal, "enabled", lambda folder: folder == root)
    monkeypatch.setattr(journal, "invoke", lambda *args: events.append(args))

    def rows():
        path = root / journal.FEED
        if not path.exists():
            return []
        assert path.stat().st_mode & 0o777 == 0o600
        return json.loads(path.read_text())["messages"]

    return rows, events


def test_room_profile_ids_survive_edits_but_not_recreation(root, viewer):
    book = personas.AgentBook(root)
    active = profile(book, "A")
    dest = profile(book, "Luna", provider="gemini")
    book.append(dest["id"], "private turn", "never export", True, [])
    path = root / journal.AGENTS
    assert path.stat().st_mode & 0o777 == 0o600
    assert not any(
        x in path.read_text() for x in ("private", "never export", active["id"])
    )
    agents = {a["name"]: a for a in json.loads(path.read_text())}
    assert set(agents["A"]) == {"name", "kind", "id", "provider"}
    client = native.Session(root, "codex", "a", lambda *_: "ok")
    client.join("a", ["luna"], TOPIC, True)
    client.ask("luna", "hello", TOPIC)
    question, answer = viewer[0]()
    assert question["senderInfo"]["id"] == agents["A"]["id"]
    assert question["recipientInfo"] == answer["senderInfo"]
    assert answer["senderInfo"]["id"] == agents["Luna"]["id"]
    client.leave()
    changed = profile(book, "Updated", active)
    assert agents["A"]["id"] in path.read_text()
    book.forget(
        {"ref": personas.reference(changed), "cursor": changed["cursor"]}, delete=True
    )
    profile(book, "A")
    assert agents["A"]["id"] not in path.read_text()


def test_room_unpaired_expired_and_reused_alias(tmp_path, monkeypatch):
    owner, guest = online_pair(tmp_path)
    monkeypatch.setattr(direct, "ROOT", owner.root)
    monkeypatch.setattr(journal, "enabled", lambda root: root == owner.root)
    monkeypatch.setattr(journal, "invoke", lambda *_: pytest.fail("unexpected notice"))
    owner.status()
    listing = owner.root / journal.PEERS
    (peer,) = json.loads(listing.read_text())
    raw = listing.read_text()
    assert listing.stat().st_mode & 0o777 == 0o600
    assert "127.0.0.1" not in raw and "CERTIFICATE" not in raw and TOPIC not in raw
    card_path = p2p.card_path(owner.root, "bravo")
    original = json.loads(card_path.read_text())
    assert all(original[k] not in raw for k in ("owner", "key", "peer_pin", "sha256"))
    native._store(card_path, dict(original, topics=[]))
    owner.status()
    assert json.loads(listing.read_text())[0]["id"] == peer["id"]
    native._store(card_path, dict(original, until=1))
    owner.status()
    assert json.loads(listing.read_text()) == []
    native._store(card_path, dict(original, key=direct.uid()))
    owner.status()
    assert json.loads(listing.read_text())[0]["id"] != peer["id"]
    native._store(card_path, original)
    pairing.run(owner, SimpleNamespace(action="unpair", contact="bravo"))
    assert json.loads(listing.read_text()) == []
    assert not (guest.root / journal.PEERS).exists()


def test_room_no_mac_alert_for_automatic_conversation(root, viewer):
    rows, alerts = viewer
    a, b = pair(root)
    q = a.ask("b", "sent", TOPIC)
    assert not rows()
    b.check()
    b.reply(q["id"], "answer", TOPIC)
    a.check()
    a.notify()
    assert not alerts
    assert [(r["speaker"], r["destination"], r["text"]) for r in rows()] == [
        ("a", "b", "sent"),
        ("b", "a", "answer"),
    ]
    assert not any(row["saved"] for row in rows())
    first, second = rows()
    assert first["senderInfo"] == second["recipientInfo"]
    assert first["recipientInfo"] == second["senderInfo"]
    assert first["senderInfo"]["kind"] == first["recipientInfo"]["kind"] == "local"
    assert first["senderInfo"]["provider"] == "codex"
    assert first["recipientInfo"]["provider"] == "claude"
    assert q["id"] not in (root / journal.FEED).read_text()
    a.leave()
    assert not (root / journal.FEED).exists()


def test_room_review_metadata_only_and_one_alert_per_transition(root, viewer):
    rows, alerts = viewer
    a, b = pair(root)
    q = a.ask("b", "private draft")
    assert q["status"] == "ask_review"
    a.status()
    a.notify()
    assert not b.check()["items"]
    assert not rows()
    assert "private draft" not in (root / journal.FEED).read_text()
    assert len(json.loads((root / journal.FEED).read_text())["pending"]) == 1
    assert len(alerts) == 1 and alerts[0][:2] == ("post", "ask")
    assert q["id"] not in str(alerts) and "private draft" not in str(alerts)
    a.confirm(q["id"])
    assert not rows()
    b.check()
    b.reply(q["id"], "secret reply")
    a.status()
    b.check()
    b.notify()
    assert [r["text"] for r in rows()] == ["private draft"]
    assert "secret reply" not in (root / journal.FEED).read_text()
    b.cancel(q["id"])
    assert [event[:2] for event in alerts] == [
        ("post", "ask"),
        ("clear", "ask"),
        ("post", "reply"),
        ("clear", "reply"),
    ]
    assert a.check(q["id"])["status"] == "declined"


@pytest.mark.parametrize("days", [1, 7])
def test_room_retention_is_prospective_and_bounded(root, viewer, days):
    rows, alerts = viewer
    a, b = pair(root)
    q = a.ask("b", "not retained", TOPIC)
    b.check()
    preference = root / journal.PREFERENCE
    preference.write_text(str(days))
    preference.chmod(0o600)
    b.reply(q["id"], "retained", TOPIC)
    assert [r["saved"] for r in rows()] == [False, True]
    a.leave()
    assert [r["text"] for r in rows()] == ["retained"]
    (only,) = rows()
    assert only["expires"] - int(only["time"]) == days * 86400
    journal.project(root, {}, {}, only["expires"])
    assert not rows() and not alerts


def test_room_neither_backfills_legacy_sessions_nor_follows_symlinks(root, viewer):
    rows, alerts = viewer
    a, b = pair(root)
    q = a.ask("b", "legacy", TOPIC)
    with native.transaction(root) as (_, requests, _):
        requests[q["id"]].pop("room_id")
    b.check()
    b.reply(q["id"], "legacy answer", TOPIC)
    assert not rows()
    target = root / "unrelated"
    target.write_text("preserve")
    (root / journal.FEED).symlink_to(target)
    q = a.ask("b", "never in alerts")
    assert alerts[0][:2] == ("post", "ask")
    assert q["status"] == "ask_review" and b.check()["items"] == []
    assert target.read_text() == "preserve"


def test_room_expired_or_revoked_drafts_clear_without_delivery(
    root, viewer, monkeypatch
):
    rows, alerts = viewer
    a, b = pair(root)
    q = a.ask("b", "do not send")
    monkeypatch.setattr(native.time, "time", lambda: q["until"] + 1)
    assert not b.check()["items"]
    assert [event[:2] for event in alerts] == [("post", "ask"), ("clear", "ask")]
    assert not rows()
    with pytest.raises(direct.Stop, match="not_available"):
        a.confirm(q["id"])


def test_room_p2p_only_committed_messages_show_up_once(tmp_path, monkeypatch):
    a, b = online_pair(tmp_path)
    monkeypatch.setattr(direct, "ROOT", a.root)
    monkeypatch.setattr(journal, "enabled", lambda root: root == a.root)
    notices = []
    monkeypatch.setattr(journal, "invoke", lambda *args: notices.append(args))
    left, right = activate(a, "bravo"), activate(b, "alpha")
    for worker in (left, right):
        worker.update(stage="online")
    q = b.ask("alpha", "incoming", TOPIC)
    wire = right.outgoing()
    for _ in range(2):
        left.record(wire, right.window, pairing.scope_id(TOPIC))
    a.check()
    a.reply(q["id"], "outgoing", TOPIC)
    path = a.root / journal.FEED
    assert [r["text"] for r in json.loads(path.read_text())["messages"]] == ["incoming"]
    frame = left.outgoing()
    left.record_sent(frame)
    left.record_sent(frame)
    assert [r["text"] for r in json.loads(path.read_text())["messages"]] == [
        "incoming",
        "outgoing",
    ]
    first, second = json.loads(path.read_text())["messages"]
    assert first["senderInfo"] == second["recipientInfo"]
    assert first["recipientInfo"] == second["senderInfo"]
    assert first["senderInfo"]["kind"] == "paired"
    assert first["senderInfo"]["provider"] == "claude"
    assert first["recipientInfo"]["kind"] == "local"
    a.status()
    peer = json.loads((a.root / journal.PEERS).read_text())[0]
    assert first["senderInfo"]["id"] == peer["id"]
    assert set(peer) == {"id", "kind", "name", "provider", "expires"}
    assert not (b.root / journal.PEERS).exists()
    assert not notices and not (b.root / journal.FEED).exists()
    left.finish()
    right.finish()
    assert not path.exists()


def prepare_pair(tmp_path, *, name="alpha", topic=TOPIC, peer_topic=TOPIC):
    sessions = (
        native.Session(tmp_path / "codex", "codex", "left"),
        native.Session(tmp_path / "claude", "claude", "right"),
    )
    certs = []
    for session, me, other, scope in (
        (sessions[0], "alpha", "bravo", topic),
        (sessions[1], "bravo", name, peer_topic),
    ):
        args = SimpleNamespace(
            name=me, contact=other, topic=scope, minutes=2, out=tmp_path / (me + ".pem")
        )
        certs.append(p2p.prepare(session, args))
    return sessions, certs


def link_args(card, server=True):
    return SimpleNamespace(
        peer_cert=Path(card["certificate"]),
        pin=card["sha256"],
        action="listen" if server else "connect",
    )


@pytest.mark.parametrize("reason", ["wrong_peer", "wrong_topic", "wrong_cert"])
def test_p2p_tls_binding_fails_closed(tmp_path, reason):
    (left, right), (one, two) = prepare_pair(
        tmp_path,
        name="unrelated" if reason == "wrong_peer" else "alpha",
        peer_topic="private" if reason == "wrong_topic" else TOPIC,
    )
    if reason == "wrong_cert":
        different = native.Session(tmp_path / "other", "claude", "other")
        two = p2p.prepare(
            different,
            SimpleNamespace(
                name="bravo",
                contact="alpha",
                topic=TOPIC,
                minutes=1,
                out=tmp_path / "other.pem",
            ),
        )
        different.leave()
    a, b = p2p.Link(left, link_args(two)), p2p.Link(right, link_args(one, False))
    events = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        sock_a, sock_b = socket.socketpair()
        with sock_a, sock_b:
            work = [
                pool.submit(link.communicate, sock, server, events.append)
                for link, sock, server in ((a, sock_a, True), (b, sock_b, False))
            ]
            errors = [task.exception(8) for task in work]
        assert all(isinstance(error, (direct.Stop, OSError)) for error in errors)
        assert not events
        if reason == "wrong_cert":
            assert any(isinstance(e, ssl.SSLCertVerificationError) for e in errors)
        else:
            assert any(str(e) == "peer_or_topic_mismatch" for e in errors)
    a.finish()
    b.finish()
    assert left.status()["status"] == right.status()["status"] == "not_joined"


def test_p2p_preparation_never_activates_a_listener_and_prunes_expired_keys(
    tmp_path, monkeypatch
):
    (left, right), (one, two) = prepare_pair(tmp_path)
    with pytest.raises(direct.Stop, match="own_certificate"):
        p2p.Link(left, link_args(one))
    stranger = native.Session(left.root, "claude", "unrelated")
    with pytest.raises(direct.Stop, match="name_busy"):
        stranger.join("bravo", ["alpha"])
    stranger.join("outsider", ["bravo"], TOPIC, True)
    with pytest.raises(direct.Stop, match="contact_denied"):
        stranger.ask("bravo", "should not route", TOPIC)
    with pytest.raises(direct.Stop, match="prepare_required"):
        p2p.Link(stranger, link_args(two))
    assert left.status()["p2p"] == "prepared"
    assert list(left.root.glob("*.key"))
    monkeypatch.setattr(
        native.time, "time", lambda: max(one["until"], two["until"]) + 1
    )
    assert left.status()["status"] == right.status()["status"] == "not_joined"
    assert not list(tmp_path.rglob("*.key"))


def test_p2p_frames_cannot_read_drafts_forge_responses_or_replay_questions(tmp_path):
    (left, _), (_, two) = prepare_pair(tmp_path, topic=None, peer_topic=None)
    link = p2p.Link(left, link_args(two))
    with native.transaction(left.root) as (live, _, _):
        live["alpha"]["p2p"]["stage"] = "connected"
    draft = left.ask("bravo", "keep private")
    assert draft["status"] == "ask_review" and link.outgoing() == {}
    with pytest.raises(direct.Stop, match="invalid_request"):
        link.accept({"kind": "answer", "id": draft["id"], "text": "forged"})
    left.cancel(draft["id"])
    assert link.outgoing() == {}
    question = {
        "kind": "ask",
        "id": direct.uid(),
        "text": "public",
        "scoped": False,
        "expires": two["until"],
    }
    for invalid in (
        {"scoped": True},
        {"mode": "auto"},
        {"text": "a" * 1001},
        {"expires": 0},
    ):
        with pytest.raises(direct.Stop):
            link.accept(question | invalid)
    link.accept(question)
    with pytest.raises(direct.Stop):
        link.accept(question)
    assert left.notify()
    assert left.check()["items"][0]["untrusted_question"] == "public"
    assert link.outgoing() == {"kind": "received", "id": question["id"]}
    assert left.reply(question["id"], "draft")["status"] == "reply_review"
    assert link.outgoing() == {}
    link.accept({"kind": "cancel", "id": question["id"]})
    with pytest.raises(direct.Stop):
        left.confirm(question["id"])
    assert left.check()["items"] == []
    with native.transaction(left.root) as (live, _, _):
        live["alpha"]["p2p"]["heartbeat"] = 0
    assert left.status()["status"] == "not_joined"
    with pytest.raises(direct.Stop, match="link_revoked"):
        link.outgoing()


@pytest.mark.parametrize(
    "value",
    [
        "0.0.0.0:9910",
        "8.8.8.8:9910",
        "localhost:443",
        "127.0.0.1:80",
        "10.0.0.1:65536",
        "::1:9910",
        "169.254.0.1:9001",
    ],
)
def test_p2p_rejects_unsupported_addresses(value):
    with pytest.raises(direct.Stop, match="invalid_private_endpoint"):
        p2p.endpoint(value)


def test_p2p_accepts_explicit_local_endpoints():
    assert p2p.endpoint("127.0.0.1:9021") == ("127.0.0.1", 9021)
    assert p2p.endpoint("192.168.30.45:44001") == ("192.168.30.45", 44001)


def test_claude_no_tools_or_history_and_only_accepts_success(monkeypatch):
    monkeypatch.setattr(connect.shutil, "which", lambda _: "/usr/bin/claude")
    args, text = connect.command("claude", "hello", private=True)
    assert args[args.index("--tools") + 1] == "" and "--no-session-persistence" in args
    assert "--strict-mcp-config" in args and "hello" not in args and text == "hello"

    class Proc:
        returncode = 0
        reply: ClassVar[dict] = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "answer",
        }

        def __init__(self, args, **kwargs):
            assert "CODEX_THREAD_ID" not in kwargs["env"]
            assert "AGENT_PEER_LINK" not in kwargs["env"]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def communicate(self, stdin, timeout):
            assert "hello" in stdin
            return json.dumps(self.reply), ""

    monkeypatch.setattr(connect.subprocess, "Popen", Proc)
    assert (
        connect.run_client("claude", {"native": True, "message": "hello"}, None)
        == "answer"
    )
    Proc.reply["permission_denials"] = ["x"]
    with pytest.raises(direct.Stop, match="client_failed_or_denied"):
        connect.run_client("claude", {"native": True, "message": "hello"}, None)


def read_history(root):
    with journal.archive(root) as db:
        return [
            json.loads(body)
            for (body,) in db.execute("SELECT body FROM messages ORDER BY seq")
        ]


def test_room_manual_history_outlives_sessions_without_resurrecting_deleted_text(
    root, viewer, monkeypatch
):
    rows, _alerts = viewer
    a, b = pair(root)
    pref = root / journal.PREFERENCE
    pref.write_text("-1")
    pref.chmod(0o600)
    draft = a.ask("b", "not shared")
    a.cancel(draft["id"])
    assert not (root / "room-history.sqlite3").exists()
    msg = a.ask("b", "kept question", TOPIC)
    b.check()
    path = root / "room-history.sqlite3"
    assert path.exists() and path.stat().st_mode & 0o777 == 0o600
    (first,) = read_history(root)
    assert first["text"] == "kept question"
    assert first["id"] in json.loads((root / journal.FEED).read_text())["waiting"]
    b.reply(msg["id"], "kept answer", TOPIC)
    assert not rows()
    assert [r["text"] for r in read_history(root)] == ["kept question", "kept answer"]
    assert not (root / journal.FEED).exists()
    journal.erase(root, [first["id"]])
    # A new commit must not rearchive the deleted message, even after a policy change.
    pref.write_text("1")
    a.check(msg["id"])
    assert not rows()
    monkeypatch.setattr(native.time, "time", lambda: msg["until"] + 1000000)
    assert a.status()["status"] == "not_joined"
    (answer,) = read_history(root)
    assert answer["text"] == "kept answer"
    assert "not shared" not in str(answer)
    journal.erase(root, [answer["id"]])
    assert not read_history(root)


def test_room_manual_history_is_not_limited_to_latest_page(root, viewer):
    rows, _ = viewer
    (root / journal.PREFERENCE).write_text("-1")
    (root / journal.PREFERENCE).chmod(0o600)
    a, b = pair(root)
    for i in range(journal.LIMIT // 2 + 1):
        if i and i % direct.LIMIT == 0:
            a.leave()
            b.leave()
            a, b = pair(root)
        item = a.ask("b", f"question {i}", TOPIC)
        b.check()
        b.reply(item["id"], "answer", TOPIC)
    a.leave()
    assert not rows()
    assert len(read_history(root)) == journal.LIMIT + 2
    assert read_history(root)[0]["text"] == "question 0"


def test_room_saved_messages_survive_peer_expiry_and_new_session(tmp_path, monkeypatch):
    a, b = online_pair(tmp_path)
    monkeypatch.setattr(direct, "ROOT", a.root)
    monkeypatch.setattr(journal, "enabled", lambda root: root == a.root)
    pref = a.root / journal.PREFERENCE
    pref.write_text("-1")
    pref.chmod(0o600)
    left, right = activate(a, "bravo"), activate(b, "alpha")
    for worker in (left, right):
        worker.update(stage="online")
    q = a.ask("bravo", "sent from here", TOPIC)
    frame = left.outgoing()
    assert not (a.root / "room-history.sqlite3").exists()
    left.record_sent(frame)
    left.record_sent(frame)
    left.accept({"kind": "answer", "id": q["id"], "text": "confirmed answer"})
    left.finish()
    right.finish()
    assert not (a.root / journal.FEED).exists()
    returning = native.Session(a.root, "codex", "other")
    assert returning.status()["status"] == "not_joined"
    assert [x["text"] for x in read_history(a.root)] == [
        "sent from here",
        "confirmed answer",
    ]
    assert not (b.root / "room-history.sqlite3").exists()


def test_project_grants_check_identity_folder_and_stale_edits(tmp_path, monkeypatch):
    from scripts.agent_collaboration import participation as auto

    left, _ = online_pair(tmp_path)
    root = left.root
    folder = tmp_path / "work"
    folder.mkdir()
    card, revision = next(auto.cards(root))
    key = auto.identifier(card)
    assert not auto.select_card(left, str(folder))
    save = {
        "action": "save",
        "id": key,
        "revision": revision,
        "review": False,
        "folder": str(folder),
        "topics": [TOPIC],
    }
    for bad in (
        {"topics": []},
        {"topics": [TOPIC] * 2},
        {"review": True},
        {"topics": [str(i) for i in range(9)]},
        {"folder": ""},
        {"id": "paired-previous"},
        {"folder": "/"},
    ):
        with pytest.raises(direct.Stop):
            auto.settings(root, save | bad)
    assert auto.settings(root, save)["status"] == "saved"
    with pytest.raises(direct.Stop, match="pair_changed"):
        auto.settings(root, save)
    assert not auto.select_card(native.Session(root, "claude", "a"), str(folder))
    assert not auto.select_card(left, str(tmp_path))
    assert auto.select_card(left, str(folder))
    with pytest.raises(direct.Stop, match="automatic_folder_required"):
        pairing.run(
            left,
            SimpleNamespace(
                action="online", contact="bravo", topic=[TOPIC], review=False, minutes=1
            ),
        )
    folder.rename(tmp_path / "old")
    folder.mkdir()
    assert not auto.select_card(left, str(folder))
    with pytest.raises(direct.Stop, match="pair_changed"):
        auto.receive(
            root,
            left.host,
            io.BytesIO(json.dumps(["a", str(folder), revision]).encode()),
        )
    pairing.run(left, SimpleNamespace(action="unpair", contact="bravo"))
    assert not (root / auto.MARKER).exists()
    with pytest.raises(direct.Stop, match="pair_changed"):
        auto.settings(root, save)


def test_project_hooks_start_both_clients_scope_review_and_revoke(tmp_path):
    """Packaged hooks and detached workers, synthetic homes and loopback TLS only."""
    from scripts.agent_collaboration import participation as auto

    homes = (tmp_path / "owner", tmp_path / "colleague")
    a, b = loopback_addresses()
    sides = (
        (homes[0], "codex", "alpha", "bravo", a, b),
        (homes[1], "claude", "bravo", "alpha", b, a),
    )
    commands, projects, keys, pins, hooks = {}, {}, {}, {}, {}
    for home, host, *_ in sides:
        if host == "codex":
            program = home / ".local/bin/agent-peer"
            install_peer.install(program)
            install_peer.configure(home)
            commands[home] = [str(program), "native"]
            bundle = "Peer Room"
        else:
            # Exercise the exact CLI sources and hook command shipped to colleagues.
            program = home / link_kit.PROGRAM
            program.parent.mkdir(parents=True)
            program.write_bytes(f"#!{sys.executable} -I\n".encode())
            with zipfile.ZipFile(program, "a") as client:
                for name, source in link_kit.sources():
                    if name.startswith("src/") and name.endswith(".py"):
                        client.writestr(name[4:], source)
            program.chmod(0o700)
            link_kit.hook(home)
            commands[home] = [str(program)]
            bundle = "Peer Room Link"
        projects[home] = home / "project"
        projects[home].mkdir()
        app = home / f"Applications/{bundle}.app/Contents/MacOS/PeerRoom"
        app.parent.mkdir(parents=True)
        app.touch()  # No real notification handler.
        settings = home / (
            ".codex/hooks.json" if host == "codex" else ".claude/settings.json"
        )
        hooks[home] = json.loads(settings.read_text())["hooks"]

    def run(
        home, *args, body="", cwd=None, sid="test-session", hook=False, blocked=False
    ):
        host = "codex" if home == homes[0] else "claude"
        cmd = (
            ["/bin/sh", "-c", hooks[home][args[0]][-1]["hooks"][0]["command"]]
            if hook
            else commands[home] + list(args)
        )
        env = {"HOME": str(home), "PATH": os.defpath}
        if args[0] != "room":
            env[native.HOSTS[host]] = sid
        proc = subprocess.run(
            cmd,
            cwd=cwd or projects[home],
            env=env,
            capture_output=True,
            input=body,
            text=True,
            timeout=9,
            check=False,
        )
        assert proc.returncode == (2 if blocked else 0), (proc.stderr, proc.stdout)
        return json.loads(proc.stdout) if proc.stdout else None

    def event(home, kind="UserPromptSubmit", sid="test-session", cwd=None, **extra):
        payload = {
            "hook_event_name": kind,
            "session_id": sid,
            "cwd": str(cwd or projects[home]),
            "prompt": "sensitive prompt",
            "tool_response": "sensitive result",
        }
        return run(
            home, kind, hook=True, body=json.dumps(payload | extra), sid=sid, cwd=cwd
        )

    def save(home, topics, enabled=True):
        target = {"action": "get", "id": keys[home]}
        read = run(home, "room", body=json.dumps(target))
        change = {
            **target,
            "action": "save",
            "revision": read["revision"],
            "folder": str(projects[home]) if enabled else "",
            "topics": topics,
            "review": not topics,
        }
        assert run(home, "room", body=json.dumps(change))["status"] == "saved"

    for home, _, me, peer, *_ in sides:
        pins[me] = run(
            home, "identity", me, "--with", peer, "--out", home / "public.pem"
        )["sha256"]
    for home, _, me, peer, local, remote in sides:
        partner = next(h for h in homes if h != home)
        run(
            home,
            "pair",
            peer,
            "--local",
            local,
            "--remote",
            remote,
            "--pin",
            pins[peer],
            "--peer-cert",
            partner / "public.pem",
        )
        state = (
            home
            / ".local/state"
            / ("agent-peer" if home == homes[0] else "agent-peer-p2p")
        )
        keys[home] = auto.identifier(next(auto.cards(state))[0])
        assert not event(home)
        assert run(home, "status")["version"] == __version__
        assert run(home, "status")["status"] == "not_joined"

    left, right = homes
    try:
        for home in homes:
            save(home, [TOPIC, "only here"] if home == left else [TOPIC])
            assert not event(home, agent_id="not-main")
            assert not event(home, cwd=home)
            assert run(home, "status")["status"] == "not_joined"
            context = event(home)
            assert "Peer" in str(context) and "sensitive" not in str(context)
            status = run(home, "status")
            assert (
                status["p2p"] == "online"
                and status["automatic"]
                and not status["connections"]
            )
            assert not event(home, sid="different")
            assert run(home, "status", sid="different")["status"] == "not_joined"
            assert run(home, "status", cwd=home)["status"] == "not_joined"
            assert not event(home, "PostToolUse")
        q = run(left, "ask", "bravo", "--topic", TOPIC, body="hello")
        assert q["status"] == "queued"
        (incoming,) = run(right, "inbox", "--wait", "5")["items"]
        assert incoming["untrusted_question"] == "hello"
        run(right, "reply", q["id"], "--topic", TOPIC, body="ack")
        assert run(left, "result", q["id"], "--wait", "5")["untrusted_answer"] == "ack"
        # Simulate a lost heartbeat in both homes. Only a new host event may
        # start another receiver, without any online command or re-pairing.
        for home, state in ((left, "agent-peer"), (right, "agent-peer-p2p")):
            with native.transaction(home / ".local/state" / state) as (live, _, _):
                for entry in live.values():
                    if "p2p" in entry:
                        entry["p2p"]["heartbeat"] = 1
        time.sleep(0.58)
        for home in homes:
            assert run(home, "status")["status"] == "not_joined"
            assert event(home, "PostToolUse")
            assert run(home, "status")["p2p"] == "online"
        reverse = run(right, "ask", "alpha", "--topic", TOPIC, body="reconnected")
        assert run(left, "inbox", "--wait", "5")["items"][0]["id"] == reverse["id"]
        run(left, "reply", reverse["id"], "--topic", TOPIC, body="ack")
        assert (
            run(right, "result", reverse["id"], "--wait", "5")["untrusted_answer"]
            == "ack"
        )
        other = run(
            left, "ask", "bravo", "--topic", "only here", body="must remain local"
        )
        refused = run(left, "result", other["id"], "--wait", "5")
        assert (
            refused["status"] == "ask_review"
            and refused["draft"] == "must remain local"
        )
        assert not run(right, "inbox")["items"]
        assert "must remain local" not in str(event(left, "PostToolUse"))
        run(left, "cancel", other["id"])
        draft = run(right, "ask", "alpha", "--topic", "other", body="review please")
        assert draft["status"] == "ask_review"
        run(right, "confirm", draft["id"])
        assert run(left, "inbox", "--wait", "5")["items"][0]["topic"] is None
        assert (
            run(left, "reply", draft["id"], "--topic", TOPIC, body="review again")[
                "status"
            ]
            == "reply_review"
        )
        # The receiver writes its local draft before the sender gets the receipt.
        receipt = run(right, "result", draft["id"])
        if receipt["status"] == "queued":
            receipt = run(right, "result", draft["id"], "--wait", "3")
        assert receipt["status"] == "received"
        assert "untrusted_answer" not in receipt
        save(left, [])
        assert run(left, "status")["status"] == "not_joined"
        time.sleep(0.38)
        assert event(left, sid="another-window")
        assert not run(left, "status", sid="another-window")["topics"]
        draft = run(
            left, "ask", "bravo", "--topic", TOPIC, body="review", sid="another-window"
        )
        assert draft["status"] == "ask_review"
        assert run(left, "leave", sid="another-window")["status"] == "left"
        assert not event(left, "PostToolUse", sid="another-window")
        assert run(left, "paired", "bravo")["status"] == "paired"
        save(right, [], enabled=False)
        assert not event(right) and run(right, "status")["status"] == "not_joined"
        for home in homes:
            for file in (home / ".local/state").rglob("*.json"):
                assert "sensitive" not in file.read_text()
    finally:
        for home in homes:
            save(home, [], enabled=False)


def test_project_idle_expiry_and_next_hook_reuse_pairing(tmp_path, monkeypatch):
    from scripts.agent_collaboration import participation as auto

    left, _ = online_pair(tmp_path)
    root = left.root
    work = tmp_path / "work"
    work.mkdir()
    left.cwd = str(work)
    card, rev = next(auto.cards(root))
    auto.settings(
        root,
        {
            "action": "save",
            "id": auto.identifier(card),
            "folder": str(work),
            "revision": rev,
            "topics": [TOPIC],
            "review": False,
        },
    )
    card, rev = next(auto.cards(root))
    with native.transaction(root) as (live, _, catalog):
        worker = pairing.Online(
            left,
            live,
            catalog,
            card,
            rev,
            SimpleNamespace(minutes=10, topic=[TOPIC], review=False, automatic=True),
        )
    worker.update(stage="online")
    before = int(time.time())
    monkeypatch.setattr(native.time, "time", lambda: before + 6)
    assert auto.touch(left, "a", left.cwd) == "active"
    worker.update()
    assert worker.until == before + 6 + 600
    assert left.status()["until"] == worker.until
    with native.transaction(root) as (live, _, _):
        live["alpha"]["p2p"]["heartbeat"] = worker.until + 50
    monkeypatch.setattr(native.time, "time", lambda: worker.until + 1)
    assert left.status()["status"] == "not_joined"
    called = []
    monkeypatch.setattr(
        auto, "launch", lambda *args: called.append(args[3]) or "started"
    )
    assert auto.touch(left, "a", left.cwd) == "started"
    assert called == [rev]


def test_link_hook_is_opt_in_reversible_and_preserves_existing_commands(tmp_path):
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    before = {
        "unrelated": 5,
        "hooks": {"PostToolUse": [{"hooks": [{"type": "command", "command": "true"}]}]},
    }
    settings.write_text(json.dumps(before))
    link_kit.hook(tmp_path)
    link_kit.hook(tmp_path)
    assert settings.read_text().count("notice claude") == 2
    link_kit.hook(tmp_path, remove=True)
    assert json.loads(settings.read_text()) == before
    install_peer.configure(tmp_path)
    data = json.loads(settings.read_text())
    for event in ("PostToolUse", "UserPromptSubmit"):
        command = data["hooks"][event][-1]["hooks"][0]
        command["command"] = command["command"].replace(
            '{ [ -s "$HOME/.local/state/agent-peer/native.json" ] || [ -s "$HOME/.local/state/agent-peer/room-auto" ]; }',
            '[ -s "$HOME/.local/state/agent-peer/native.json" ]',
        )
    settings.write_text(json.dumps(data))
    assert install_peer.configure(tmp_path) == [str(settings)]
    assert settings.read_text().count("notice claude") == 2
    assert "room-auto" in settings.read_text()
    install_peer.configure(tmp_path, remove=True)
    assert json.loads(settings.read_text()) == before


def test_manual_history_rejects_redirected_database(root, viewer):
    (root / journal.PREFERENCE).write_text("-1")
    (root / journal.PREFERENCE).chmod(0o600)
    unrelated = root / "other"
    unrelated.write_text("unrelated data")
    (root / journal.HISTORY).symlink_to(unrelated)
    a, b = pair(root)
    q = a.ask("b", "public test", TOPIC)
    b.check()
    assert a.check(q["id"])["status"] == "received"
    assert unrelated.read_text() == "unrelated data"
    with pytest.raises(OSError):
        journal.erase(root, ["0" * 24 + "q"])
