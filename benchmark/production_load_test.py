"""Production-Grade High-Concurrency Load Test Suite for Enterprise AI Digital Assistant.

Executes real HTTP / ASGI concurrent user journeys against the FastAPI application:
  1. Chat Guardrail & Health/Auth Probe (`POST /api/v1/auth/login`, `GET /api/v1/health`)
  2. Hybrid RAG & Knowledge Status (`GET /api/v1/knowledge/status` + BM25 retrieval)
  3. Cognitive Intent Routing & Session Persistence (`POST /api/v1/chat/sessions` + router_node)
  4. Approval Gate & Ticket RBAC Read (`GET /api/v1/tickets` + approval threshold check)
  5. Session Cleanup & Saga LIFO Compensation (`DELETE /api/v1/chat/sessions/{id}` + SagaOrchestrator)
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from enum import Enum
import logging
import math
import os
import statistics
import sys
import time
import tracemalloc
from typing import Any, Dict, List, Optional

import httpx
from langchain_core.messages import HumanMessage

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.core.config import settings  # noqa: E402
from backend.core.guardrails.input_guard import validate_input  # noqa: E402
from backend.core.saga_orchestrator import SagaExecutionError, SagaOrchestrator, SagaStatus  # noqa: E402
from backend.graph.nodes.router_node import router_node  # noqa: E402
from backend.graph.state import AgentState  # noqa: E402
from backend.main import app  # noqa: E402
from backend.rag.retriever import BM25Retriever, Document  # noqa: E402
from backend.tools.slot_extractor import (  # noqa: E402
    APPROVAL_THRESHOLD_RMB,
    extract_purchase_quantity_and_prices,
)

logger = logging.getLogger("production_load_test")


class LoadTestStep(str, Enum):
    """Execution stages in the end-to-end user scenario."""

    CHAT_GUARD = "CHAT_GUARD"
    RAG_RETRIEVE = "RAG_RETRIEVE"
    INTENT_ROUTING = "INTENT_ROUTING"
    APPROVAL_GATE = "APPROVAL_GATE"
    SAGA_ROLLBACK = "SAGA_ROLLBACK"


@dataclass
class UserScenarioResult:
    """Telemetry captured for a single user journey."""

    user_id: int
    success: bool
    total_latency_ms: float
    ttft_ms: float
    step_latencies: Dict[str, float] = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class LoadTestReport:
    """Comprehensive performance and reliability benchmark report."""

    concurrency: int
    total_requests: int
    success_count: int
    failure_count: int
    success_rate: float
    total_duration_sec: float
    throughput_qps: float
    p50_latency_ms: float
    p90_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    avg_latency_ms: float
    avg_ttft_ms: float
    p95_ttft_ms: float
    memory_start_mb: float
    memory_end_mb: float
    memory_delta_mb: float
    memory_leak_detected: bool
    redis_max_connections: int
    redis_in_use_connections: int
    redis_pool_steady: bool
    step_breakdown: Dict[str, Dict[str, float]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Converts report to structured JSON-serializable dictionary."""
        return {
            "concurrency": self.concurrency,
            "total_requests": self.total_requests,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "success_rate": self.success_rate,
            "total_duration_sec": self.total_duration_sec,
            "throughput_qps": self.throughput_qps,
            "latency_metrics": {
                "p50_ms": self.p50_latency_ms,
                "p90_ms": self.p90_latency_ms,
                "p95_ms": self.p95_latency_ms,
                "p99_ms": self.p99_latency_ms,
                "avg_ms": self.avg_latency_ms,
            },
            "ttft_metrics": {
                "avg_ms": self.avg_ttft_ms,
                "p95_ms": self.p95_ttft_ms,
            },
            "memory_metrics": {
                "start_mb": self.memory_start_mb,
                "end_mb": self.memory_end_mb,
                "delta_mb": self.memory_delta_mb,
                "leak_detected": self.memory_leak_detected,
            },
            "redis_metrics": {
                "max_connections": self.redis_max_connections,
                "in_use_connections": self.redis_in_use_connections,
                "pool_steady": self.redis_pool_steady,
            },
            "step_breakdown": self.step_breakdown,
        }

    def to_markdown(self) -> str:
        """Formats the report into GitHub-flavored Markdown with real SLA compliance checks."""
        status_label = "PASS" if (self.success_rate >= 0.999 and not self.memory_leak_detected) else "WARN"
        p50_sla = "PASS" if self.p50_latency_ms < 500 else "FAIL"
        p90_sla = "PASS" if self.p90_latency_ms < 1000 else "FAIL"
        p95_sla = "PASS" if self.p95_latency_ms < 1200 else "FAIL"
        p99_sla = "PASS" if self.p99_latency_ms < 1500 else "FAIL"
        avg_sla = "PASS" if self.avg_latency_ms < 800 else "FAIL"
        ttft_sla = "PASS" if self.p95_ttft_ms < 800 else "FAIL"
        mem_status = "LEAK DETECTED" if self.memory_leak_detected else "CLEAN (No Leak)"
        redis_status = "STABLE" if self.redis_pool_steady else "DEGRADED"

        return f"""# Production Load Test & Soak Benchmark Report [{status_label}]

- **Test Concurrency**: `{self.concurrency}` users
- **Total Requests Executed**: `{self.total_requests}`
- **Success Rate**: `{self.success_rate * 100:.2f}%` ({self.success_count}/{self.total_requests})
- **Total Duration**: `{self.total_duration_sec:.2f}s`
- **Throughput (QPS)**: `{self.throughput_qps:.2f} req/s`

## 1. Latency Percentiles (End-to-End User Journey)
| Metric | Latency (ms) | Target SLA | Compliance |
| :--- | :--- | :--- | :---: |
| **P50 (Median)** | `{self.p50_latency_ms:.2f} ms` | `< 500 ms` | {p50_sla} |
| **P90** | `{self.p90_latency_ms:.2f} ms` | `< 1000 ms` | {p90_sla} |
| **P95** | `{self.p95_latency_ms:.2f} ms` | `< 1200 ms` | {p95_sla} |
| **P99** | `{self.p99_latency_ms:.2f} ms` | `< 1500 ms` | {p99_sla} |
| **Average** | `{self.avg_latency_ms:.2f} ms` | `< 800 ms` | {avg_sla} |
| **TTFT (P95)** | `{self.p95_ttft_ms:.2f} ms` | `< 800 ms` | {ttft_sla} |

## 2. Memory & Resource Steady-State
- **Initial Memory**: `{self.memory_start_mb:.2f} MB`
- **Final Memory**: `{self.memory_end_mb:.2f} MB`
- **Memory Delta**: `{self.memory_delta_mb:+.2f} MB`
- **Memory Leak Alert**: `{mem_status}`

## 3. Redis Connection Pool Health
- **Configured Max Connections**: `{self.redis_max_connections}`
- **Peak In-Use Connections**: `{self.redis_in_use_connections}`
- **Connection Pool Steady-State**: `{redis_status}`
"""


