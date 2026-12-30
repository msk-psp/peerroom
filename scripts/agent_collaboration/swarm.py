"""One owner-requested discussion. No server, repository tools, or saved chat history."""

import concurrent.futures
import itertools
import json
import os
import sys
import threading

from . import direct, gui, native, personas


def participants(root, names):
    keys = [native.alias(n) for n in names]
    if not 2 <= len(keys) <= 4 or len(set(keys)) != len(keys):
        raise direct.Stop("invalid_members")
    with native.transaction(root) as (live, _, catalog):
        if any(k not in catalog for k in keys):
            raise direct.Stop("unknown_profile")
        for left, right in itertools.combinations(keys, 2):
            native.allowed(left, right, catalog)
        if any(k in live for k in keys):
            raise direct.Stop("existing_session")
        group = [catalog[k] for k in keys]
        if any(a["mode"] != "auto" for a in group):
            raise direct.Stop("review_required")
        return group


def progress_line(count, ready, total):
    line = f"발언 {count}/{direct.LIMIT}"
    if count == direct.LIMIT:
        line += " · 추가 발언 불가"
    line += f" · 토론을 마치자는 의견 {ready}/{total}명"
    if 0 < ready < total and count < direct.LIMIT:
        line += " (새 발언 시 초기화)"
    return line


def updates(run, offset, emit):
    progress = run["progress"]
    prior = progress[offset - 1][0] if offset else 0
    for count, ready in progress[offset:]:
        if count > prior:
            message = run["messages"][count - 1]
            emit(
                {
                    "event": "post",
                    "n": count,
                    "from": message["from"],
                    "text": message["text"],
                }
            )
            prior = count
        emit(
            {
                "event": "progress",
                "line": progress_line(count, ready, len(run["modes"])),
            }
        )
    return len(progress)


def discuss(
    root, names, topic, client, emit, *, improve=False, expected=None, cancel=None
):
    group = participants(root, names)
    if expected is not None and [personas.reference(a) for a in group] != expected:
        raise direct.Stop("settings_changed")
    info, extra = gui.profile_assignment(group, topic, False)
    policies = info["policies"]
    providers = {k: p["provider"] for k, p in policies.items()}
    cancel = cancel or threading.Event()
    errors, results = {}, {}

    def work(side):
        if participants(root, names) != group:
            raise direct.Stop("settings_changed")
        job = {**info["jobs"][side], **extra[side]}
        if improve:
            job["improve"] = True
        return client(
            providers[side],
            job,
            links[side],
            cancel=cancel,
            reply_only=not policies[side]["start"],
        )

    room, links = direct.create(
        root,
        {k: p["mode"] for k, p in policies.items()},
        {k: p["start"] for k, p in policies.items()},
        providers=providers,
    )
    try:
        with direct.locked(root, room) as state:
            state["progress"] = []
            state["profile_refs"] = {
                native.alias(a["name"]): personas.reference(a) for a in group
            }
        emit(
            {
                "event": "start",
                "route": "fresh",
                "providers": providers,
                "roles": {k: p["role"] for k, p in policies.items()},
            }
        )
        previous = None
        offset = 0
        with concurrent.futures.ThreadPoolExecutor(len(group)) as pool:
            try:
                tasks = {pool.submit(work, side): side for side in policies}
                while tasks:
                    done, _ = concurrent.futures.wait(
                        tasks,
                        timeout=0.5,
                        return_when=concurrent.futures.FIRST_COMPLETED,
                    )
                    run = direct.report(root, room)
                    offset = updates(run, offset, emit)
                    for task in done:
                        side = tasks.pop(task)
                        try:
                            result = task.result()
                            if not result or not run["checks"][side]:
                                raise direct.Stop("invalid_result")
                            if run["status"] == "open":
                                raise direct.Stop("early_exit")
                            results[side] = result
                        except direct.Stop as exc:
                            errors[side] = str(exc)
                        except Exception:  # noqa: BLE001 -- never echo private client inputs
                            errors[side] = "client_failed"
                    live = {
                        "event": "live",
                        "phase": "summary" if run["status"] == "closed" else "free",
                        "waiting": run["finished_by"],
                        "ready": sorted(results),
                        "checked": [s for s, n in run["checks"].items() if n],
                    }
                    if live != previous:
                        emit(live)
                        previous = live
                    if (errors or cancel.is_set()) and run["status"] == "open":
                        direct.end(root, room, "interrupted")
                        cancel.set()
                    if run["status"] not in ("open", "closed"):
                        cancel.set()
            finally:
                cancel.set()
        run = direct.report(root, room)
        reason = run["status"]
        if reason == "closed":
            if len({m["from"] for m in run["messages"]}) < 2:
                reason = "no_discussion"
            elif errors or set(results) != set(policies):
                reason = "incomplete_results"
        return {
            "event": "end",
            "reason": reason,
            "finished_by": run["finished_by"],
            "receipts": [m["receipts"] for m in run["messages"]],
            "errors": errors,
            "results": results if reason == "closed" else {},
        }
    finally:
        direct.end(root, room)


def main(args, client):
    if os.environ.get("AGENT_PEER_LINK"):
        raise direct.Stop("nested_discussion")

    def emit(event):
        print(json.dumps(event, ensure_ascii=False), flush=True)

    topic = sys.stdin.read(2001)
    if args.mode == "select":
        from . import selection

        if args.improve:
            raise direct.Stop("invalid_mode")
        end = selection.select(direct.ROOT, args.names, topic, client, emit)
    else:
        end = discuss(
            direct.ROOT, args.names, topic, client, emit, improve=args.improve
        )
    emit(end)
    return 0 if end["reason"] == "closed" else 2
