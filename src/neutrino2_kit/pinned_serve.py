"""Run `fermion` with a prompt snapshot taken just before the newest user message.

Fermion keeps a snapshot of the system prompt and one of each whole prompt. A new question about
the same material matches neither when that material is in user messages, so all of it is read
again. This launcher runs under Fermion's own interpreter and adds one snapshot, at the last
message boundary, while the ordinary request is being read. No token is processed twice and the
model sees exactly the same prompt.

Only the snapshot bookkeeping of the runtime is wrapped. If the installed runtime does not look as
expected, Fermion starts unchanged and /health does not report "prompt_pins".
"""

import array
import hashlib
import os
import sys
import time
from pathlib import Path

MIN_PIN_TOKENS = 512  # Small excerpts can stay in RAM even below Fermion's disk spill threshold.
MIN_CONTINUATION_TOKENS = 1024
MAX_PINS = 256
# Large pins also go to disk, so that a restarted server need not read the same files again.
MIN_DISK_TOKENS = 4096
MAX_DISK_PINS = 4


EFFORT_TOKENS = 20


def boundary(ids, system, user, answered, ends):
    """Return the position of the last user message of a conversation without answers, or 0."""
    # Files may spell out role markers, which the tokenizer turns into the same tokens. Only a
    # marker right after the end of a message starts another one.
    roles = {system, user, *answered}
    starts = [i for i in range(1, len(ids)) if ids[i] in roles and ids[i - 1] in ends]
    if any(ids[i] in answered for i in starts):
        return 0  # Fermion's own conversation snapshots cover later turns.
    cut = next((i for i in reversed(starts) if ids[i] == user), 0)
    # The template states the effort level in a short system message before the first user
    # message. Stop ahead of it, so that requests with another effort share the snapshot.
    before = max((i for i in starts if i < cut), default=0)
    return before if ids[before] == system and 0 < cut - before < EFFORT_TOKENS else cut


def _key(ids):
    return len(ids), hashlib.sha256(array.array("I", ids).tobytes()).digest()


