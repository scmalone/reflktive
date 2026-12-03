"""Open canvas normal-workspace transactions.

The normal workspace has no draft Save/Show step: one validated composition
change is persisted atomically and recorded in a bounded process history.
The selected scene is the display fallback for normal edits and Undo.

This module owns only the synchronous transaction and history logic. The
server owns the websocket boundary, the asyncio mutation lock, broadcasts and
render scheduling; `SceneStore` owns atomic slots.json persistence.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from studio.ops import InvalidOpError, apply_op
from studio.scene import Scene
from studio.store import NUM_SLOTS

HISTORY_LIMIT = 20
OP_CACHE_LIMIT = 200
MAX_ID_CHARS = 128


class NormalConflict(InvalidOpError):
    """A normal commit refused without mutating anything."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class HistoryEntry:
    kind: str
    slot: int
    before: Scene
    after: Scene
    selected_before: int
    active_before: int
    selected_after: int
    epoch: int
    fallback_epoch: int
    merge_key: str | None
    revision_before: int
    revision_after: int


def _identity(payload: dict, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value or len(value) > MAX_ID_CHARS:
        raise InvalidOpError(f"{key} must be a non-empty string of at most {MAX_ID_CHARS} characters")
    return value


def _revision(payload: dict) -> int:
    value = payload.get("revision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidOpError("revision must be a non-negative integer")
    return value


class NormalEditor:
    """Serialized by the server's mutation lock; every public method is sync."""

    def __init__(self, store):
        self.store = store
        self.history: list[HistoryEntry] = []
        self.output_epoch = 0
        self._fallback_epoch = 0
        # Bounded idempotency cache: op id -> the reply that operation
        # produced. A retry returns that reply and applies nothing again.
        self._replies: OrderedDict[str, dict] = OrderedDict()

    # --- state for payloads -------------------------------------------------

    @property
    def can_undo(self) -> bool:
        return bool(self.history)

    def history_payload(self) -> dict:
        return {
            "canUndo": self.can_undo,
            "length": len(self.history),
            "limit": HISTORY_LIMIT,
        }

    def _remember(self, op_id: str, reply: dict) -> None:
        self._replies[op_id] = reply
        self._replies.move_to_end(op_id)
        while len(self._replies) > OP_CACHE_LIMIT:
            self._replies.popitem(last=False)

    def _cached(self, op_id: str) -> dict | None:
        reply = self._replies.get(op_id)
        if reply is None:
            return None
        self._replies.move_to_end(op_id)
        return {**reply, "duplicate": True}

    # --- output epochs ------------------------------------------------------

    def bump_epoch(self) -> int:
        """Start a fresh output-control epoch.

        Called for output-only actions (Resume, a legacy Show pin, video and
        alert takeovers). Edits on opposite sides of an output change stay separate in Undo.
        """
        self.output_epoch += 1
        return self.output_epoch

    def mark_advanced_fallback_change(self) -> None:
        self._fallback_epoch += 1
        self.bump_epoch()

    def clear_history(self) -> None:
        """Legacy Debug composition mutations invalidate normal Undo."""
        self.history.clear()

    # --- normal commit ------------------------------------------------------

    def commit(self, payload: dict) -> dict:
        op_id = _identity(payload, "opId")
        cached = self._cached(op_id)
        if cached is not None:
            return cached

        expected_revision = _revision(payload)
        slot = payload.get("slot")
        # Validates the slot and gives the base scene for the candidate.
        base = self.store.slots_scene(slot)

        if self.store.dirty:
            raise NormalConflict(
                "unsaved-debug-draft",
                "Another browser has an unsaved Advanced draft. Open Advanced to save or discard it before editing here.",
            )
        if expected_revision != self.store.revision:
            raise NormalConflict(
                "stale-revision",
                "This browser was working from an older composition. The current scene is shown; review it and try again.",
            )

        activate_slot = payload.get("activateSlot")
        op = payload.get("op")
        merge_key = payload.get("mergeKey")
        if merge_key is not None and (
            not isinstance(merge_key, str) or not merge_key or len(merge_key) > MAX_ID_CHARS
        ):
            raise InvalidOpError("mergeKey must be a non-empty string of at most 128 characters")

        selected_before = self.store.selected_slot
        active_before = self.store.active_slot
        revision_before = self.store.revision

        if activate_slot is not None:
            if op is not None:
                raise InvalidOpError("a commit carries either op or activateSlot, not both")
            if isinstance(activate_slot, bool) or not isinstance(activate_slot, int) or not 1 <= activate_slot <= NUM_SLOTS:
                raise InvalidOpError(
                    f"scene slot must be 1-{NUM_SLOTS}, got {activate_slot!r}"
                )
            before = self.store.slots_scene(selected_before)
            candidate = self.store.slots_scene(activate_slot)
            if activate_slot == selected_before == active_before:
                reply = self._reply(op_id, activate_slot, revision_before, noop=True)
                self._remember(op_id, reply)
                return reply
            revision_after = self.store.activate_slot(activate_slot, active_slot=activate_slot)
            kind = "activate"
            edited_slot = activate_slot
            selected_after = activate_slot
        else:
            if not isinstance(op, dict):
                raise InvalidOpError("op must be an object")
            candidate = apply_op(base, op)
            if candidate == base:
                reply = self._reply(op_id, slot, revision_before, noop=True)
                self._remember(op_id, reply)
                return reply
            revision_after = self.store.replace_saved_scene(slot, candidate, selected_slot=slot, active_slot=slot)
            kind = "edit"
            edited_slot = slot
            selected_after = slot

        entry = HistoryEntry(
            kind=kind,
            slot=edited_slot,
            before=before if activate_slot is not None else base,
            after=candidate,
            selected_before=selected_before,
            active_before=active_before,
            selected_after=selected_after,
            epoch=self.output_epoch,
            fallback_epoch=self._fallback_epoch,
            merge_key=merge_key,
            revision_before=revision_before,
            revision_after=revision_after,
        )
        self._record(entry)
        reply = self._reply(op_id, selected_after, revision_after)
        self._remember(op_id, reply)
        return reply

    def _record(self, entry: HistoryEntry) -> None:
        if (
            entry.merge_key
            and self.history
            and self.history[-1].merge_key == entry.merge_key
            and self.history[-1].slot == entry.slot
            and self.history[-1].kind == entry.kind
            and self.history[-1].epoch == entry.epoch
            and self.history[-1].selected_before == entry.selected_before
        ):
            # One field edit or drag is one Undo entry until blur/release.
            previous = self.history[-1]
            previous.after = entry.after
            previous.revision_after = entry.revision_after
            previous.selected_after = entry.selected_after
            return
        self.history.append(entry)
        if len(self.history) > HISTORY_LIMIT:
            del self.history[0]

    def _reply(self, op_id: str, slot: int, revision: int, *, noop: bool = False) -> dict:
        return {
            "op": "normalCommit",
            "opId": op_id,
            "slot": slot,
            "revision": revision,
            "noop": noop,
            "duplicate": False,
        }

    # --- normal undo --------------------------------------------------------

    def undo(self, payload: dict) -> dict:
        op_id = _identity(payload, "opId")
        cached = self._cached(op_id)
        if cached is not None:
            return cached
        expected_revision = _revision(payload)
        if self.store.dirty:
            raise NormalConflict(
                "unsaved-debug-draft",
                "Another browser has an unsaved Advanced draft. Open Advanced to save or discard it before undoing here.",
            )
        if expected_revision != self.store.revision:
            raise NormalConflict(
                "stale-revision",
                "This browser was working from an older composition. The current scene is shown; review it and try again.",
            )
        if not self.history:
            raise InvalidOpError("nothing to undo")

        entry = self.history[-1]
        # An explicit Advanced fallback change supersedes older fallback
        # history. Temporary output like video or a pin does not.
        active = (
            entry.active_before if entry.fallback_epoch == self._fallback_epoch
            else self.store.active_slot
        )
        if entry.kind == "activate":
            revision = self.store.activate_slot(entry.selected_before, active_slot=active)
        else:
            revision = self.store.replace_saved_scene(
                entry.slot,
                entry.before,
                selected_slot=entry.selected_before,
                active_slot=active,
            )

        self.history.pop()
        reply = {
            "op": "normalUndo",
            "opId": op_id,
            "slot": self.store.selected_slot,
            "revision": revision,
            "undone": entry.kind,
            "duplicate": False,
        }
        self._remember(op_id, reply)
        return reply
