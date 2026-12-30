"""The paired clients use actual stdio above this layer. Unit tests never call a model."""

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from scripts.agent_collaboration import connect, install_peer
from scripts.agent_collaboration import direct as d


def make(root, mode="auto", start=True):
    return d.create(
        root, dict.fromkeys(d.OTHER, mode), {"codex": start, "gemini": True}
    )


@pytest.fixture
def pair(tmp_path):
    root = tmp_path / "state"
    room, links = make(root)
    return root, room, links


def use(root, links, side, message="", **kw):
    return d.exchange(
        root, side, side, links[side], {"message": message}, wait=kw.get("wait", 0)
    )


@pytest.mark.parametrize("first", ["codex", "gemini"])
def test_either_client_can_ask_first(pair, first):
    root, room, links = pair
    second = d.OTHER[first]
    assert use(root, links, first, "편도 시간은 몇 분인가요?")["status"] == "waiting"
    assert use(root, links, second)["untrusted_messages"] == [
        "편도 시간은 몇 분인가요?"
    ]
    use(root, links, second, "23분입니다. 환승 시간은 포함할까요?")
    assert use(root, links, first)["untrusted_messages"] == [
        "23분입니다. 환승 시간은 포함할까요?"
    ]
    assert use(root, links, first)["status"] == "waiting"
    assert use(root, links, second)["status"] == "done"
    status = d.report(root, room)
    assert status["status"] == "closed"
    assert all(m["received"] for m in status["messages"])
    assert all(
        token.split(".")[1] not in json.dumps(status) for token in links.values()
    )
    assert use(root, links, first, "another?") == {"status": "ended"}


def test_real_wait_wakes_on_message(pair):
    root, _, links = pair
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(use, root, links, "codex", wait=3)
        use(root, links, "gemini", "A new constraint")
        assert pending.result(timeout=5)["untrusted_messages"] == ["A new constraint"]
    assert use(root, links, "codex")["status"] == "waiting"
    assert use(root, links, "gemini")["status"] == "done"


def test_simultaneous_questions_do_not_end_early(pair):
    root, room, links = pair
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(use, root, links, who, who + " asks", wait=3) for who in d.OTHER
        ]
        assert [x.result(timeout=5)["from"] for x in calls] == ["gemini", "codex"]
    assert len(d.report(root, room)["messages"]) == 2


def test_empty_checks_are_not_messages(pair):
    root, room, links = pair
    for k in links:
        use(root, links, k)
    result = d.report(root, room)
    assert result["status"] == "closed" and result["messages"] == []


def test_unbound_swapped_manual_and_other_connection_denied(pair):
    root, room, links = pair
    for token, args in [
        ("", {}),
        (links["gemini"], {}),
        ("", {"link": links["codex"]}),
    ]:
        with pytest.raises(d.Stop, match="not_paired"):
            d.exchange(root, "codex", "c", token, args, 0)
    use(root, links, "codex")
    with pytest.raises(d.Stop, match="another_session"):
        d.exchange(root, "codex", "c", links["codex"], {}, 0)
    assert d.report(root, room)["messages"] == []


def test_disjoint_pairs(pair):
    root, _, links = pair
    other, extra = make(root)
    use(root, links, "codex", "one project")
    assert use(root, extra, "gemini")["status"] == "waiting"
    assert d.report(root, other)["messages"] == []


@pytest.mark.parametrize(
    "args",
    [
        {"message": "send", "to": "outsider"},
        {"tool": "shell"},
        {"message": "x" * 1001},
        {"message": "\x1b[31mred"},
        {"message": {}},
        {"message": "a\u202eb"},
    ],
)
def test_no_destination_override_or_unsafe_payload(pair, args):
    root, room, links = pair
    with pytest.raises(d.Stop):
        d.exchange(root, "codex", "c", links["codex"], args, 0)
    assert d.report(root, room)["messages"] == []


def test_no_invitation_in_body(pair):
    root, _, links = pair
    with pytest.raises(d.Stop, match="routing_code_blocked"):
        use(root, links, "codex", links["codex"])


def test_manual_review_race(tmp_path):
    root = tmp_path / "peer"
    room, links = make(root, "review")

    def manual(side, body):
        return d.exchange(
            root, side, side, "", {"message": body, "link": links[side]}, 0
        )

    assert manual("gemini", "Unpublished")["status"] == "review"
    assert "Unpublished" not in json.dumps(d.report(root, room, "codex"))
    assert manual("codex", "")["status"] == "waiting"
    ticket = d.report(root, room, "gemini")["pending"]["id"]
    with pytest.raises(d.Stop, match="stale_review"):
        d.review(root, room, "codex", ticket, True)

    def attempt(_):
        try:
            d.review(root, room, "gemini", ticket, True)
            return True
        except d.Stop:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, range(2))) == 1
    assert manual("codex", "")["untrusted_messages"] == ["Unpublished"]
    assert len(d.report(root, room)["messages"]) == 1


