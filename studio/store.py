from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from studio.ops import InvalidOpError, apply_op
from studio.scene import Scene

NUM_SLOTS = 4


class SceneStore:
    """Up to NUM_SLOTS named scene slots with two separate pointers.

    `_active` is the persisted fallback slot (`slots.json.active`); `_selected`
    is the process-wide editor slot whose draft is `self.scene`. Selection
    starts on the fallback at process start and never writes to disk.

    Slot scenes live in `slots.json` beside the legacy `scene.json` path main
    has always passed in: `{"active": 1, "slots": [<scene dict>|null, ...]}`.
    A pre-slots install's `scene.json` migrates into slot 1 on first load and
    is never rewritten or deleted; once `slots.json` exists it supersedes it.
    An unsaved slot holds None; selecting one works on `Scene.default()` until
    something is saved into it.
    """

    def __init__(self, path: Path, schedule=None):
        self.path = Path(path)
        self.slots_path = self.path.parent / "slots.json"
        self._slots: list[Scene | None] = [None] * NUM_SLOTS
        self._active = 1
        # Monotonic composition revision (Open canvas). It is deliberately
        # separate from `slot_revision`'s content fingerprint: A -> B -> A
        # must still reject a client holding the old A revision. Older
        # slots.json files have no key and start at 0.
        self._revision = 0
        self._load_slots()
        self._selected = self._active
        self.scene: Scene = self._slot_scene(self._selected)
        self._saved_scene: Scene = self.scene

    def _load_slots(self) -> None:
        if self.slots_path.exists():
            data = json.loads(self.slots_path.read_text())
            stored = data.get("slots", [])
            padded = list(stored)[:NUM_SLOTS] + [None] * (NUM_SLOTS - len(stored))
            self._slots = [
                Scene.from_dict(scene) if scene is not None else None for scene in padded
            ]
            active = data.get("active")
            if isinstance(active, int) and 1 <= active <= NUM_SLOTS:
                self._active = active
            revision = data.get("revision")
            if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
                self._revision = revision
        elif self.path.exists():
            self._slots[0] = Scene.from_json(self.path.read_text())
            self._active = 1

    def _slot_scene(self, slot: int) -> Scene:
        stored = self._slots[slot - 1]
        return stored if stored is not None else Scene.default()

    @staticmethod
    def _slot_index(slot: object) -> int:
        if isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= NUM_SLOTS:
            raise InvalidOpError(f"scene slot must be 1-{NUM_SLOTS}, got {slot!r}")
        return slot

    @property
    def revision(self) -> int:
        """The authoritative monotonic composition revision."""
        return self._revision

    def _advance_revision(self) -> None:
        """Advance the in-memory revision without writing. Legacy draft ops
        advance immediately; a later Save persists the value."""
        self._revision += 1

    def apply(self, op: dict) -> Scene:
        self.scene = apply_op(self.scene, op)
        self._advance_revision()
        return self.scene

    @property
    def dirty(self) -> bool:
        return self.scene != self._saved_scene

    @property
    def active_slot(self) -> int:
        """The persisted fallback slot."""
        return self._active

    @property
    def selected_slot(self) -> int:
        """The slot the editor is working on."""
        return self._selected

    def fallback_scene(self) -> Scene:
        """The saved scene of the fallback slot, never a draft."""
        if self._selected == self._active:
            return self._saved_scene
        return self._slot_scene(self._active)

    def slots_scene(self, slot: int) -> Scene:
        """The saved scene of any slot; an unsaved slot reads as the default."""
        return self._slot_scene(self._slot_index(slot))

    def scene_slots_payload(self) -> dict:
        # Only the shape needed by the Console thumbnails crosses the wire.
        # Slot contents and widget settings remain server-side.
        def shape(slot: Scene | None) -> str | None:
            if slot is None:
                return None
            if slot.layout != "split":
                return slot.layout
            left, right = (region is not None for region in slot.regions)
            if left and right:
                return "split"
            if left:
                return "left"
            if right:
                return "right"
            return "empty"

        return {
            "active": self._active,
            "selected": self._selected,
            "saved": [slot is not None for slot in self._slots],
            "shapes": [shape(slot) for slot in self._slots],
        }

    def slot_revision(self, slot: int) -> str | None:
        """Content fingerprint of the saved scene in `slot`; `None` if the
        slot has never been saved. Derived only from the persisted scene
        (S01B thumbnails): an unsaved draft edit or selection never changes
        it, and saving identical content back keeps the same fingerprint."""
        scene = self._slots[self._slot_index(slot) - 1]
        if scene is None:
            return None
        return hashlib.sha256(
            json.dumps(scene.to_dict(), sort_keys=True).encode()
        ).hexdigest()[:16]

    def _persist_slots(
        self,
        slots: list[Scene | None],
        active: int,
        revision: int,
    ) -> None:
        """Atomically replace slots.json: write a sibling temp file, flush it,
        then rename it over the target. On any failure the caller's in-memory
        state has not been touched and the old file is still complete."""
        self.slots_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active": active,
            "slots": [scene.to_dict() if scene is not None else None for scene in slots],
            "revision": revision,
        }
        tmp = self.slots_path.with_name(
            f"{self.slots_path.name}.tmp-{os.getpid()}"
        )
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.slots_path)
            try:
                dir_fd = os.open(self.slots_path.parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def save_now(self) -> None:
        slots = list(self._slots)
        slots[self._selected - 1] = self.scene
        self._persist_slots(slots, self._active, self._revision)
        self._slots = slots
        self._saved_scene = self.scene

    def save_to_slot(self, slot: int) -> None:
        """Persist the current working scene into a slot.

        Saving into a slot other than the selected one leaves the selected
        draft pending: the save is a copy, not a switch.
        """
        index = self._slot_index(slot)
        slots = list(self._slots)
        slots[index - 1] = self.scene
        revision = self._revision + 1
        self._persist_slots(slots, self._active, revision)
        self._slots = slots
        self._revision = revision
        if index == self._selected:
            self._saved_scene = self.scene

    def select_slot(self, slot: int) -> None:
        """Editor-only selection: no fallback change and no write."""
        index = self._slot_index(slot)
        if index == self._selected:
            return
        if self.dirty:
            raise InvalidOpError(
                f"slot {self._selected} has an unsaved draft; save or discard it before switching"
            )
        self._selected = index
        self.scene = self._slot_scene(index)
        self._saved_scene = self.scene
        self._advance_revision()

    def set_fallback(self, slot: int) -> None:
        """Persist the fallback slot; the editor selection and draft stay."""
        index = self._slot_index(slot)
        if index == self._active:
            return
        self._persist_slots(self._slots, index, self._revision)
        self._active = index

    def switch_slot(self, slot: int) -> None:
        """Legacy: select and set the fallback together (until S05)."""
        index = self._slot_index(slot)
        if index == self._selected and index == self._active:
            return
        self.select_slot(index)
        self._persist_slots(self._slots, index, self._revision)
        self._active = index

    def discard(self) -> Scene:
        self.scene = self._saved_scene
        self._advance_revision()
        return self.scene

    # --- Open canvas normal transactions ---------------------------------

    def replace_saved_scene(self, slot: int, scene: Scene, *, selected_slot: int, active_slot: int) -> int:
        """Save an edit and its output selection in one atomic transaction."""
        index = self._slot_index(slot)
        selected = self._slot_index(selected_slot)
        active = self._slot_index(active_slot)
        slots = list(self._slots)
        slots[index - 1] = scene
        revision = self._revision + 1
        self._persist_slots(slots, active, revision)
        self._slots = slots
        self._restore_selection(selected, active, revision)
        return revision

    def activate_slot(self, slot: int, *, active_slot: int) -> int:
        """Select a saved scene and persist the supplied display fallback."""
        index = self._slot_index(slot)
        active = self._slot_index(active_slot)
        revision = self._revision + 1
        self._persist_slots(self._slots, active, revision)
        self._restore_selection(index, active, revision)
        return revision

    def _restore_selection(self, slot: int, active: int, revision: int) -> None:
        self._active = active
        self._selected = slot
        self._revision = revision
        self.scene = self._slot_scene(slot)
        self._saved_scene = self.scene