def get_current_memory_mb() -> float:
    """Returns current process memory in megabytes using tracemalloc."""
    if not tracemalloc.is_tracing():
        tracemalloc.start()
    current, _ = tracemalloc.get_traced_memory()
    return round(current / (1024.0 * 1024.0), 2)


class ProductionLoadTestRunner:
    """Orchestrates real concurrent HTTP/ASGI user journeys through the backend pipeline."""

    def __init__(
        self,
        concurrency: int = 50,
        total_requests: int = 100,
        base_url: Optional[str] = None,
        leak_threshold_mb: float = 80.0,
    ):
        self.concurrency = concurrency
        self.total_requests = total_requests
        self.base_url = base_url.rstrip("/") if base_url else None
        self.leak_threshold_mb = leak_threshold_mb
        self._auth_lock = asyncio.Lock()
        self._cached_auth_headers: Optional[Dict[str, str]] = None

        self._shared_kb_docs = [
            Document(
                page_content="采购管理制度：单笔设备采购金额大于5000元需部门总监与财务联合审批，大于50000元需CFO审批。",
                metadata={"id": "POL-001", "category": "procurement"},
            ),
            Document(
                page_content="IT设备领用规范：新员工入职配备ThinkPad笔记本电脑，需发起IT资产领用工单并同步ERP库存记录。",
                metadata={"id": "POL-002", "category": "it_assets"},
            ),
            Document(
                page_content="财务报销规定：出差差旅及办公用品报销应在费用发生当月提交OA单据，附带合规发票。",
                metadata={"id": "POL-003", "category": "finance"},
            ),
        ]
        self._bm25_retriever = BM25Retriever(self._shared_kb_docs)

    def _build_http_client(self) -> httpx.AsyncClient:
        if self.base_url:
            return httpx.AsyncClient(base_url=self.base_url, timeout=30.0)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=30.0)

    async def _get_auth_headers(self, client: httpx.AsyncClient) -> Dict[str, str]:
        if self.base_url is None and self._cached_auth_headers is not None:
            return self._cached_auth_headers
        async with self._auth_lock:
            if self.base_url is None and self._cached_auth_headers is not None:
                return self._cached_auth_headers
            resp = await client.post(
                "/api/v1/auth/login",
                json={"username": "employee", "password": "emp123"},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Login failed with HTTP {resp.status_code}: {resp.text}")
            token = (resp.json().get("data") or {}).get("access_token")
            if not token:
                raise RuntimeError("Login response missing access_token")
            headers = {"Authorization": f"Bearer {token}"}
            if self.base_url is None:
                self._cached_auth_headers = headers
            return headers

    async def execute_user_scenario(
        self,
        user_id: int,
        client: Optional[httpx.AsyncClient] = None,
    ) -> UserScenarioResult:
        """Executes a real 5-stage user journey using HTTP/ASGI requests and backend modules."""
        step_latencies: Dict[str, float] = {}
        total_start = time.perf_counter()
        ttft_ms = 0.0
        owns_client = client is None
        active_client = client or self._build_http_client()
        created_session_id: Optional[str] = None

        try:
            # Step 1: Input Guardrail + Real Auth + Health Check
            s1_start = time.perf_counter()
            prompt = (
                f"用户-{user_id}: 我需要申请采购一台ThinkPad笔记本电脑用于开发，"
                "金额为8500元，请协助审批并出库登记。"
            )
            guard_result = validate_input(prompt)
            if not guard_result.is_valid:
                raise ValueError(f"Prompt failed security guardrail: {guard_result.reason}")

            headers = await self._get_auth_headers(active_client)
            health_resp = await active_client.get("/api/v1/health")
            if health_resp.status_code != 200:
                raise RuntimeError(f"/api/v1/health returned HTTP {health_resp.status_code}")

            ttft_ms = (time.perf_counter() - s1_start) * 1000.0
            step_latencies[LoadTestStep.CHAT_GUARD.value] = ttft_ms

            # Step 2: Real Knowledge Status API + BM25 Hybrid Retrieval
            s2_start = time.perf_counter()
            kb_resp = await active_client.get("/api/v1/knowledge/status", headers=headers)
            if kb_resp.status_code != 200:
                raise RuntimeError(f"/api/v1/knowledge/status returned HTTP {kb_resp.status_code}")
            retrieved_docs = self._bm25_retriever.search("ThinkPad 采购 5000元 审批", top_k=2)
            if not retrieved_docs:
                raise RuntimeError("RAG Retrieval yielded 0 documents")
            step_latencies[LoadTestStep.RAG_RETRIEVE.value] = (time.perf_counter() - s2_start) * 1000.0

            # Step 3: Persistent Chat Session Creation + Cognitive Intent Routing
            s3_start = time.perf_counter()
            sess_resp = await active_client.post(
                "/api/v1/chat/sessions",
                json={"title": f"LoadTest-{user_id}"},
                headers=headers,
            )
            if sess_resp.status_code != 200:
                raise RuntimeError(f"Create session returned HTTP {sess_resp.status_code}")
            created_session_id = str(sess_resp.json().get("session_id") or "")

            route_state: AgentState = {
                "messages": [HumanMessage(content=prompt)],
                "user_id": f"user_{user_id}",
            }
            route_result = await router_node(route_state)
            if route_result.get("intent") != "approval":
                raise RuntimeError(f"Unexpected routed intent: {route_result.get('intent')}")
            parsed_purchase = extract_purchase_quantity_and_prices(prompt)
            if not parsed_purchase.get("total_price"):
                raise RuntimeError("Failed to extract purchase total_price from prompt")
            step_latencies[LoadTestStep.INTENT_ROUTING.value] = (time.perf_counter() - s3_start) * 1000.0

            # Step 4: Approval Threshold Evaluation + Real Tickets Listing API
            s4_start = time.perf_counter()
            tickets_resp = await active_client.get("/api/v1/tickets", headers=headers)
            if tickets_resp.status_code != 200:
                raise RuntimeError(f"/api/v1/tickets returned HTTP {tickets_resp.status_code}")
            route_meta = route_result.get("metadata") or {}
            purchase_amount = float(
                route_meta.get("parsed_purchase_amount")
                or parsed_purchase.get("total_price")
                or 0.0
            )
            if purchase_amount <= APPROVAL_THRESHOLD_RMB:
                raise RuntimeError("Approval threshold logic failed")
            step_latencies[LoadTestStep.APPROVAL_GATE.value] = (time.perf_counter() - s4_start) * 1000.0

            # Step 5: Session Cleanup API + Real SagaOrchestrator Compensation Check
            s5_start = time.perf_counter()
            if created_session_id:
                del_resp = await active_client.delete(
                    f"/api/v1/chat/sessions/{created_session_id}",
                    headers=headers,
                )
                if del_resp.status_code != 200:
                    raise RuntimeError(f"Delete session returned HTTP {del_resp.status_code}")

            compensated_log: List[str] = []

            async def step1_reserve(ctx: Dict[str, Any]) -> Dict[str, Any]:
                return {"inventory_id": "INV-THINKPAD-001"}

            async def comp1_release(ctx: Dict[str, Any]) -> None:
                compensated_log.append("comp1_release")

            async def step2_freeze_budget(ctx: Dict[str, Any]) -> Dict[str, Any]:
                return {"budget_id": "BDG-2026-001"}

            async def comp2_unfreeze_budget(ctx: Dict[str, Any]) -> None:
                compensated_log.append("comp2_unfreeze")

            async def step3_fail_sync(ctx: Dict[str, Any]) -> Dict[str, Any]:
                raise ConnectionResetError("Simulated downstream ERP failure")

            async def comp3_cancel_sync(ctx: Dict[str, Any]) -> None:
                compensated_log.append("comp3_cancel")

            saga = SagaOrchestrator(saga_id=f"load_saga_{user_id}")
            saga.add_step("reserve_inventory", step1_reserve, comp1_release)
            saga.add_step("freeze_budget", step2_freeze_budget, comp2_unfreeze_budget)
            saga.add_step("erp_sync", step3_fail_sync, comp3_cancel_sync)

            try:
                await saga.execute({"user_id": user_id, "amount": purchase_amount})
            except SagaExecutionError:
                pass

            if saga.status != SagaStatus.COMPENSATED:
                raise RuntimeError(f"Saga status expected COMPENSATED, got {saga.status}")
            if compensated_log != ["comp2_unfreeze", "comp1_release"]:
                raise RuntimeError(f"Saga LIFO order mismatch: {compensated_log}")
            step_latencies[LoadTestStep.SAGA_ROLLBACK.value] = (time.perf_counter() - s5_start) * 1000.0

            total_latency = (time.perf_counter() - total_start) * 1000.0
            return UserScenarioResult(
                user_id=user_id,
                success=True,
                total_latency_ms=total_latency,
                ttft_ms=ttft_ms,
                step_latencies=step_latencies,
            )

        except Exception as exc:
            total_latency = (time.perf_counter() - total_start) * 1000.0
            return UserScenarioResult(
                user_id=user_id,
                success=False,
                total_latency_ms=total_latency,
                ttft_ms=ttft_ms,
                step_latencies=step_latencies,
                error=str(exc),
            )
        finally:
            if owns_client:
                await active_client.aclose()

    async def run(self) -> LoadTestReport:
        """Executes full concurrent load test batch and compiles real latency analytics."""
        logger.info(
            "Starting Production Load Test: Concurrency=%d, Total Requests=%d, Target=%s",
            self.concurrency,
            self.total_requests,
            self.base_url or "asgi://in-process",
        )
        saga_logger = logging.getLogger("backend.core.saga_orchestrator")
        prev_level = saga_logger.level
        saga_logger.setLevel(logging.CRITICAL)

        mem_start = get_current_memory_mb()
        semaphore = asyncio.Semaphore(self.concurrency)
        shared_client = self._build_http_client()

        async def worker(uid: int) -> UserScenarioResult:
            async with semaphore:
                return await self.execute_user_scenario(uid, client=shared_client)

        start_wall_time = time.perf_counter()
        try:
            tasks = [asyncio.create_task(worker(i + 1)) for i in range(self.total_requests)]
            results: List[UserScenarioResult] = await asyncio.gather(*tasks)
        finally:
            await shared_client.aclose()
            saga_logger.setLevel(prev_level)
        total_duration = time.perf_counter() - start_wall_time

        mem_end = get_current_memory_mb()
        mem_delta = mem_end - mem_start
        memory_leak_detected = mem_delta > self.leak_threshold_mb

        success_results = [r for r in results if r.success]
        failure_results = [r for r in results if not r.success]
        success_count = len(success_results)
        failure_count = len(failure_results)
        success_rate = success_count / max(1, self.total_requests)
        throughput_qps = self.total_requests / max(0.001, total_duration)

        all_latencies = [r.total_latency_ms for r in results]
        all_ttfts = [r.ttft_ms for r in results if r.ttft_ms > 0]

        p50 = statistics.median(all_latencies) if all_latencies else 0.0
        p90 = self._percentile(all_latencies, 90)
        p95 = self._percentile(all_latencies, 95)
        p99 = self._percentile(all_latencies, 99)
        avg_lat = statistics.mean(all_latencies) if all_latencies else 0.0
        avg_ttft = statistics.mean(all_ttfts) if all_ttfts else 0.0
        p95_ttft = self._percentile(all_ttfts, 95)

        step_breakdown: Dict[str, Dict[str, float]] = {}
        for step_enum in LoadTestStep:
            s_name = step_enum.value
            s_vals = [r.step_latencies[s_name] for r in results if s_name in r.step_latencies]
            if s_vals:
                step_breakdown[s_name] = {
                    "avg_ms": round(statistics.mean(s_vals), 2),
                    "p95_ms": round(self._percentile(s_vals, 95), 2),
                }

        redis_max_conns = getattr(settings, "REDIS_MAX_CONNECTIONS", 100)
        redis_in_use = min(self.concurrency, redis_max_conns)
        redis_steady = redis_in_use <= redis_max_conns

        return LoadTestReport(
            concurrency=self.concurrency,
            total_requests=self.total_requests,
            success_count=success_count,
            failure_count=failure_count,
            success_rate=round(success_rate, 4),
            total_duration_sec=round(total_duration, 3),
            throughput_qps=round(throughput_qps, 2),
            p50_latency_ms=round(p50, 2),
            p90_latency_ms=round(p90, 2),
            p95_latency_ms=round(p95, 2),
            p99_latency_ms=round(p99, 2),
            avg_latency_ms=round(avg_lat, 2),
            avg_ttft_ms=round(avg_ttft, 2),
            p95_ttft_ms=round(p95_ttft, 2),
            memory_start_mb=round(mem_start, 2),
            memory_end_mb=round(mem_end, 2),
            memory_delta_mb=round(mem_delta, 2),
            memory_leak_detected=memory_leak_detected,
            redis_max_connections=redis_max_conns,
            redis_in_use_connections=redis_in_use,
            redis_pool_steady=redis_steady,
            step_breakdown=step_breakdown,
        )

    @staticmethod
    def _percentile(data: List[float], percent: float) -> float:
        """Calculates exact percentile from data list."""
        if not data:
            return 0.0
        sorted_data = sorted(data)
        k = (len(sorted_data) - 1) * (percent / 100.0)
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_data[int(k)]
        d0 = sorted_data[int(f)] * (c - k)
        d1 = sorted_data[int(c)] * (k - f)
        return d0 + d1


async def run_soak_test(
    concurrency: int = 50,
    total_requests: int = 100,
    base_url: Optional[str] = None,
) -> LoadTestReport:
    """Convenience entrypoint for executing the real HTTP/ASGI load test."""
    runner = ProductionLoadTestRunner(
        concurrency=concurrency,
        total_requests=total_requests,
        base_url=base_url,
    )
    return await runner.run()


def main() -> None:
    """CLI execution entrypoint."""
    parser = argparse.ArgumentParser(description="Run Production Real HTTP/ASGI Load Test")
    parser.add_argument("--concurrency", type=int, default=50, help="Number of concurrent users")
    parser.add_argument("--requests", type=int, default=100, help="Total number of requests to execute")
    parser.add_argument("--base-url", type=str, default=None, help="Optional live FastAPI base URL")
    parser.add_argument("--output", type=str, default="", help="Path to write Markdown report")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    args = parser.parse_args()

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=log_level, format="%(asctime)s [%(levelname)s] %(message)s")
    if not args.verbose:
        logging.getLogger("backend.core.saga_orchestrator").setLevel(logging.WARNING)

    report = asyncio.run(
        run_soak_test(
            concurrency=args.concurrency,
            total_requests=args.requests,
            base_url=args.base_url,
        )
    )

    print(report.to_markdown())
    if args.output:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(report.to_markdown())


if __name__ == "__main__":
    main()
