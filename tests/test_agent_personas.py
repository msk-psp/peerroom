"""Stored personas must not share authority, profile instructions or personal turns."""

import json
import stat
import threading
import time

import pytest

from scripts.agent_collaboration import connect, direct, gui, personas


def studio_at(root, client=None):
    studio = gui.Studio(root, client)
    studio.clients = dict.fromkeys(gui.SIDES, True)
    return studio


def save(studio, label, old=None, **values):
    profile = (
        {k: old[k] for k in personas.FIELDS}
        if old
        else {
            "name": label,
            "specialty": "editor",
            "persona": "only-" + label,
            "provider": "codex",
            "mode": "auto",
            "start": True,
            "color": "iris",
            "contacts": None,
        }
    )
    data = {
        "profile": profile | values,
        "ref": personas.reference(old) if old else None,
    }
    key = studio.agent_action("save-agent", data)["agent"]
    return studio.book.items[key]


def target(a):
    return {"ref": personas.reference(a), "cursor": a["cursor"]}


def ask(studio, a, message, keep=False):
    return studio.agent_action("chat", {**target(a), "message": message, "keep": keep})


def done(studio):
    for _ in range(350):
        snap = studio.snapshot()
        if not snap["active"]:
            return snap
        time.sleep(0.02)
    pytest.fail("agent did not finish")


def group(*agents, previous=None):
    return {
        "kind": "agents",
        "topic": "common",
        "members": [personas.reference(a) for a in agents],
        "keep": False,
        "previous": previous,
    }


def test_separate_context_restart_reset_delete(tmp_path):
    calls = []

    def client(provider, job, link, **_):
        assert link is None and provider == "codex"
        calls.append(job)
        return "response " + job["agent"]["name"]

    root = tmp_path / "local"
    s = studio_at(root, client)
    a, b = save(s, "A"), save(s, "B")
    ask(s, a, "first-only")
    a = done(s)["agents"][0]
    assert stat.S_IMODE(s.book.path.stat().st_mode) == 0o600
    assert not s.ids
    ask(s, b, "second-only")
    done(s)
    s.stop()
    s = studio_at(root, client)
    renamed = save(s, "A", a, name="A1", persona="revised")
    ask(s, renamed, "followup")
    after = done(s)["agents"][0]
    assert calls[1]["history"] == []
    assert calls[2]["history"] == [{"user": "first-only", "reply": "response A"}]
    assert calls[2]["agent"]["persona"] == "revised"
    assert "second-only" not in json.dumps(calls[2])
    assert "first-only" not in json.dumps(calls[1])
    with pytest.raises(direct.Stop, match="stale_chat"):
        ask(s, renamed, "replay")
    s.agent_action("reset-chat", target(after))
    assert "first-only" not in s.book.path.read_text()
    with pytest.raises(direct.Stop, match="stale_chat"):
        ask(s, after, "old tab")
    last = s.snapshot()["agents"][0]
    s.agent_action("remove-agent", target(last))
    fresh = save(s, "A1")
    assert not fresh["turns"] and fresh["id"] != last["id"]
    assert "second-only" in s.book.path.read_text()


def test_expiration_context_bound_and_forget_on_restart(tmp_path, monkeypatch):
    root = tmp_path / "private"
    s = studio_at(root)
    a = save(s, "A")
    for i in range(21):
        s.book.append(a["id"], f"turn{i}", str(i), i == 1, [])
    turns = s.snapshot()["agents"][0]["turns"]
    assert len(turns) == 20
    assert len(personas.context(turns)) == 8
    assert len(personas.context([{"user": "x", "reply": "y" * 8000}] * 2)) == 1
    monkeypatch.setattr(time, "time", lambda: turns[-1]["at"] + direct.TTL + 1)
    recovered = studio_at(root)
    assert recovered.snapshot()["agents"][0]["turns"] == turns[:1]
    monkeypatch.setattr(time, "time", lambda: turns[0]["until"] + 1)
    recovered.sweep()
    assert not recovered.snapshot()["agents"][0]["turns"]
    assert "turn1" not in recovered.book.path.read_text()


def test_cancel_no_late_write_or_concurrent_edit(tmp_path):
    entered = threading.Event()

    def client(*args, cancel, **kw):
        entered.set()
        cancel.wait(2)
        return "late"

    s = studio_at(tmp_path / "state", client)
    a = save(s, "A")
    ask(s, a, "pending")
    assert entered.wait(1)
    assert "pending" not in s.book.path.read_text()
    with pytest.raises(direct.Stop, match="busy"):
        save(s, "A", a, mode="off")
    with pytest.raises(direct.Stop, match="stale_chat"):
        s.agent_action("stop-chat", {"request": "old"})
    s.agent_action("stop-chat", {"request": s.snapshot()["chat"]["request"]})
    assert not done(s)["agents"][0]["turns"]
    assert "late" not in s.book.path.read_text()


@pytest.mark.parametrize(
    "invalid",
    [
        {"name": ""},
        {"persona": " "},
        {"specialty": "x\nbad"},
        {"mode": "send"},
        {"provider": "other"},
        {"start": 1},
        {"color": "<tag>"},
        {"contacts": ["fake"]},
        {"extra": 123},
    ],
)
def test_reject_invalid_profile(tmp_path, invalid):
    with pytest.raises(direct.Stop):
        save(studio_at(tmp_path / "state"), "test", **invalid)


