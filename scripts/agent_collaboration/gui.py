"""Local owner console for bounded, explicitly started Codex/Gemini work."""

import contextlib
import fcntl
import hmac
import http.client
import json
import re
import secrets
import shutil
import signal
import threading
import time
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from . import browser_auth, connect, direct, personas

SIDES = tuple(direct.OTHER)
HOST = "127.0.0.1"
PORT = 8765
KEEP = personas.KEEP
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/browser-auth.mjs": ("browser-auth.mjs", "text/javascript"),
    "/agents.mjs": ("agents.mjs", "text/javascript"),
    "/markdown.mjs": ("markdown.mjs", "text/javascript"),
    "/vendor/marked.mjs": ("vendor/marked.mjs", "text/javascript"),
    "/vendor/marked.LICENSE.txt": ("vendor/marked.LICENSE.txt", "text/plain"),
}


def topic_title(topic):
    return " ".join(topic.split())[:54]


def swarm_assignment(data):
    if (
        set(data) != {"kind", "topic", "members", "keep"}
        or type(data["keep"]) is not bool
    ):
        raise direct.Stop("invalid_assignment")
    topic = direct.clean(data["topic"], 2000)
    members = data["members"]
    if (
        not topic
        or not isinstance(members, list)
        or not 2 <= len(members) <= direct.LIMIT // 2
    ):
        raise direct.Stop("invalid_members")
    policies, roster = {}, {}
    for number, value in enumerate(members, 1):
        if (
            not isinstance(value, dict)
            or set(value) != {"provider", "role", "mode", "start"}
            or value["provider"] not in SIDES
            or value["mode"] not in ("auto", "review")
            or type(value["start"]) is not bool
        ):
            raise direct.Stop("invalid_members")
        role = direct.clean(value["role"], 40)
        if not role or "\n" in role or role in roster.values():
            raise direct.Stop("invalid_roles")
        side = f"p{number}"
        roster[side] = role
        policies[side] = {**value, "role": role}
    if not any(p["start"] for p in policies.values()):
        raise direct.Stop("no_initiator")
    return {
        "kind": "swarm",
        "title": topic_title(topic),
        "jobs": {
            side: {"self_id": side, "topic": topic, "roster": roster} for side in roster
        },
        "policies": policies,
        "results": {},
        "errors": {},
        "finished": None,
    }


def profile_assignment(group, topic, keep):
    info = swarm_assignment(
        {
            "kind": "swarm",
            "topic": topic,
            "members": [
                {
                    "role": a["name"],
                    "provider": a["provider"],
                    "start": a["start"],
                    "mode": a["mode"],
                }
                for a in group
            ],
            "keep": keep,
        }
    )
    refs = [personas.reference(a) for a in group]
    info["agents"] = refs
    extra = {}
    for side, agent in zip(info["policies"], group, strict=True):
        info["policies"][side].update(
            color=agent["color"], specialty=agent["specialty"]
        )
        extra[side] = {"agent": personas.identity(agent)}
        for job in info["jobs"].values():
            job["roster"][side] = agent["name"] + " · " + agent["specialty"]
    return info, extra


def assignment(data):
    """Only persist projected inputs. The title is for the owner alone."""
    if isinstance(data, dict) and data.get("kind") == "swarm":
        return swarm_assignment(data)
    if not isinstance(data, dict) or set(data) != {"title", "keep", *SIDES}:
        raise direct.Stop("invalid_assignment")
    title = direct.clean(data["title"], 80)
    if not title or "\n" in title or type(data["keep"]) is not bool:
        raise direct.Stop("invalid_assignment")
    policies = {}
    for side in SIDES:
        values = data[side]
        if (
            not isinstance(values, dict)
            or set(values) != {"brief", "facts", "mode", "start", "share", "accept"}
            or values["mode"] not in ("auto", "review")
            or any(
                type(values[key]) is not bool for key in ("start", "share", "accept")
            )
            or not isinstance(values["brief"], str)
            or not isinstance(values["facts"], str)
        ):
            raise direct.Stop("invalid_assignment")
        policies[side] = {
            key: values[key] for key in ("mode", "start", "share", "accept")
        }
    jobs = {}
    for side, peer in direct.OTHER.items():
        jobs[side] = connect.project(
            data[side],
            connect.KEYS if policies[side]["share"] else ("brief",),
            connect.KEYS if policies[peer]["accept"] else ("brief",),
        )
    return {
        "title": title,
        "jobs": jobs,
        "policies": policies,
        "results": {},
        "errors": {},
        "finished": None,
    }