@pytest.mark.parametrize("action", ["decline", "revoke", "expire"])
def test_stale_reviews_are_refused(tmp_path, action):
    root = tmp_path / "peer"
    room, links = make(root, "review")
    use(root, links, "codex", "draft")
    ticket = d.report(root, room, "codex")["pending"]["id"]
    if action == "decline":
        d.review(root, room, "codex", ticket, False)
    if action == "revoke":
        d.end(root, room)
    if action == "expire":
        with d.locked(root, room) as obj:
            obj["until"] = 0
    with pytest.raises(d.Stop, match="stale_review"):
        d.review(root, room, "codex", ticket, True)
    assert d.report(root, room, "codex")["pending"] is None
    assert d.report(root, room)["messages"] == []


def test_revoke_before_receipt(pair):
    root, room, links = pair
    use(root, links, "codex", "sensitive")
    d.end(root, room)
    with pytest.raises(d.Stop, match="not_paired"):
        use(root, links, "gemini")
    assert not d.report(root, room)["messages"]


def test_reply_only_and_no_contact(tmp_path):
    root = tmp_path / "peer"
    _, links = make(root, start=False)
    with pytest.raises(d.Stop, match="initiation_disabled"):
        use(root, links, "codex", "First")
    use(root, links, "gemini", "Question")
    use(root, links, "codex")
    use(root, links, "codex", "Allowed")
    assert use(root, links, "gemini")["untrusted_messages"] == ["Allowed"]
    _, off = make(root, "off")
    with pytest.raises(d.Stop, match="contact_disabled"):
        use(root, off, "gemini")


def test_limits_and_retry(pair):
    root, room, links = pair
    for i in range(d.LIMIT):
        use(root, links, "codex", str(i))
    assert use(root, links, "codex", "too much")["status"] == "limit"
    assert len(d.report(root, room)["messages"]) == d.LIMIT
    _, other = make(root)
    use(root, other, "gemini", "Repeated question")
    assert use(root, other, "gemini", " Repeated  question ")["status"] == "repeated"


def test_projection_before_either_native_prompt():
    job = {"brief": "ordinary", "facts": "private-marker", "other": "secret"}
    for allow, accept in [(["brief"], connect.KEYS), (connect.KEYS, ["brief"])]:
        safe = connect.project(job, allow, accept)
        assert safe == {"brief": "ordinary"}
        assert "private-marker" not in connect.PAIRING + json.dumps(safe)
    assert connect.project(job, connect.KEYS, connect.KEYS) == {
        "brief": "ordinary",
        "facts": "private-marker",
    }
    with pytest.raises(d.Stop, match="no_shared_brief"):
        connect.project(job, [], connect.KEYS)


def test_native_clients_run_with_scoped_permissions(monkeypatch):
    monkeypatch.setattr(connect.shutil, "which", lambda name: name)
    for role in d.OTHER:
        args, _ = connect.command(role, "public")
        assert not any(x.startswith("--dangerously") for x in args)
        if role == "gemini":
            settings = json.loads(args[args.index("--settings") + 1])
            assert settings["permissions"]["allow"] == ["mcp(agent_peer/peer_exchange)"]
        else:
            assert "--ignore-user-config" not in args
            assert (
                'mcp_servers.agent_peer.tools.peer_exchange.approval_mode="approve"'
                in args
            )


def test_packaged_stdio_does_not_expose_owner_actions(tmp_path):
    program = tmp_path / "agent-peer"
    install_peer.install(program)
    assert program.stat().st_mode & 0o777 == 0o700
    requests = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {
            "id": 3,
            "method": "tools/call",
            "params": {"name": "approve", "arguments": {}},
        },
        {
            "id": 4,
            "method": "tools/call",
            "params": {"name": "peer_exchange", "arguments": {}},
        },
    ]
    proc = subprocess.run(
        [str(program), "serve", "gemini"],
        env={"HOME": str(tmp_path), "PATH": os.defpath},
        text=True,
        input="".join(json.dumps(m) + "\n" for m in requests),
        capture_output=True,
        check=True,
        timeout=10,
    )
    res = list(map(json.loads, proc.stdout.splitlines()))
    assert len(res) == 4
    assert [t["name"] for t in res[1]["result"]["tools"]] == ["peer_exchange"]
    assert res[2]["error"]["code"] == -32601
    assert "not_paired" in res[3]["result"]["content"][0]["text"]
    dest = Path(tmp_path / "existing")
    dest.write_text("original")
    with pytest.raises(ValueError):
        install_peer.install(dest)
    assert dest.read_text() == "original"
