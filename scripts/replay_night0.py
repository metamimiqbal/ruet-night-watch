"""Night Watch HTTP replay client for Night_Watch_Night_0.json.

Sends sequential and concurrent out-of-order waves according to fixture metadata,
verifies every graded field (status, decision, ordered arrays, balance_after,
actions, strict-typed facts, explanation presence), and reports measured HTTP times.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.main import create_app


@dataclass
class DeliveryResult:
    seq: int
    etype: str
    wave: str
    status: int
    elapsed_ms: float
    body: dict[str, Any]


def _strict_equal(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


def assert_delivery_matches(delivery: dict[str, Any], got_status: int, got_body: dict[str, Any]) -> None:
    seq = delivery["event"]["seq"]
    exp_status = delivery["status"]
    exp_body = delivery["body"]
    if got_status != exp_status:
        raise AssertionError(f"seq {seq}: expected status {exp_status}, got {got_status}: {got_body}")

    for arr_or_scalar in ("decision", "reason_codes", "matched_rules", "actions"):
        if got_body.get(arr_or_scalar) != exp_body.get(arr_or_scalar):
            raise AssertionError(
                f"seq {seq} {arr_or_scalar}: expected {exp_body.get(arr_or_scalar)!r}, "
                f"got {got_body.get(arr_or_scalar)!r}"
            )

    if "balance_after" in exp_body:
        if not _strict_equal(got_body.get("balance_after"), exp_body["balance_after"]):
            raise AssertionError(
                f"seq {seq} balance_after: expected {exp_body['balance_after']!r}, "
                f"got {got_body.get('balance_after')!r}"
            )
        expl = got_body.get("explanation")
        if not isinstance(expl, str) or not expl.strip():
            raise AssertionError(f"seq {seq}: missing/empty explanation on money event")

    if "facts" in exp_body:
        got_facts = got_body.get("facts")
        exp_facts = exp_body["facts"]
        if not isinstance(got_facts, dict) or set(got_facts.keys()) != set(exp_facts.keys()):
            raise AssertionError(f"seq {seq} facts keys: expected {set(exp_facts)}, got {got_facts}")
        for k, exp_v in exp_facts.items():
            if not _strict_equal(got_facts[k], exp_v):
                raise AssertionError(f"seq {seq} fact {k}: expected {exp_v!r}, got {got_facts[k]!r}")


async def _send_one(
    client: httpx.AsyncClient, delivery: dict[str, Any]
) -> tuple[dict[str, Any], DeliveryResult]:
    ev = delivery["event"]
    t0 = time.perf_counter()
    resp = await client.post("/decide", json=ev, timeout=8.0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    body = resp.json()
    return delivery, DeliveryResult(
        seq=ev["seq"],
        etype=ev["type"],
        wave=delivery.get("wave", "seq"),
        status=resp.status_code,
        elapsed_ms=elapsed_ms,
        body=body,
    )


async def replay_fixture(
    client: httpx.AsyncClient,
    fixture_path: str | Path = "problem_set/Night_Watch_Night_0.json",
    *,
    stagger_s: float = 0.03,
    check_health: bool = True,
) -> dict[str, Any]:
    """Replay fixture deliveries through client, verify all checks, and return timings."""
    fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    deliveries = fixture["deliveries"]
    waves_meta = fixture.get("waves", [])

    health_ms: float | None = None
    if check_health:
        t0 = time.perf_counter()
        hr = await client.get("/health", timeout=90.0)
        health_ms = (time.perf_counter() - t0) * 1000.0
        if hr.status_code != 200 or hr.json() != {"status": "ok"}:
            raise AssertionError(f"/health failed: {hr.status_code} {hr.text}")

    results: list[DeliveryResult] = []
    idx = 0
    while idx < len(deliveries):
        d = deliveries[idx]
        if d.get("wave", "seq") != "ooo":
            delivery, res = await _send_one(client, d)
            assert_delivery_matches(delivery, res.status, res.body)
            results.append(res)
            idx += 1
            continue

        block_id = d.get("block", 0)
        block: list[dict[str, Any]] = []
        while idx < len(deliveries) and deliveries[idx].get("wave") == "ooo" and deliveries[idx].get("block", 0) == block_id:
            block.append(deliveries[idx])
            idx += 1

        by_seq = {item["event"]["seq"]: item for item in block}
        order = (
            waves_meta[block_id]["order"]
            if block_id < len(waves_meta) and "order" in waves_meta[block_id]
            else [item["event"]["seq"] for item in block]
        )
        tasks: list[asyncio.Task[tuple[dict[str, Any], DeliveryResult]]] = []
        for pos, seq in enumerate(order):
            if pos > 0 and stagger_s > 0:
                await asyncio.sleep(stagger_s)
            tasks.append(asyncio.create_task(_send_one(client, by_seq[seq])))

        pairs = await asyncio.gather(*tasks)
        for delivery, res in sorted(pairs, key=lambda p: p[1].seq):
            assert_delivery_matches(delivery, res.status, res.body)
            results.append(res)

    max_ms = max(r.elapsed_ms for r in results) if results else 0.0
    return {
        "night": fixture.get("night"),
        "health_ms": health_ms,
        "deliveries": results,
        "max_decide_ms": max_ms,
    }


async def _main_async(args: argparse.Namespace) -> int:
    if args.base_url:
        async with httpx.AsyncClient(base_url=args.base_url) as client:
            summary = await replay_fixture(client, args.fixture, stagger_s=args.stagger_ms / 1000.0)
    else:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "replay.db")
            app = create_app(db_path)
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://in-process"
                ) as client:
                    summary = await replay_fixture(
                        client, args.fixture, stagger_s=args.stagger_ms / 1000.0
                    )
            finally:
                app.state.manager.close()

    print(f"Night {summary['night']} OK | health={summary['health_ms']:.2f} ms | max_decide={summary['max_decide_ms']:.2f} ms")
    for r in summary["deliveries"]:
        print(f"  seq={r.seq} type={r.etype:<13} wave={r.wave:<3} status={r.status} decision={r.body['decision']:<7} elapsed={r.elapsed_ms:.2f} ms")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay Night Watch Night 0 fixture over HTTP.")
    parser.add_argument("--base-url", help="Target base URL (omit to run in-process via ASGITransport).")
    parser.add_argument("--fixture", default="problem_set/Night_Watch_Night_0.json")
    parser.add_argument("--stagger-ms", type=float, default=30.0)
    args = parser.parse_args()
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