def test_stale_profile_mutual_contacts_and_private_only(tmp_path):
    s = studio_at(tmp_path / "state")
    a = save(s, "Ada")
    with pytest.raises(direct.Stop, match="duplicate_agent"):
        save(s, "ADA")
    with pytest.raises(direct.Stop, match="invalid_agent"):
        save(s, "Ada", a, provider="gemini")
    b = save(s, "B", contacts=[a["id"]], mode="review", start=False)
    c = save(s, "C")
    with pytest.raises(direct.Stop, match="invalid_contacts"):
        s.start(group(a, b, c))
    with pytest.raises(direct.Stop, match="invalid_members"):
        s.start(group(a, a))
    with pytest.raises(direct.Stop, match="invalid_agent"):
        s.start(
            {
                **group(a, b),
                "members": [
                    personas.reference(a),
                    {**personas.reference(b), "mode": "auto"},
                ],
            }
        )
    with pytest.raises(direct.Stop, match="no_initiator"):
        s.start(group(save(s, "D", start=False), save(s, "E", start=False)))
    info, _ = s._agent_group(group(a, b))
    assert info["policies"]["p2"]["mode"] == "review"
    assert info["policies"]["p2"]["start"] is False
    off = save(s, "Ada", a, mode="off")
    with pytest.raises(direct.Stop, match="stale_agent"):
        s.start(group(a, b))
    with pytest.raises(direct.Stop, match="invalid_contacts"):
        s.start(group(off, b))
    s.agent_action("remove-agent", target(off))
    assert s.book.items[b["id"]]["contacts"] == []
    with pytest.raises(direct.Stop, match="invalid_contacts"):
        s.start(group(save(s, "Ada"), s.book.items[b["id"]]))


@pytest.mark.parametrize("count", [2, 3, 4])
def test_personalities_only_in_own_prompt_and_public_followup(tmp_path, count):
    jobs = {}

    def client(provider, job, link, **kwargs):
        side = job["self_id"]
        jobs[side] = job
        status = direct.exchange(
            s.root, provider, side, link, {"message": "post " + side}, wait=0.1
        )["status"]
        while status in ("received", "waiting"):
            status = direct.exchange(
                s.root, provider, side, link, {"finish": True}, wait=0.1
            )["status"]
        return "private result " + side

    s = studio_at(tmp_path / "state", client)
    people = [save(s, str(i)) for i in range(count)]
    s.book.append(people[0]["id"], "not-in-room", "my-secret", True, [])
    parent = s.start(group(*people))["room"]
    room = done(s)["rooms"][0]
    assert room["status"] == "closed" and len(room["messages"]) == count
    assert "only-" not in json.dumps(room)
    assert "my-secret" not in json.dumps(room)
    for i, a in enumerate(people):
        prompt = jobs[f"p{i + 1}"]
        assert prompt["agent"] == personas.identity(a)
        assert json.dumps(prompt).count("only-") == 1
        assert "not-in-room" not in json.dumps(prompt)
    with pytest.raises(direct.Stop, match="invalid_parent"):
        s.start(group(*reversed(people), previous=parent))
    s.start(group(*people, previous=parent))
    assert done(s)["rooms"][0]["status"] == "closed"
    for job in jobs.values():
        assert len(job["previous"]["posts"]) == count
        assert "private result" not in json.dumps(job)
        assert "my-secret" not in json.dumps(job)
    s.change("remove", {"room": parent})
    with pytest.raises(direct.Stop, match="invalid_parent"):
        s.start(group(*people, previous=parent))


def test_chat_cli_does_not_pair_or_expose_prompt(monkeypatch):
    monkeypatch.setattr(connect.shutil, "which", lambda s: s)
    for side in gui.SIDES:
        args, stdin = connect.command(side, "private message", private=True)
        assert "private message" not in " ".join(args)
        assert "private message" in stdin
        if side == "gemini":
            assert json.loads(stdin)["message"]["content"] == "private message"
            assert (
                json.loads(args[args.index("--settings") + 1])["permissions"]["allow"]
                == []
            )
        else:
            assert "mcp_servers.agent_peer.enabled=false" in args
            assert "AGENT_PEER_LINK" not in " ".join(args)
    event = {
        "type": "item.completed",
        "item": {
            "type": "mcp_tool_call",
            "server": "agent_peer",
            "tool": "peer_exchange",
            "status": "completed",
        },
    }
    with pytest.raises(direct.Stop, match="unexpected_tool"):
        connect.codex_result(json.dumps(event), private=True)


def test_gemini_only_accepts_one_successful_terminal_result():
    ok = json.dumps(
        {"event": "result", "result": {"status": "SUCCESS", "response": "ready"}}
    )
    init = json.dumps({"event": "init"})
    assert connect.gemini_stream_result(init + "\n" + ok)["response"] == "ready"
    step = {"step_type": "tool", "tool_name": "call_mcp_tool"}
    stream = json.dumps({"event": "step_update", "step_update": step}) + "\n" + ok
    assert connect.gemini_stream_result(stream)["response"] == "ready"
    with pytest.raises(direct.Stop, match="unexpected_tool"):
        connect.gemini_stream_result(stream, private=True)
    with pytest.raises(direct.Stop, match="unexpected_tool"):
        connect.gemini_stream_result(stream.replace("call_mcp_tool", "run_command"))
    for output in (
        init,
        ok + "\n" + ok,
        ok + "\n" + init,
        '{"event":"error"}\n' + ok,
        ok.replace("SUCCESS", "ERROR"),
    ):
        with pytest.raises(direct.Stop):
            connect.gemini_stream_result(output)
