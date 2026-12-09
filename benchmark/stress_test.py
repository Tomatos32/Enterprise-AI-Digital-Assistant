"""Real HTTP/ASGI Concurrent Read/Write Stress Test Script."""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import statistics
import sys
import time
from typing import Any, Dict, List, Optional

import httpx

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.main import app  # noqa: E402


def _percentile(data: List[float], percent: float) -> float:
    if not data:
        return 0.0
    ordered = sorted(data)
    k = (len(ordered) - 1) * (percent / 100.0)
    low = math.floor(k)
    high = math.ceil(k)
    if low == high:
        return ordered[int(k)]
    return ordered[low] * (high - k) + ordered[high] * (k - low)


async def execute_http_worker(
    client: httpx.AsyncClient,
    worker_id: int,
    read_ratio: float = 0.8,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Executes a real HTTP read (GET /chat/sessions) or write (POST+DELETE /chat/sessions)."""
    start_time = time.perf_counter()
    is_read = (worker_id % 100) < int(read_ratio * 100)
    req_headers = headers or {}

    try:
        if is_read:
            resp = await client.get("/api/v1/chat/sessions", headers=req_headers)
            ok = resp.status_code == 200
            status_code = resp.status_code
        else:
            create_resp = await client.post(
                "/api/v1/chat/sessions",
                json={"title": f"stress_session_{worker_id}"},
                headers=req_headers,
            )
            status_code = create_resp.status_code
            ok = status_code == 200
            if ok:
                sid = create_resp.json().get("session_id")
                if sid:
                    del_resp = await client.delete(
                        f"/api/v1/chat/sessions/{sid}",
                        headers=req_headers,
                    )
                    ok = del_resp.status_code == 200
                    status_code = del_resp.status_code
    except Exception as exc:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        return {
            "worker_id": worker_id,
            "type": "READ" if is_read else "WRITE",
            "status_code": 0,
            "latency_ms": latency_ms,
            "status": "ERROR",
            "error": str(exc),
        }

    latency_ms = (time.perf_counter() - start_time) * 1000.0
    return {
        "worker_id": worker_id,
        "type": "READ" if is_read else "WRITE",
        "status_code": status_code,
        "latency_ms": latency_ms,
        "status": "SUCCESS" if ok else "ERROR",
    }


async def run_stress_test(
    concurrency: int = 50,
    total_requests: int = 200,
    base_url: Optional[str] = None,
    read_ratio: float = 0.8,
) -> Dict[str, Any]:
    """Runs a real concurrent HTTP/ASGI read/write stress test."""
    client_ctx = (
        httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=30.0)
        if base_url
        else httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=30.0)
    )

    semaphore = asyncio.Semaphore(concurrency)
    async with client_ctx as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"username": "employee", "password": "emp123"},
        )
        token = ((login_resp.json().get("data") or {}).get("access_token") or "") if login_resp.status_code == 200 else ""
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        async def sem_task(req_id: int) -> Dict[str, Any]:
            async with semaphore:
                return await execute_http_worker(
                    client,
                    req_id,
                    read_ratio=read_ratio,
                    headers=headers,
                )

        start = time.perf_counter()
        results: List[Dict[str, Any]] = await asyncio.gather(*(sem_task(i) for i in range(total_requests)))
        total_duration = time.perf_counter() - start

    latencies = [r["latency_ms"] for r in results]
    reads = [r for r in results if r["type"] == "READ"]
    writes = [r for r in results if r["type"] == "WRITE"]
    success_count = sum(1 for r in results if r["status"] == "SUCCESS")
    failure_count = len(results) - success_count

    qps = total_requests / max(0.001, total_duration)
    p50 = statistics.median(latencies) if latencies else 0.0
    p95 = _percentile(latencies, 95)
    p99 = _percentile(latencies, 99)

    return {
        "concurrency": concurrency,
        "total_requests": total_requests,
        "success_count": success_count,
        "failure_count": failure_count,
        "success_rate": round(success_count / max(1, total_requests), 4),
        "total_duration_sec": round(total_duration, 4),
        "qps": round(qps, 2),
        "read_requests": len(reads),
        "write_requests": len(writes),
        "p50_latency_ms": round(p50, 2),
        "p95_latency_ms": round(p95, 2),
        "p99_latency_ms": round(p99, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Real HTTP/ASGI Read/Write Stress Test")
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--base-url", type=str, default=None)
    args = parser.parse_args()
    summary = asyncio.run(
        run_stress_test(
            concurrency=args.concurrency,
            total_requests=args.requests,
            base_url=args.base_url,
        )
    )
    print(summary)
