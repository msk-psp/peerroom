"""Owner-only profiles. Accessed under the console's lock, never through MCP."""

import copy
import json
import os
import tempfile
import time
import unicodedata

from . import direct

KEEP = 7 * 24 * 3600
COLORS = ("iris", "sea", "apricot", "berry", "sky", "moss")
FIELDS = {
    "name",
    "specialty",
    "persona",
    "provider",
    "color",
    "mode",
    "start",
    "contacts",
}


def identity(agent):
    """Only this participant's model gets the private persona."""
    return {key: agent[key] for key in ("name", "specialty", "persona")}


def reference(agent):
    return {"id": agent["id"], "revision": agent["revision"]}


def context(turns):
    chosen = []
    remaining = 12000
    for turn in reversed(turns[-8:]):
        remaining -= len(turn["user"]) + len(turn["reply"])
        if remaining < 0:
            break
        chosen.append({"user": turn["user"], "reply": turn["reply"]})
    return chosen[::-1]


def unique_key(name):
    return unicodedata.normalize("NFKC", name).casefold()


class AgentBook:
    def __init__(self, root):
        self.path = root / "personas.json"
        if self.path.is_symlink():
            raise direct.Stop("invalid_directory")
        self.items = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.expire()

    def _commit(self, items, *, roster=False):
        # The console holds an exclusive lock on its root for its lifetime.
        with tempfile.NamedTemporaryFile(
            mode="w", dir=self.path.parent, delete=False
        ) as tmp:
            try:
                json.dump(items, tmp, ensure_ascii=False)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, self.path)
            finally:
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
        self.items = items
        if roster and self.path.parent == direct.ROOT:
            from . import journal

            journal.sync_agents(self.path.parent, items.values())

    def expire(self):
        now = time.time()
        items = {}
        for key, agent in self.items.items():
            turns = [turn for turn in agent["turns"] if turn["until"] > now]
            if len(turns) != len(agent["turns"]):
                items[key] = {**agent, "turns": turns, "cursor": direct.uid()}
        if items:
            self._commit(self.items | items)

    def snapshot(self):
        self.expire()
        return copy.deepcopy(list(self.items.values()))

    def resolve(self, ref):
        if (
            not isinstance(ref, dict)
            or set(ref) != {"id", "revision"}
            or not isinstance(ref["id"], str)
        ):
            raise direct.Stop("invalid_agent")
        agent = self.items.get(ref["id"])
        if not agent or ref != reference(agent):
            raise direct.Stop("stale_agent")
        return agent

    def save(self, data):
        if set(data) != {"ref", "profile"} or not isinstance(data["profile"], dict):
            raise direct.Stop("invalid_agent")
        profile = data["profile"]
        old = self.resolve(data["ref"]) if data["ref"] is not None else None
        if (
            set(profile) != FIELDS
            or profile["provider"] not in tuple(direct.OTHER)
            or (old and profile["provider"] != old["provider"])
            or profile["color"] not in COLORS
            or profile["mode"] not in ("auto", "review", "off")
            or type(profile["start"]) is not bool
        ):
            raise direct.Stop("invalid_agent")
        key = old["id"] if old else direct.uid()
        contacts = profile["contacts"]
        if contacts is not None and (
            not isinstance(contacts, list)
            or any(
                not isinstance(c, str) or c == key or c not in self.items
                for c in contacts
            )
            or len(set(contacts)) != len(contacts)
        ):
            raise direct.Stop("invalid_contacts")
        clean = copy.deepcopy(profile)
        for field, limit in (("name", 24), ("specialty", 40), ("persona", 2000)):
            value = direct.clean(profile[field], limit)
            if not value or (field != "persona" and ("\n" in value or "\t" in value)):
                raise direct.Stop("invalid_agent")
            clean[field] = value
        if any(
            k != key and unique_key(a["name"]) == unique_key(clean["name"])
            for k, a in self.items.items()
        ):
            raise direct.Stop("duplicate_agent")
        agent = {
            **clean,
            "id": key,
            "revision": direct.uid(),
            "cursor": old["cursor"] if old else direct.uid(),
            "turns": old["turns"] if old else [],
        }
        self._commit(self.items | {key: agent}, roster=True)
        return {"agent": key}

    def checked_chat(self, data):
        self.expire()
        agent = self.resolve(data["ref"])
        if data["cursor"] != agent["cursor"]:
            raise direct.Stop("stale_chat")
        return agent

    def forget(self, data, *, delete):
        if set(data) != {"ref", "cursor"}:
            raise direct.Stop("invalid_agent")
        agent = self.checked_chat(data)
        key = agent["id"]
        items = dict(self.items)
        if delete:
            del items[key]
            for other, peer in items.items():
                if key in (peer["contacts"] or []):
                    contacts = [i for i in peer["contacts"] if i != key]
                    items[other] = {
                        **peer,
                        "contacts": contacts,
                        "revision": direct.uid(),
                    }
        else:
            items[key] = {**agent, "turns": [], "cursor": direct.uid()}
        self._commit(items, roster=delete)
        return {"ok": True}

    def append(self, key, message, reply, keep, notices):
        agent = self.items[key]
        now = int(time.time())
        turn = {
            "user": message,
            "reply": reply,
            "at": now,
            "until": now + (KEEP if keep else direct.TTL),
            "notices": notices,
        }
        turns = [t for t in agent["turns"] if t["until"] > now]
        self._commit(
            self.items
            | {key: {**agent, "turns": turns[-19:] + [turn], "cursor": direct.uid()}}
        )

    def invite(self, refs):
        if not isinstance(refs, list) or not 2 <= len(refs) <= direct.LIMIT // 2:
            raise direct.Stop("invalid_members")
        group = [self.resolve(ref) for ref in refs]
        ids = {a["id"] for a in group}
        if len(ids) != len(group):
            raise direct.Stop("invalid_members")
        for agent in group:
            peers = ids - {agent["id"]}
            if agent["mode"] == "off" or (
                agent["contacts"] is not None and not peers.issubset(agent["contacts"])
            ):
                raise direct.Stop("invalid_contacts")
        return group
