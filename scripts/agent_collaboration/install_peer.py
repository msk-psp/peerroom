"""Build the owner CLI, local GUI and stdio server outside the mutable worktree."""

import argparse
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

MARK = b"local-agent-peer-v1"


def install(dest, *, engine=False):
    if dest.is_symlink():
        raise ValueError("Refusing to replace a symlink")
    if dest.exists():
        if not zipfile.is_zipfile(dest):
            raise ValueError("Existing command is unrelated")
        with zipfile.ZipFile(dest) as current:
            if current.comment != MARK:
                raise ValueError("Existing command is unrelated")
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        if not engine:
            f.write(f"#!{sys.executable} -I\n".encode())
        with zipfile.ZipFile(f, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.comment = MARK
            archive.write(Path(__file__).with_name("__init__.py"), "peer/__init__.py")
            archive.writestr(
                "__main__.py",
                "from peer.question import main\nraise SystemExit(main())\n"
                if engine
                else "from peer.connect import main\nraise SystemExit(main())\n",
            )
            for name in (
                "connect.py",
                "direct.py",
                "gui.py",
                "browser_auth.py",
                "personas.py",
                "native.py",
                "p2p.py",
                "pairing.py",
                "participation.py",
                "journal.py",
                "swarm.py",
                "selection.py",
                "question.py",
                "web/index.html",
                "web/app.js",
                "web/browser-auth.mjs",
                "web/agents.mjs",
                "web/markdown.mjs",
                "web/vendor/marked.mjs",
                "web/vendor/marked.LICENSE.txt",
                "web/style.css",
            ):
                if not engine or not name.startswith("web/"):
                    archive.write(Path(__file__).parent / name, "peer/" + name)
        os.fchmod(f.fileno(), 0o700)
    os.replace(f.name, dest)


def export_client(path):
    """A portable native-only companion, with no credentials, GUI or team runner."""
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(Path(__file__).with_name("__init__.py"), "peer/__init__.py")
        archive.writestr(
            "__main__.py",
            "import argparse, os\n"
            "from peer import native\n"
            "os.umask(0o077)\n"
            "parser = argparse.ArgumentParser(description='Peer P2P companion')\n"
            "native.options(parser, portable=True)\n"
            "root = native.direct.ROOT.with_name('agent-peer-p2p')\n"
            "raise SystemExit(native.main(parser.parse_args(), None, root))\n",
        )
        for name in (
            "native.py",
            "p2p.py",
            "pairing.py",
            "direct.py",
            "personas.py",
            "participation.py",
            "journal.py",
        ):
            archive.write(Path(__file__).with_name(name), "peer/" + name)


def _replace(path, original, content):
    if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
        raise ValueError("Destination changed, inspect before reinstalling")
    if content is None:
        path.unlink()
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if original is not None else 0o600
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            os.fchmod(f.fileno(), mode)
            f.write(content)
            f.flush()
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


def configure(home, *, remove=False):
    """Change only our skill and our two named notification hooks per host."""
    skill = Path(__file__).with_name("peer").joinpath("SKILL.md").read_bytes()
    changes = []
    for host, config in (("codex", "hooks.json"), ("claude", "settings.json")):
        folder = home / ("." + host)
        settings = folder / config
        target = folder / "skills/peer/SKILL.md"
        for path in (settings, target, target.parent):
            if path.is_symlink():
                raise ValueError("Refusing to update symlinks")
        old = target.read_bytes() if target.exists() else None
        if old not in (None, skill):
            raise ValueError(f"Existing {host} peer skill differs, leaving it intact")
        if (old is not None) == remove:
            changes.append((target, old, None if remove else skill))
        original = settings.read_bytes() if settings.exists() else None
        data = json.loads(original) if original is not None else {}
        hooks = data.setdefault("hooks", {})
        previous = (
            'if [ -s "$HOME/.local/state/agent-peer/native.json" ] && '
            '[ -x "$HOME/.local/bin/agent-peer" ]; then '
            f'"$HOME/.local/bin/agent-peer" native notice {host}; fi'
        )
        command = previous.replace(
            'if [ -s "$HOME/.local/state/agent-peer/native.json" ]',
            'if { [ -s "$HOME/.local/state/agent-peer/native.json" ] || '
            '[ -s "$HOME/.local/state/agent-peer/room-auto" ]; }',
        )
        legacy = {"hooks": [{"type": "command", "command": previous, "timeout": 3}]}
        entry = {"hooks": [{"type": "command", "command": command, "timeout": 3}]}
        changed = False
        for event in ("PostToolUse", "UserPromptSubmit"):
            groups = hooks.get(event, [])
            if not isinstance(groups, list):
                raise TypeError("Invalid hook configuration")
            if legacy in groups:
                groups.remove(legacy)
                changed = True
                if not groups:
                    hooks.pop(event, None)
            if remove and entry in groups:
                groups.remove(entry)
                if not groups:
                    hooks.pop(event)
                changed = True
            elif not remove and entry not in groups:
                hooks[event] = [*groups, entry]
                changed = True
        if changed:
            new = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
            changes.append((settings, original, new))
    for path, old, new in changes:
        _replace(path, old, new)
    return [str(p) for p, _, _ in changes]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--p2p-client",
        type=Path,
        help="Export a portable Python client to a new .pyz file only",
    )
    group.add_argument(
        "--native",
        action="store_true",
        help="Install the peer skill and local notices for Codex and Claude Code",
    )
    group.add_argument(
        "--remove-native",
        action="store_true",
        help="Remove only these skills and notices",
    )
    group.add_argument("--room-engine", type=Path, help="Build the app question engine")
    args = parser.parse_args()
    if args.room_engine:
        install(args.room_engine, engine=True)
        sys.exit(0)
    if args.p2p_client:
        export_client(args.p2p_client)
        print(args.p2p_client)
        sys.exit(0)
    if not args.remove_native:
        target = Path.home() / ".local/bin/agent-peer"
        install(target)
        print(target)
    if args.native or args.remove_native:
        for changed in configure(Path.home(), remove=args.remove_native):
            print(changed)