@dataclass
class Running:
    room: str
    cancel: threading.Event
    threads: list[threading.Thread]
    remaining: set[str]


class Studio:
    """One running discussion per console, one owner, no external room discovery."""

    def __init__(self, root, client=connect.run_client):
        self.root, self.client = root, client
        direct.files(root)
        self.index = root / "studio"
        direct.files(self.index)
        self.guard = threading.RLock()
        self.book = personas.AgentBook(root)
        self.chat = self.chat_error = None
        self.active = None
        self.closing = False
        self.ids = {
            p.name for p in self.index.iterdir() if re.fullmatch("[a-f0-9]{24}", p.name)
        }
        self.clients = {
            "codex": bool(shutil.which("codex")),
            "gemini": bool(shutil.which("agy")),
        }
        self.sweep()

    def _discard(self, room):
        if self._running(room):
            self.active.cancel.set()
        self.ids.discard(room)
        (self.index / room).unlink(missing_ok=True)

    def sweep(self):
        with self.guard:
            self.book.expire()
            for room in list(self.ids):
                if not (self.root / (room + ".json")).is_file():
                    self._discard(room)
                    continue
                with direct.locked(self.root, room) as state:
                    if "studio" not in state:
                        self._discard(room)
                    elif not state["studio"]["finished"] and not self._running(room):
                        # An interrupted server must not replay a billable job on restart.
                        direct.close(state, "interrupted")
                        state["studio"]["finished"] = int(time.time())

    def _running(self, room):
        return self.active is not None and self.active.room == room

    def agent_action(self, action, data):
        with self.guard:
            if action == "stop-chat":
                if not self.chat or data != {"request": self.chat["request"]}:
                    raise direct.Stop("stale_chat")
                self.active.cancel.set()
                return {"ok": True}
            if self.active or self.closing:
                raise direct.Stop("busy")
            if action == "save-agent":
                return self.book.save(data)
            if action in ("reset-chat", "remove-agent"):
                answer = self.book.forget(data, delete=action == "remove-agent")
                self.chat_error = None
                return answer
            if (
                action != "chat"
                or set(data) != {"ref", "cursor", "message", "keep"}
                or type(data["keep"]) is not bool
            ):
                raise direct.Stop("invalid_action")
            agent = self.book.checked_chat(data)
            message = direct.clean(data["message"], 2000)
            if not message:
                raise direct.Stop("invalid_text")
            if not self.clients[agent["provider"]]:
                raise direct.Stop("missing_client")
            job = {
                "agent": personas.identity(agent),
                "message": message,
                "history": personas.context(agent["turns"]),
            }
            cancel = threading.Event()
            key = agent["id"]
            thread = threading.Thread(
                target=self._chat_work,
                args=(key, agent["provider"], job, data["keep"], cancel),
            )
            self.chat = {"agent": key, "message": message, "request": direct.uid()}
            self.chat_error = None
            self.active = Running("chat:" + key, cancel, [thread], {key})
            thread.start()
            return {"agent": key}

    def _chat_work(self, key, provider, job, keep, cancel):
        notices = []
        error = None
        try:
            reply = self.client(provider, job, None, cancel=cancel, notices=notices)
            if not reply:
                error = "invalid_result"
        except direct.Stop as exc:
            error = str(exc)
        except Exception:  # noqa: BLE001 -- don't return private input or CLI errors
            error = "client_failed"
        with self.guard:
            try:
                if cancel.is_set():
                    error = "cancelled"
                elif not error:
                    self.book.append(key, job["message"], reply, keep, notices)
            except OSError:
                error = "storage"
            finally:
                if error:
                    self.chat_error = {"agent": key, "error": error}
                self.chat = self.active = None

    def _agent_group(self, data):
        if set(data) != {"kind", "members", "topic", "keep", "previous"}:
            raise direct.Stop("invalid_assignment")
        group = self.book.invite(data["members"])
        info, extra = profile_assignment(group, data["topic"], data["keep"])
        parent = data["previous"]
        if parent is not None:
            if not isinstance(parent, str) or parent not in self.ids:
                raise direct.Stop("invalid_parent")
            with direct.locked(self.root, parent) as state:
                old = state.get("studio", {})
                if (
                    state["status"] != "closed"
                    or not old.get("finished")
                    or old.get("selection")
                    or old.get("agents") != info["agents"]
                ):
                    raise direct.Stop("invalid_parent")
                # Never pass pending drafts, private summaries or prior model inputs.
                previous = {
                    "topic": old["jobs"]["p1"]["topic"],
                    "posts": [
                        {"from": m["from"], "text": m["text"]}
                        for m in state["messages"]
                        if m["received"]
                    ],
                }
                for fields in extra.values():
                    fields["previous"] = previous
                info["previous"] = parent
        return info, extra

    def start(self, data):
        with self.guard:
            if self.active or self.closing:
                raise direct.Stop("busy")
            select = isinstance(data, dict) and data.get("mode") == "select"
            if select:
                if (
                    data.get("kind") not in ("agents", "swarm")
                    or data.get("previous") is not None
                ):
                    raise direct.Stop("invalid_assignment")
                data = {k: v for k, v in data.items() if k != "mode"}
            if isinstance(data, dict) and data.get("kind") == "agents":
                info, extra = self._agent_group(data)
            else:
                info, extra = assignment(data), {}
            policies = info["policies"]
            if select:
                if len(policies) < 3:
                    raise direct.Stop("selection_minimum")
                if any(
                    p["mode"] != "auto" or not p["start"] for p in policies.values()
                ):
                    raise direct.Stop("review_required")
                info["selection"] = {"phase": "start", "ready": []}
            providers = {side: p.get("provider", side) for side, p in policies.items()}
            if not all(self.clients[provider] for provider in providers.values()):
                raise direct.Stop("missing_client")
            room, links = direct.create(
                self.root,
                {s: policies[s]["mode"] for s in policies},
                {s: policies[s]["start"] for s in policies},
                providers=providers if info.get("kind") == "swarm" else None,
            )
            with direct.locked(self.root, room) as state:
                info["retain_until"] = state["created"] + (
                    KEEP if data["keep"] else direct.TTL
                )
                state["studio"] = info
                if select:
                    # No MCP capability is issued for private review clients.
                    state["codes"] = {}
            (self.index / room).touch(mode=0o600, exist_ok=False)
            self.ids.add(room)
            cancel = threading.Event()
            threads = [
                threading.Thread(
                    target=self._work,
                    args=(
                        room,
                        side,
                        {**info["jobs"][side], **extra.get(side, {})},
                        policies[side],
                        links[side],
                        cancel,
                    ),
                    name="peer-" + side,
                )
                for side in policies
            ]
            if select:
                threads = [
                    threading.Thread(target=self._selection, args=(room, info, cancel))
                ]
            self.active = Running(room, cancel, threads, set(policies))
            for thread in threads:
                thread.start()
            return {"room": room}

    def _selection(self, room, info, cancel):
        from . import selection

        failed = "p1"
        result = error = None

        def emit(event):
            nonlocal failed
            with self.guard, direct.locked(self.root, room) as state:
                if "studio" not in state or (
                    cancel.is_set() and event["event"] != "failed"
                ):
                    raise direct.Stop("cancelled")
                progress = state["studio"]["selection"]
                if event["event"] == "phase":
                    progress.update(phase=event["phase"], ready=[])
                elif event["event"] == "ready":
                    progress["ready"].append(event["side"])
                elif event["event"] == "failed":
                    failed = event["side"]
                elif event["event"] == "tally":
                    progress["counts"] = event["counts"]

        try:
            roles = [p["role"] for p in info["policies"].values()]
            topic = info["jobs"]["p1"]["topic"]
            if "agents" in info:
                result = selection.select(
                    self.root,
                    roles,
                    topic,
                    self.client,
                    emit,
                    expected=info["agents"],
                    cancel=cancel,
                )
            else:
                group = [
                    dict(p, name=p["role"], specialty=p["role"], persona="")
                    for p in info["policies"].values()
                ]
                result = selection.conduct(
                    group, topic, self.client, emit, cancel, lambda: None
                )
        except direct.Stop as exc:
            error = str(exc)
        except Exception:
            error = "client_failed"
        finally:
            with self.guard:
                self.active = None
                if room in self.ids:
                    with direct.locked(self.root, room) as state:
                        saved = state.get("studio")
                        if saved:
                            saved["finished"] = int(time.time())
                            if result is None or cancel.is_set():
                                saved["errors"][failed] = error or "cancelled"
                                direct.close(state, "interrupted")
                            else:
                                saved["selection"]["result"] = result
                                direct.close(state, "closed")

    def _work(self, room, side, job, policy, link, cancel):
        error = None
        notices = []
        try:
            result = self.client(
                policy.get("provider", side),
                job,
                link,
                cancel=cancel,
                reply_only=not policy["start"],
                review=policy["mode"] == "review",
                notices=notices,
            )
        except direct.Stop as exc:
            error = str(exc)
        except Exception:  # noqa: BLE001 -- native exceptions can include private inputs
            error = "client_failed"
        with self.guard:
            left = self.active.remaining
            left.discard(side)
            try:
                with direct.locked(self.root, room) as state:
                    info = state.get("studio")
                    if not info:
                        cancel.set()
                        return
                    if not cancel.is_set():
                        if not error and not state["checks"][side]:
                            error = "no_exchange"
                        if not error and not result:
                            error = "invalid_result"
                        if (
                            not error
                            and "providers" in state
                            and state["status"] == "open"
                        ):
                            error = "early_exit"
                        if error:
                            info["errors"][side] = error
                            # Once all receipts are in, each private summary is independent.
                            if state["status"] != "closed":
                                if state["status"] == "open":
                                    direct.close(state, "interrupted")
                                cancel.set()
                        else:
                            info["results"][side] = result
                            if notices:
                                info.setdefault("recovered", {})[side] = notices
                    if not left:
                        info["finished"] = int(time.time())
                        if (
                            state["status"] == "closed"
                            and "providers" in state
                            and len({m["from"] for m in state["messages"]}) < 2
                        ):
                            info["errors"]["p1"] = "no_discussion"
                        if state["status"] == "open" or (
                            state["status"] == "closed" and info["errors"]
                        ):
                            direct.close(state, "interrupted")
            finally:
                if not left:
                    self.active = None

    def change(self, action, data):
        room = data.get("room")
        with self.guard:
            if not isinstance(room, str) or room not in self.ids:
                raise direct.Stop("not_found")
            if action == "remove":
                direct.end(self.root, room)
                self._discard(room)
            elif action in ("approve", "decline"):
                side, ticket = data.get("side"), data.get("ticket")
                if (
                    not self._running(room)
                    or not isinstance(side, str)
                    or not isinstance(ticket, str)
                ):
                    raise direct.Stop("stale_review")
                direct.review(self.root, room, side, ticket, action == "approve")
                if action == "decline":
                    self.active.cancel.set()
            else:
                raise direct.Stop("invalid_action")
            return {"ok": True}

    def snapshot(self):
        with self.guard:
            rooms = []
            for room in list(self.ids):
                with direct.locked(self.root, room) as state:
                    info = state.get("studio")
                    if not info:
                        self._discard(room)
                        continue
                    rooms.append(
                        {
                            "id": room,
                            **info,
                            **{
                                k: state[k]
                                for k in (
                                    "status",
                                    "created",
                                    "until",
                                    "checks",
                                    "idle",
                                    "pending",
                                )
                            },
                            "messages": [
                                {
                                    k: m[k]
                                    for k in (
                                        "from",
                                        "text",
                                        "sent",
                                        "received",
                                        "receipts",
                                    )
                                    if k in m
                                }
                                for m in state["messages"]
                            ],
                        }
                    )
            return {
                "rooms": sorted(rooms, key=lambda r: r["created"], reverse=True),
                "active": self.active.room if self.active else None,
                "clients": self.clients,
                "agents": self.book.snapshot(),
                "chat": self.chat,
                "chat_error": self.chat_error,
            }

    def stop(self):
        with self.guard:
            self.closing = True
            active = self.active
            if active:
                if active.room in self.ids:
                    self.change("remove", {"room": active.room})
                active.cancel.set()
        if active:
            for thread in active.threads:
                thread.join(3)


