"""Local notifications, conversation display and Mac app commands."""

import json
import subprocess

import pytest

from scripts.agent_collaboration import direct, journal


def test_only_installed_owner_can_notify(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(journal.sys, "platform", "darwin")
    helper = tmp_path / "PeerRoom"
    helper.touch(mode=0o700)
    monkeypatch.setattr(journal, "APP", helper)
    monkeypatch.setattr(journal, "invoke", lambda *args: pytest.fail("real alert"))
    owner = tmp_path / ".local/state/agent-peer"
    monkeypatch.setattr(direct, "ROOT", owner)
    assert not journal.enabled(owner)
    journal.team_review(owner, "fixture", 100, True)
    installed = tmp_path / ".local/bin/agent-peer/peer/journal.py"
    monkeypatch.setattr(journal, "__file__", str(installed))
    assert journal.enabled(owner)
    for other in (tmp_path / "owner", owner.with_name("agent-peer-p2p")):
        monkeypatch.setattr(direct, "ROOT", other)
        assert not journal.enabled(other)
        journal.team_review(other, "fixture", 100, True)
        journal.changed(other, {}, {})
        assert not (other / journal.FEED).exists()


def test_temporary_observation_never_reuses_a_paired_owner():
    item = {"route": "p2p", "from": "friend", "to": "mine", "profiles": {}}
    live = {
        "mine": {"lease": "one", "p2p": {}, "host": "codex"},
        "friend": {"bridge": "one", "host": "claude"},
    }
    first = journal.participant(item, live, "friend")
    assert first["kind"] == "temporary" and first["name"] == "friend"
    assert journal.participant(item, live, "mine")["kind"] == "local"
    live["friend"]["bridge"] = "two"
    assert journal.participant(item, live, "friend") is None
    live["mine"]["lease"] = "two"
    assert journal.participant(item, live, "friend")["id"] != first["id"]
    live["mine"]["p2p"] = {"pair": "legacy"}
    assert journal.participant(item, live, "friend") is None


def test_owner_directory_does_not_follow_symlinks(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "enabled", lambda *_: True)
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("untouched")
    (tmp_path / journal.AGENTS).symlink_to(sentinel)
    (tmp_path / journal.PEERS).symlink_to(sentinel)
    journal.sync_agents(tmp_path, [])
    journal.sync_peers(tmp_path)
    assert sentinel.read_text() == "untouched"


def test_directory_lists_local_tools_but_never_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "enabled", lambda *_: True)
    monkeypatch.setattr(
        journal.shutil, "which", lambda name: "/private/agy" if name == "agy" else None
    )
    journal.sync_agents(tmp_path, [])
    text = (tmp_path / journal.AGENTS).read_text()
    (actor,) = json.loads(text)
    assert actor["provider"] == actor["name"] == "gemini"
    assert "/private" not in text


def test_notification_uses_fixed_command_and_opaque_ticket(tmp_path, monkeypatch):
    helper = tmp_path / "PeerRoom"
    helper.touch(mode=0o700)
    monkeypatch.setattr(journal, "APP", helper)

    def run(argv, **kwargs):
        assert argv == [str(helper), "--alerts", "post"]
        assert set(kwargs["env"]) == {"PATH", "HOME"}
        payload = json.loads(kwargs["input"])
        assert (
            set(payload) == {"token", "kind", "expiry"} and len(payload["token"]) == 64
        )
        assert "private" not in str(kwargs)
        raise subprocess.TimeoutExpired(argv, 3)

    monkeypatch.setattr(subprocess, "run", run)
    assert not journal.invoke("post", "ask", "private request", 100)


def test_mac_reader_and_delete_use_isolated_history_across_relaunches(tmp_path):
    """Compile the app's storage and command code against a synthetic home only."""
    import sys
    from pathlib import Path

    from scripts.agent_collaboration import install_peer

    if sys.platform != "darwin" or not Path("/usr/bin/swiftc").is_file():
        pytest.skip("Mac reader requires SwiftUI")
    parent = Path(journal.__file__).parent / "peer"
    store = (
        (parent / "Conversations.swift").read_text().split("struct ColleagueNames:")[0]
    )
    command = (parent / "Sharing.swift").read_text().split("struct SharingSheet:")[0]
    home = "FileManager.default.homeDirectoryForCurrentUser"
    fixture = "URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)"
    assert store.count(home) == command.count(home) == 1
    main = tmp_path / "Reader.swift"
    main.write_text(
        store.replace(home, fixture)
        + command.replace(home, fixture)
        + """
@main struct Reader {
    static func main() async throws {
        let first = try ExchangeStore.load(limit: 2)
        print(first.messages.count, first.hasOlder == true, try ExchangeStore.retention())
        let all = try ExchangeStore.load(limit: 3)
        print(all.messages.map { $0.text }.joined(separator: ","), all.messages.last?.waitingUntil != nil)
        if CommandLine.arguments.count == 3 {
            let result = try await RoomCommand.run(.init(action: "erase", ids: [all.messages[1].id]))
            print(result.status, result.count ?? 0)
        }
    }
}
"""
    )
    exe = tmp_path / "reader"
    subprocess.run(
        ["/usr/bin/swiftc", "-parse-as-library", str(main), "-o", str(exe)],
        check=True,
        timeout=90,
    )
    app = tmp_path / "Applications/Peer Room.app/Contents/MacOS/PeerRoom"
    app.parent.mkdir(parents=True)
    app.touch()
    install_peer.install(tmp_path / ".local/bin/agent-peer")
    root = tmp_path / ".local/state/agent-peer"
    direct.files(root)
    for name, data in (
        (journal.PREFERENCE, "-1"),
        (
            journal.FEED,
            json.dumps(
                {"messages": [], "pending": [], "waiting": {"3" * 24 + "q": 4102444800}}
            ),
        ),
    ):
        (root / name).write_text(data)
        (root / name).chmod(0o600)
    with journal.archive(root) as db:
        for i in (1, 2, 3):
            ident = str(i) * 24 + "q"
            row = {
                "id": ident,
                "speaker": "a",
                "destination": "b",
                "text": str(i),
                "route": "p2p",
                "time": i,
                "expires": 253402300799,
                "answer": False,
                "saved": True,
                "permanent": True,
            }
            db.execute(
                "INSERT INTO messages(id,body) VALUES(?,?)", (ident, json.dumps(row))
            )

    def execute(*args):
        return subprocess.run(
            [str(exe), str(tmp_path), *args],
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout.splitlines()

    assert execute("delete") == ["2 true -1", "1,2,3 true", "deleted 1"]
    assert execute() == ["2 false -1", "1,3 true"]
