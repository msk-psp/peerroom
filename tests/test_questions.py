"""Owner question protocol, using isolated profiles and deterministic substitute clients."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile

import pytest

from scripts.agent_collaboration import (
    direct,
    gui,
    install_peer,
    native,
    personas,
    question,
    selection,
)


@pytest.fixture
def owner(tmp_path):
    root = tmp_path / "profiles"
    direct.files(root)
    book = personas.AgentBook(root)
    for i in range(4):
        fields = dict(
            name=f"member-{i}",
            specialty="analysis",
            persona=f"hidden-{i}",
            color="iris",
            provider="codex",
            mode="auto",
            start=True,
            contacts=None,
        )
        key = book.save({"profile": fields, "ref": None})["agent"]
        book.append(key, "private question", "private history", True, [])
    return root, book


def simulated(plan=None):
    def run(provider, job, link, *, cancel):
        stage = job["stage"]
        assert link is None and not cancel.is_set()
        assert "private" not in str(job)
        assert "roster" not in job and "ballots" not in job
        other = {k: v for k, v in job.items() if k != "agent"}
        assert "hidden" not in str(other) and "member-" not in str(other)
        if stage == "draft":
            assert set(job) == {"stage", "topic", "agent"}
        if stage == "review":
            return json.dumps({k: "check cost" for k in job["choices"]})
        if stage in ("vote", "revote"):
            key = next(iter(job["choices"]))
            assert all(v == "revised" for v in job["choices"].values())
            if plan:
                key = plan(stage, job["choices"])
            return json.dumps(
                {"choice": key, "reason": "too costly" if key == "B" else "support"}
            )
        if stage == "revise":
            assert len(job["feedback"]) == len(job["answers"]) - 1
            assert set(job["discussion"]) == set(job["answers"])
            return "revised"
        return "public contribution"

    return run


@pytest.mark.parametrize("n", (3, 4))
def test_blind_evaluation_barriers_and_strict_majority(owner, n):
    root, book = owner
    events = []
    group = [a["name"] for a in book.items.values()][:n]
    client = simulated()
    choices = {}

    def record(provider, job, link, **kwargs):
        if "choices" in job:
            roles = choices.setdefault(job["agent"]["name"], [])
            roles.append(tuple(job["choices"]))
        return client(provider, job, link, **kwargs)

    result = selection.select(root, group, "public", record, events.append)
    assert result["winner"] == "A"
    assert result["rounds"][0]["counts"]["A"] == n - 1
    assert {"answer": "B", "text": "too costly"} in result["rounds"][0]["reasons"]
    assert all(
        len(x) == 2 and x[0] == x[1] and len(x[0]) == n - 1 for x in choices.values()
    )
    assert len(set(x[0] for x in choices.values())) == n
    assert [e["event"] for e in events] == ["start"] + (
        ["phase"] + n * ["ready"]
    ) * 5 + ["tally"]
    assert [e["phase"] for e in events if "phase" in e] == [
        "draft",
        "review",
        "debate",
        "revise",
        "vote",
    ]
    assert "too costly" not in str(events)
    assert "hidden" not in str(result)
    assert "member-" not in str(result)


@pytest.mark.parametrize("final", ("winner", "split", "abstain"))
def test_half_does_not_win_and_runoff_is_bounded(owner, final):
    root, book = owner
    names = [a["name"] for a in book.items.values()]
    events = []

    def plan(stage, choices):
        if stage == "vote":
            own = (set("ABCD") - set(choices)).pop()
            return "A" if own in "BD" else "B"
        assert set(choices) <= {"A", "B"}
        if final == "abstain":
            return "-"
        if final == "split":
            return next(iter(choices)) if len(choices) == 1 else "-"
        return next(iter(choices))

    result = selection.select(root, names, "public", simulated(plan), events.append)
    assert result["winner"] == ("A" if final == "winner" else None)
    assert len(result["rounds"]) == 2
    assert result["rounds"][0]["counts"] == {"A": 2, "B": 2, "C": 0, "D": 0}
    assert len(result["answers"]) == 4
    assert sum(e.get("phase") == "runoff" for e in events) == 1


def test_three_way_tie_retains_all_candidates(owner):
    root, book = owner
    names = [a["name"] for a in book.items.values()][:3]

    def cycle(stage, choices):
        own = (set("ABC") - set(choices)).pop()
        return dict(A="B", B="C", C="A")[own]

    result = selection.select(root, names, "public", simulated(cycle), lambda e: None)
    assert result["winner"] is None
    assert all(set(r["counts"]) == set("ABC") for r in result["rounds"])


@pytest.mark.parametrize(
    "stage,text",
    [
        ("review", '{"B":"missing C"}'),
        ("vote", '{"choice":"A","reason":"self"}'),
        ("vote", '{"choice":"C","choice":"B","reason":"invalid"}'),
        ("vote", '{"choice":"C","reason":""}'),
        ("revote", '{"choice":"D","reason":"ineligible"}'),
        ("vote", "not JSON"),
    ],
)
def test_invalid_ballots_never_count(stage, text):
    with pytest.raises(direct.Stop, match="invalid_" + stage):
        selection.parse(stage, text, {"B": "b", "C": "c"})


def test_permissions_and_stale_profiles_are_checked_before_send(owner, monkeypatch):
    root, book = owner
    monkeypatch.setattr(question.shutil, "which", lambda _: "installed")
    query = question.dispatch(root, {"action": "profiles"}, None, None, None)
    assert "hidden" not in str(query) and "private" not in str(query)
    members = [personas.reference(a) for a in query["profiles"]]
    request = dict(action="ask", mode="select", topic="public", members=members[:2])
    with pytest.raises(direct.Stop, match="selection_minimum"):
        question.dispatch(root, request, None, None, None)
    request["members"] = members
    agent = book.items[members[0]["id"]]
    fields = {k: agent[k] for k in personas.FIELDS}
    book.save({"ref": members[0], "profile": fields | {"start": False}})
    with pytest.raises(direct.Stop, match="settings_changed"):
        question.dispatch(root, request, None, None, None)
    names = [a["name"] for a in book.items.values()]
    with pytest.raises(direct.Stop, match="reply_only"):
        selection.select(root, names, "public", None, None)
    book.save(
        {
            "ref": native.version(book.items[agent["id"]]),
            "profile": fields | {"contacts": []},
        }
    )
    with pytest.raises(direct.Stop, match="contact_denied"):
        selection.select(root, names, "public", None, None)


def test_cancellation_does_not_start_another_phase(owner):
    root, book = owner
    cancel = threading.Event()
    events = []

    def emit(event):
        events.append(event)
        if event["event"] == "ready":
            cancel.set()

    with pytest.raises(direct.Stop, match="cancelled"):
        selection.select(
            root,
            [a["name"] for a in book.items.values()],
            "public",
            simulated(),
            emit,
            cancel=cancel,
        )
    assert [e["phase"] for e in events if "phase" in e] == ["draft"]
    assert not any(e["event"] in ("tally", "end") for e in events)


@pytest.mark.parametrize("saved", (False, True))
def test_studio_publishes_result_and_never_replays_it_as_free_history(owner, saved):
    root, book = owner
    ready, release = threading.Event(), threading.Event()

    def watch(provider, job, link, **kwargs):
        if job["stage"] == "vote":
            ready.set()
            release.wait(4)
        return simulated()(provider, job, link, **kwargs)

    studio = gui.Studio(root, watch)
    studio.clients["codex"] = True
    data = dict(mode="select", topic="public", keep=False)
    if saved:
        data.update(
            kind="agents",
            previous=None,
            members=[personas.reference(p) for p in book.items.values()],
        )
    else:
        data.update(
            kind="swarm",
            members=[
                {"role": str(i), "provider": "codex", "mode": "auto", "start": True}
                for i in range(3)
            ],
        )
    room = studio.start(data)["room"]
    assert ready.wait(4)
    worker = studio.active.threads[0]
    partial = studio.snapshot()["rooms"][0]
    assert partial["selection"] == {"phase": "vote", "ready": []}
    assert not partial["messages"]
    release.set()
    worker.join(4)
    final = studio.snapshot()["rooms"][0]
    assert final["status"] == "closed" and final["finished"]
    assert final["selection"]["result"]["winner"] == "A"
    assert "hidden" not in str(final)
    if saved:
        del data["mode"]
        with pytest.raises(direct.Stop, match="invalid_parent"):
            studio.start({**data, "previous": room})


def test_embedded_engine_is_portable_and_cannot_start_from_an_unknown_request(tmp_path):
    engine = tmp_path / "questions.pyz"
    install_peer.install(engine, engine=True)
    assert engine.read_bytes().startswith(b"PK")
    with zipfile.ZipFile(io.BytesIO(engine.read_bytes())) as arc:
        assert "peer/selection.py" in arc.namelist()
        assert not any("web/" in n for n in arc.namelist())

    def invoke(request):
        return subprocess.run(
            [sys.executable, "-I", engine],
            input=json.dumps(request),
            env={"HOME": str(tmp_path), "PATH": os.defpath},
            text=True,
            capture_output=True,
        )

    assert json.loads(invoke({"action": "profiles"}).stdout)["profiles"] == []
    assert invoke({"action": "ask", "topic": "test"}).returncode == 2


def test_mac_question_view_model_and_embedded_engine(tmp_path):
    """Exercise both modes with local fake clients and the actual app subprocess."""
    from pathlib import Path

    if sys.platform != "darwin" or not Path("/usr/bin/swiftc").is_file():
        pytest.skip("Requires macOS SwiftUI")
    root = tmp_path / ".local/state/agent-peer"
    direct.files(root)
    book = personas.AgentBook(root)
    for name in ("One", "Two", "Three"):
        book.save(
            dict(
                ref=None,
                profile=dict(
                    name=name,
                    specialty="test",
                    persona="private-persona-do-not-store",
                    color="iris",
                    provider="codex",
                    mode="auto",
                    start=True,
                    contacts=None,
                ),
            )
        )
    folder = tmp_path / ".local/bin"
    install_peer.install(folder / "agent-peer")
    install_peer.install(tmp_path / "questions.pyz", engine=True)
    fake = folder / "codex"
    fake.write_text(
        f"#!{sys.executable} -I\n"
        + r"""