class OwnerHandler(BaseHTTPRequestHandler):
    server_version = "AgentPeer"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def valid_host(self):
        return self.headers.get_all("Host") == [self.server.address]

    def respond(self, status, data, mime="application/json"):
        body = (
            data
            if isinstance(data, bytes)
            else json.dumps(data, ensure_ascii=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'none'; base-uri 'none'; form-action 'none'; "
            "object-src 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.valid_host():
            self.respond(403, {"error": "host"})
        elif self.path in self.server.assets:
            content, mime = self.server.assets[self.path]
            self.respond(200, content, mime)
        else:
            self.respond(404, {"error": "not_found"})

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        browser = self.server.browser
        is_browser = self.path.startswith("/browser/")
        if (
            not self.valid_host()
            or self.headers.get_all("Origin") != ["http://" + self.server.address]
            or self.headers.get_content_type() != "application/json"
            or len(self.headers.get_all("Authorization", [])) > 1
            or not auth.isascii()
            or not (
                is_browser
                or hmac.compare_digest(auth, "Bearer " + self.server.secret)
                or browser.accepts(auth)
            )
        ):
            self.respond(403, {"error": "forbidden"})
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= (1024 if is_browser else 65536) or self.headers.get(
                "Transfer-Encoding"
            ):
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise TypeError
            studio = self.server.studio
            if is_browser:
                result = browser.handle(self.path, data, auth)
                if result is None:
                    self.respond(403, {"error": "forbidden"})
                    return
            elif self.path == "/api/state":
                result = studio.snapshot()
            elif self.path == "/api/start":
                result = studio.start(data)
            elif self.path in (
                "/api/save-agent",
                "/api/remove-agent",
                "/api/stop-chat",
                "/api/reset-chat",
                "/api/chat",
            ):
                result = studio.agent_action(self.path[5:], data)
            elif self.path in ("/api/approve", "/api/decline", "/api/remove"):
                result = studio.change(self.path[5:], data)
            elif self.path == "/api/stop":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                result = {"ok": True}
            else:
                self.respond(404, {"error": "not_found"})
                return
        except direct.Stop as exc:
            self.respond(409, {"error": str(exc)})
        except (ValueError, TypeError, KeyError, RecursionError):
            self.respond(400, {"error": "bad_input"})
        except OSError:
            self.respond(500, {"error": "storage"})
        else:
            self.respond(200, result)


class OwnerServer(ThreadingHTTPServer):
    def __init__(self, studio, port=0):
        self.studio = studio
        self.secret = secrets.token_urlsafe(32)
        assets = files(__package__).joinpath("web")
        self.assets = {
            path: (assets.joinpath(name).read_bytes(), mime)
            for path, (name, mime) in ASSETS.items()
        }
        self.next_sweep = time.monotonic() + 60
        super().__init__((HOST, port), OwnerHandler)
        self.address = f"{HOST}:{self.server_port}"
        self.browser = browser_auth.BrowserAuth(studio.root, "http://" + self.address)

    def service_actions(self):
        if time.monotonic() >= self.next_sweep:
            self.studio.sweep()
            self.next_sweep = time.monotonic() + 60

    def handle_error(self, request, client_address):
        # Do not log exception details, secrets, or model data.
        pass


def open_console(port, secret):
    # Fragments are not part of the HTTP request. The page drops it on load.
    return webbrowser.open(f"http://{HOST}:{port}/#{secret}")


def existing(path, args):
    if not path.is_file() or path.is_symlink():
        raise direct.Stop("console_starting")
    record = json.loads(path.read_text())
    port, key = record["port"], record["key"]
    address = f"http://{HOST}:{port}"
    remember = getattr(args, "remember_browser", None)
    forget = getattr(args, "forget_browser", False)
    if args.stop or remember is not None or forget:
        action, data = "/api/stop", {}
        if not args.stop:
            if "control" not in record:
                raise direct.Stop("restart_console_for_browser_registration")
            key = record["control"]
            if forget:
                action = "/browser/forget"
            else:
                if not re.fullmatch("[0-9a-f]{16}", remember):
                    raise direct.Stop("invalid_browser_id")
                action, data = "/browser/remember", {"id": remember}
        with contextlib.closing(
            http.client.HTTPConnection(HOST, port, timeout=3)
        ) as conn:
            conn.request(
                "POST",
                action,
                json.dumps(data),
                {
                    "Origin": address,
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                },
            )
            if conn.getresponse().status != 200:
                raise direct.Stop(
                    "stop_failed" if args.stop else "browser_request_failed"
                )
        if not args.stop:
            print("Browser forgotten" if forget else "Browser registered")
            return
    elif not args.no_open:
        open_console(port, key)
    print(address + "/")


def launch(args):
    root = direct.ROOT
    direct.files(root)
    config = root / "console.session"
    with (root / "console.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return existing(config, args)
        if args.stop:
            print("Console is not running")
            return
        if args.forget_browser:
            browser_auth.forget(root)
            print("Browser forgotten")
            return
        if args.remember_browser is not None:
            raise direct.Stop("console_not_running")
        config.unlink(missing_ok=True)
        studio = Studio(root)
        try:
            server = OwnerServer(studio, PORT)
        except OSError:
            server = OwnerServer(studio)
        with server:
            with config.open("x") as fp:
                json.dump(
                    {
                        "port": server.server_port,
                        "key": server.secret,
                        "control": server.browser.control,
                    },
                    fp,
                )
            print(f"http://{server.address}/", flush=True)
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                if not args.no_open:
                    open_console(server.server_port, server.secret)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                studio.stop()
                config.unlink(missing_ok=True)