def _store(runtime, folder):
    """Write the pin in the current slot to disk, newest MAX_DISK_PINS only."""
    ids, slot = runtime._cached_ids, runtime._conv_cur_slot
    if len(ids) < MIN_DISK_TOKENS or slot is None or not runtime.engine.has_disk_snapshots():
        return
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / (runtime._prefix_cache_key(ids)[0] + ".fkvsnap")
        tokens = path.with_suffix(".ids")
        if tokens.exists() and path.exists():
            os.utime(tokens)
            return
        if not runtime.engine.snapshot_save_file(slot, path, token_ids=ids):
            return
        # The token list comes last. A snapshot without one is ignored.
        partial = path.with_suffix(".tmp")
        partial.write_bytes(array.array("I", ids).tobytes())
        partial.replace(tokens)
        kept = sorted(folder.glob("*.ids"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_DISK_PINS]
        names = {p.stem for p in kept}
        for old in folder.iterdir():
            if old.stem not in names:
                old.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[neutrino2-kit] could not store a prompt pin: {exc}", file=sys.stderr)


def _recall(runtime, folder):
    """Offer stored pins to Fermion as conversations that it moved to disk itself."""
    try:
        spill = runtime._spill_dir()
        stored = list(folder.glob("*.ids")) if spill is not None else []
        for tokens in stored:
            path, ids = tokens.with_suffix(".fkvsnap"), array.array("I")
            ids.frombytes(tokens.read_bytes())
            ids = list(ids)
            # The key covers the tokens, the model files and the cache mode.
            if not path.exists() or runtime._prefix_cache_key(ids)[0] != path.stem:
                continue
            # Fermion deletes its file after loading it. Give it a link.
            link = spill / f"pin-{path.name}"
            link.unlink(missing_ok=True)
            os.link(path, link)
            size = path.stat().st_size
            runtime._conv_spill[path.stem] = {"ids": ids, "path": link, "bytes": size, "used": time.monotonic()}
            runtime.__dict__.setdefault("_pins", {})[_key(ids)] = True
    except (OSError, ValueError) as exc:
        print(f"[neutrino2-kit] could not load prompt pins: {exc}", file=sys.stderr)


def install(runtime_class, state_class, version="0"):
    start = runtime_class.__init__
    prefill = runtime_class._prefill_with_turn_snapshot
    save = runtime_class._save_conv_snapshot
    status = state_class.status_payload

    def folder_of(self):
        return Path(self.prefix_cache_dir) / f"kit_pins_{version}"

    def start_with_pins(self, *args, **kwargs):
        start(self, *args, **kwargs)
        if self.prefix_cache_enabled:
            _recall(self, folder_of(self))

    def tokens_of(self):
        roles = self.__dict__.get("_pin_roles")
        if roles is None:
            find = self.tok.tok.token_to_id
            roles = find("<|message_system|>"), find("<|message_user|>"), {find("<|message_model|>"), find("<|message_tool|>")}
            roles += ({find("<|end_message|>"), find("<|content_model_end_sampling|>")},)
            self._pin_roles = roles
        return roles

    def prefill_with_pin(self, tokens, need_logits):
        system, user, answered, ends = tokens_of(self)
        done = len(self._cached_ids)
        prompt = list(self._cached_ids) + list(tokens)
        # With thinking off, the prompt ends with an empty answer header.
        opener = len(self._gen_opener)
        body = prompt[:-opener] if opener and prompt[-opener:] == self._gen_opener else prompt
        cut = boundary(body, system, user, answered, ends) if user is not None and self.engine.has_snapshots() else 0
        if cut >= MIN_PIN_TOKENS and done < cut <= self._conv_max_tokens:
            head, tokens = tokens[:cut - done], tokens[cut - done:]
            self._engine_prefill(head, need_logits=False)
            self._cached_ids.extend(head)
            pins = self.__dict__.setdefault("_pins", {})
            pins[_key(self._cached_ids)] = True
            if len(pins) > MAX_PINS:
                pins.pop(next(iter(pins)))
            self._conv_cur_slot = None
            save(self)
            if self.prefix_cache_enabled:
                _store(self, folder_of(self))
        return prefill(self, tokens, need_logits)

    def save_beside_pin(self):
        record = self._conv_snaps.get(self._conv_cur_slot)
        added = len(self._cached_ids) - len(record["ids"]) if record is not None else 0
        if added > 0 and _key(record["ids"]) in self.__dict__.get("_pins", ()):
            if added < MIN_CONTINUATION_TOKENS:
                return  # Reading these again is cheaper than another copy of a large pin.
            self._conv_cur_slot = None  # Keep the pin. The conversation gets a slot of its own.
        return save(self)

    def status_with_pins(self):
        return {**status(self), "prompt_pins": True}

    runtime_class.__init__ = start_with_pins
    runtime_class._prefill_with_turn_snapshot = prefill_with_pin
    runtime_class._save_conv_snapshot = save_beside_pin
    state_class.status_payload = status_with_pins


def main():
    if sys.path and os.path.realpath(sys.path[0]) == os.path.dirname(os.path.realpath(__file__)):
        del sys.path[0]  # Modules of this package must not shadow Fermion's imports.
    # The default skips prompts over 49152 tokens. Fermion still checks the GPU budget.
    os.environ.setdefault("FERMION_CONV_CACHE_MAX_TOKENS", "131072")
    from fermion.cli import main as fermion

    try:
        from fermion._brand import VERSION
        from fermion._neutrino2 import runtime, server

        # Look up everything first, so that a different runtime is left entirely alone.
        needed = ("_spill_dir", "_conv_spill", "_prefix_cache_key", "_conv_max_tokens", "_gen_opener")
        names = set(runtime.ColliderRuntime.__init__.__code__.co_names) | set(dir(runtime.ColliderRuntime))
        if missing := [name for name in needed if name not in names]:
            raise AttributeError(", ".join(missing))
        install(runtime.ColliderRuntime, server.ServerState, VERSION)
    except (ImportError, AttributeError) as exc:
        print(f"[neutrino2-kit] prompt pins are off, unsupported Fermion runtime: {exc}", file=sys.stderr)
    sys.exit(fermion())


if __name__ == "__main__":
    main()
