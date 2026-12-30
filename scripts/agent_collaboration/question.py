"""Stdin-only bridge for the owner app. No relay server or history API."""

import json
import os
import shutil
import signal
import sys
import threading

from . import connect, direct, native, personas, selection, swarm


def profiles(root):
    direct.files(root)
    return [
        {
            **personas.reference(a),
            "name": a["name"],
            "specialty": a["specialty"],
            "provider": a["provider"],
            "mode": a["mode"],
            "start": a["start"],
            "installed": bool(
                shutil.which({"gemini": "agy"}.get(a["provider"], a["provider"]))
            ),
        }
        for a in native.profiles(root).values()
    ]


def dispatch(root, request, client, emit, cancel):
    if request == {"action": "profiles"}:
        return {"event": "profiles", "profiles": profiles(root)}
    if (
        not isinstance(request, dict)
        or set(request) != {"action", "mode", "topic", "members"}
        or request["action"] != "ask"
        or request["mode"] not in ("free", "select")
        or not isinstance(request["members"], list)
        or not 2 <= len(request["members"]) <= 4
    ):
        raise direct.Stop("invalid_members")
    roster = {a["id"]: a for a in profiles(root)}
    names = []
    for ref in request["members"]:
        saved = roster.get(ref["id"])
        if not saved or personas.reference(saved) != ref:
            raise direct.Stop("settings_changed")
        if not saved["installed"]:
            raise direct.Stop("missing_client")
        names.append(saved["name"])
    select = request["mode"] == "select"
    run = selection.select if select else swarm.discuss
    return run(
        root,
        names,
        request["topic"],
        client,
        emit,
        cancel=cancel,
        expected=request["members"],
        **({"checkpoint": emit} if select else {}),
    )


def main():
    os.umask(0o077)
    cancel = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: cancel.set())
    signal.signal(signal.SIGINT, lambda *_: cancel.set())

    def emit(value):
        print(json.dumps(value, ensure_ascii=False), flush=True)

    try:
        if sys.version_info < (3, 11):
            raise direct.Stop("python_version")
        if os.environ.get("AGENT_PEER_LINK"):
            raise direct.Stop("nested_discussion")
        request = json.loads(sys.stdin.buffer.read(65537))
        emit(dispatch(direct.ROOT, request, connect.run_client, emit, cancel))
        return 0
    except direct.Stop as exc:
        reason = str(exc)
    except Exception:  # No exceptions with prompt or local path data on the wire.
        reason = "client_failed"
    emit({"event": "error", "reason": reason})
    return 2