import os, sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path.home() / 'questions.pyz'))
from peer import direct
job = json.loads(sys.stdin.read().splitlines()[-1])
answer = "sample"
if job['topic'] == 'stop' and job.get('stage') == 'review':
    time.sleep(20)
if 'stage' not in job:
    link = os.environ['AGENT_PEER_LINK']
    side = job['self_id']
    def send(**data):
        return direct.exchange(direct.ROOT, "codex", side, link, data, wait=.1)['status']
    status = send(message=side)
    while status in ("waiting", "received"):
        status = send(finish=True)
elif job['stage'] == 'review':
    answer = json.dumps(dict.fromkeys(job['choices'], 'check'))
elif job['stage'] in ('vote', 'revote'):
    choice = '-' if job['topic'] == '결선' else next(iter(job['choices']))
    answer = json.dumps(dict(choice=choice, reason='clear'))
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=answer))))
print(json.dumps(dict(type='turn.completed')))
"""
    )
    fake.chmod(0o700)
    test = Path(__file__).with_name("QuestionChecks.swift")
    exe = tmp_path / "checker"
    subprocess.run(
        [
            "/usr/bin/swiftc",
            "-parse-as-library",
            Path(question.__file__).parent / "peer/Questions.swift",
            Path(question.__file__).parent / "peer/QuestionHistory.swift",
            test,
            "-o",
            exe,
        ],
        check=True,
        timeout=90,
    )
    out = subprocess.run([exe, tmp_path], capture_output=True, timeout=45, text=True)
    assert out.returncode == 0, out.stderr[:1500]
    assert "question checks passed" in out.stdout
    history = root / "room-questions.sqlite3"
    assert history.stat().st_mode & 0o777 == 0o600
    raw = history.read_bytes()
    assert b"private-persona-do-not-store" not in raw
    for profile in book.items.values():
        assert profile["id"].encode() not in raw
        assert profile["revision"].encode() not in raw
    (tmp_path / "questions.pyz").unlink()
    (root / "personas.json").unlink()
    fake.unlink()
    out = subprocess.run(
        [exe, tmp_path, "reopen"], capture_output=True, timeout=10, text=True
    )
    assert out.returncode == 0, out.stderr[:1500]
    assert "history checks passed" in out.stdout
    import sqlite3

    with sqlite3.connect(history) as db:
        assert db.execute("SELECT count(*) FROM questions").fetchone() == (3,)
        assert db.execute(
            "SELECT count(*) FROM questions WHERE selected=0"
        ).fetchone() == (0,)

    def rejected():
        out = subprocess.run(
            [exe, tmp_path, "unsafe"], capture_output=True, timeout=10, text=True
        )
        assert out.returncode == 0 and "unsafe history rejected" in out.stdout

    history.chmod(0o644)
    rejected()
    history.chmod(0o600)
    target = history.rename(tmp_path / "saved")
    history.symlink_to(target)
    rejected()
    history.unlink()
    os.link(target, history)
    rejected()
