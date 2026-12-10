"""Per-session sequence ordering, gap deadlines, duplicate coalescing, and replay."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from . import ledger, rules, store
from .validation import MONEY_TYPES, UNKNOWN_ACCOUNT, UNKNOWN_SESSION, ApiError

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

PURE_ACK_TYPES = frozenset({
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "SESSION_END",
})

ProcessorFn = Callable[[sqlite3.Connection, dict[str, Any]], tuple[int, dict[str, Any], bool]]


def canonical_json(obj: dict[str, Any]) -> str:
    """Type-aware, key-order-independent JSON string ignoring top-level received_at."""
    normalized = {k: v for k, v in obj.items() if k != "received_at"}
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def default_processor(conn: sqlite3.Connection, event: dict[str, Any]) -> tuple[int, dict[str, Any], bool]:
    """Process every Night Watch event type deterministically inside the SQLite transaction."""
    etype = event["type"]
    if etype in PURE_ACK_TYPES:
        return 200, ACK, True
    if etype in MONEY_TYPES:
        return ledger.process_money_event(conn, event)
    if etype == "ANALYST_VERDICT":
        return ledger.process_analyst_verdict(conn, event)
    return 501, {"error": "NOT_IMPLEMENTED"}, False


@dataclass
class PendingSlot:
    seq: int
    event: dict[str, Any]
    etype: str
    canon: str
    arrived_at: float
    done: asyncio.Event
    status_code: int = 0
    body: dict[str, Any] | None = None
    error: BaseException | None = None


class SessionCoordinator:
    """Owns ordering, gap timer, pending slots, and replay cache for one session."""

    def __init__(self, session_id: str, manager: SessionManager):
        self.session_id = session_id
        self.manager = manager
        self._op_lock = asyncio.Lock()
        self._active_callers = 0

        self.loaded = False
        self.gap_timeout_ms = 0
        self.next_seq = 1
        self.closed = False
        self.accounts: dict[str, int] = {}
        self.deliveries: dict[int, store.DeliveryRecord] = {}
        self.skipped_ranges: list[tuple[int, int]] = []
        self.compiled_rules: dict[str, Any] = {}

        self.pending: dict[int, PendingSlot] = {}
        self.gap_deadline: float | None = None
        self.gap_timer: asyncio.TimerHandle | None = None
        self.draining = False
        self._drain_task: asyncio.Task[None] | None = None
        self._expire_task: asyncio.Task[None] | None = None

    async def _ensure_loaded(self) -> None:
        if self.loaded:
            return
        snap = await self.manager.db_run(store.load_session, self.session_id)
        if snap is None:
            return
        self.gap_timeout_ms = snap.gap_timeout_ms
        self.next_seq = snap.next_seq
        self.closed = snap.closed
        self.accounts = snap.accounts
        self.deliveries = snap.deliveries
        self.skipped_ranges = snap.skipped_ranges
        self.compiled_rules = snap.compiled_rules
        self.loaded = True

    async def handle_start(self, event: dict[str, Any], canon: str) -> tuple[int, dict[str, Any]]:
        if event["seq"] != 1:
            raise ApiError("INVALID_FIELD")
        self._active_callers += 1
        try:
            async with self._op_lock:
                await self._ensure_loaded()
                if self.loaded:
                    rec = self.deliveries.get(1)
                    if rec is not None and rec.payload_canon == canon:
                        return rec.status_code, rec.body
                    raise ApiError("PAYLOAD_MISMATCH", 409)

                try:
                    compiled = rules.compile_ruleset(event["config"]["rules"])
                    status_code, body = 200, ACK
                except rules.CompileError:
                    compiled = rules.empty_ruleset(event["config"]["rules"])
                    status_code, body = 422, {"error": "COMPILATION_FAILED"}

                snap = await self.manager.db_run(
                    store.commit_session_start, event, canon, status_code, body, compiled
                )
                self.gap_timeout_ms = snap.gap_timeout_ms
                self.next_seq = snap.next_seq
                self.closed = snap.closed
                self.accounts = snap.accounts
                self.deliveries = snap.deliveries
                self.skipped_ranges = snap.skipped_ranges
                self.compiled_rules = snap.compiled_rules
                self.loaded = True
                return status_code, body
        finally:
            self._active_callers -= 1

    async def handle_event(
        self, event: dict[str, Any], etype: str, canon: str
    ) -> tuple[int, dict[str, Any]]:
        self._active_callers += 1
        try:
            immediate, slot = await self._admit(event, etype, canon)
        finally:
            self._active_callers -= 1

        if immediate is not None:
            return immediate

        assert slot is not None
        await slot.done.wait()
        if slot.error is not None:
            raise slot.error
        assert slot.body is not None
        return slot.status_code, slot.body

    async def _admit(
        self, event: dict[str, Any], etype: str, canon: str
    ) -> tuple[tuple[int, dict[str, Any]] | None, PendingSlot | None]:
        async with self._op_lock:
            await self._ensure_loaded()
            if not self.loaded:
                if self._active_callers == 1 and not self.pending:
                    self.manager.discard_unloaded(self.session_id, self)
                raise ApiError(UNKNOWN_SESSION)

            if etype in MONEY_TYPES:
                if event["account_id"] not in self.accounts:
                    raise ApiError(UNKNOWN_ACCOUNT)
                if etype == "TRANSFER" and event["rail"] == "INTERNAL":
                    if event["counterparty"]["account_id"] not in self.accounts:
                        raise ApiError(UNKNOWN_ACCOUNT)

            seq = event["seq"]
            rec = self.deliveries.get(seq)
            if rec is not None:
                if rec.payload_canon == canon:
                    return (rec.status_code, rec.body), None
                raise ApiError("PAYLOAD_MISMATCH", 409)

            if seq < self.next_seq:
                raise ApiError("STALE_SEQ", 409)

            existing = self.pending.get(seq)
            if existing is not None:
                if existing.canon == canon:
                    return None, existing
                raise ApiError("PAYLOAD_MISMATCH", 409)

            slot = PendingSlot(
                seq=seq,
                event=event,
                etype=etype,
                canon=canon,
                arrived_at=time.monotonic(),
                done=asyncio.Event(),
            )
            self.pending[seq] = slot
            self._on_queue_changed()
            return None, slot

    def _cancel_gap_timer(self) -> None:
        if self.gap_timer is not None:
            self.gap_timer.cancel()
            self.gap_timer = None
        self.gap_deadline = None

    def _on_queue_changed(self) -> None:
        if self.next_seq in self.pending:
            self._cancel_gap_timer()
            if not self.draining:
                self.draining = True
                self._drain_task = asyncio.create_task(self._drain_loop())
        else:
            self._sync_gap_timer()

    def _sync_gap_timer(self) -> None:
        if self.draining:
            return
        if not self.pending or self.next_seq in self.pending:
            self._cancel_gap_timer()
            return
        # Never extend or reset an already-armed gap deadline on later arrivals.
        if self.gap_timer is not None:
            return
        earliest = min(s.arrived_at for s in self.pending.values())
        deadline = earliest + (self.gap_timeout_ms / 1000.0)
        delay = max(0.0, deadline - time.monotonic())
        self.gap_deadline = deadline
        loop = asyncio.get_running_loop()
        self.gap_timer = loop.call_later(delay, self._schedule_gap_expire)

    def _schedule_gap_expire(self) -> None:
        self.gap_timer = None
        if self._expire_task is None or self._expire_task.done():
            self._expire_task = asyncio.create_task(self._expire_gap())

    async def _expire_gap(self) -> None:
        async with self._op_lock:
            if not self.pending or self.next_seq in self.pending:
                return
            start_seq = self.next_seq
            target = min(self.pending.keys())
            end_seq = target - 1
            await self.manager.db_run(
                store.commit_skip_range, self.session_id, start_seq, end_seq, target
            )
            self.skipped_ranges.append((start_seq, end_seq))
            self.next_seq = target
            self.gap_deadline = None
            self._on_queue_changed()

    async def _drain_loop(self) -> None:
        while True:
            async with self._op_lock:
                slot = self.pending.get(self.next_seq)
                if slot is None:
                    self.draining = False
                    self._sync_gap_timer()
                    return

                new_compiled: dict[str, Any] | None = None
                step_processor = self.manager.processor
                if slot.etype == "RULES_UPDATE" and step_processor is default_processor:
                    # Compile outside the SQLite write transaction (ARCHITECTURE.md).
                    try:
                        new_compiled = rules.compile_ruleset(slot.event["rules"])
                    except rules.CompileError:
                        def _failed_update(
                            _conn: sqlite3.Connection, _ev: dict[str, Any]
                        ) -> tuple[int, dict[str, Any], bool]:
                            return 422, {"error": "COMPILATION_FAILED"}, True
                        step_processor = _failed_update
                    else:
                        compiled_to_save = new_compiled
                        def _apply_update(
                            conn: sqlite3.Connection, ev: dict[str, Any]
                        ) -> tuple[int, dict[str, Any], bool]:
                            store.update_session_rules(conn, ev["session_id"], compiled_to_save)
                            return 200, ACK, True
                        step_processor = _apply_update

                try:
                    status_code, body, committed = await self.manager.db_run(
                        store.commit_event_step,
                        slot.event,
                        slot.canon,
                        step_processor,
                    )
                except BaseException as exc:
                    self.pending.pop(slot.seq, None)
                    slot.error = exc
                    slot.done.set()
                    continue

                self.pending.pop(slot.seq, None)
                if committed:
                    self.deliveries[slot.seq] = store.DeliveryRecord(
                        payload_canon=slot.canon,
                        status_code=status_code,
                        body=body,
                    )
                    self.next_seq = slot.seq + 1
                    if new_compiled is not None:
                        self.compiled_rules = new_compiled
                    if slot.etype == "SESSION_END":
                        self.closed = True
                slot.status_code = status_code
                slot.body = body
                slot.done.set()

    def close(self) -> None:
        self._cancel_gap_timer()
        if self._drain_task is not None and not self._drain_task.done():
            self._drain_task.cancel()
        if self._expire_task is not None and not self._expire_task.done():
            self._expire_task.cancel()
        for slot in list(self.pending.values()):
            if not slot.done.is_set():
                slot.error = RuntimeError("SessionManager closed")
                slot.done.set()
        self.pending.clear()


class SessionManager:
    """Coordinates all sessions on one event loop backed by one SQLite DB."""

    def __init__(self, db_path: str, processor: ProcessorFn | None = None):
        self.db_path = db_path
        self.processor = processor or default_processor
        self._conn: sqlite3.Connection | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nw-db")
        self._coordinators: dict[str, SessionCoordinator] = {}
        self._closed = False

    def _run_with_conn(self, fn: Callable[..., Any], *args: Any) -> Any:
        if self._conn is None:
            self._conn = store.open_db(self.db_path)
        return fn(self._conn, *args)

    async def db_run(self, fn: Callable[..., Any], *args: Any) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, self._run_with_conn, fn, *args)

    def _coordinator(self, session_id: str) -> SessionCoordinator:
        coord = self._coordinators.get(session_id)
        if coord is None:
            coord = SessionCoordinator(session_id, self)
            self._coordinators[session_id] = coord
        return coord

    def discard_unloaded(self, session_id: str, coord: SessionCoordinator) -> None:
        if self._coordinators.get(session_id) is coord and not coord.loaded:
            self._coordinators.pop(session_id, None)

    async def dispatch(self, event: dict[str, Any], etype: str) -> tuple[int, dict[str, Any]]:
        sid = event["session_id"]
        canon = canonical_json(event)
        coord = self._coordinator(sid)
        if etype == "SESSION_START":
            return await coord.handle_start(event, canon)
        return await coord.handle_event(event, etype, canon)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for coord in list(self._coordinators.values()):
            coord.close()
        self._coordinators.clear()
        self._executor.shutdown(wait=True)
        if self._conn is not None:
            self._conn.close()
            self._conn = None
