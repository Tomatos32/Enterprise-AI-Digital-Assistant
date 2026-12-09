"""Locust Real HTTP + WebSocket Load Test Benchmark for Enterprise AI Digital Assistant."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import uuid

from locust import HttpUser, between, events, task
import websocket


DEMO_ACCOUNTS: List[tuple[str, str]] = [
    ("employee", "emp123"),
    ("emp_rd", "emp123"),
    ("manager", "manager123"),
    ("mgr_it", "manager123"),
    ("mgr_hr", "manager123"),
]

SAMPLE_PROMPTS: List[str] = [
    "公司年假几天以及如何申请？",
    "笔记本电脑报销流程和标准是什么？",
    "新员工入职 IT 设备领用流程是什么？",
    "请帮我查看一下服务器权限开通流程",
]


def build_ws_url(http_host: str, client_id: str, token: str) -> str:
    """Converts an HTTP/HTTPS base host URL into a ws/wss WebSocket chat endpoint URL."""
    parsed = urlparse(http_host)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    netloc = parsed.netloc or parsed.path
    return f"{scheme}://{netloc}/api/v1/ws/chat/{client_id}?token={token}"


@events.quitting.add_listener
def _export_locust_summary(environment: Any, **kwargs: Any) -> None:
    """Optionally persists Locust aggregate metrics as JSON when LOCUST_SUMMARY_JSON is set."""
    out_path = os.getenv("LOCUST_SUMMARY_JSON", "").strip()
    if not out_path:
        return
    stats = environment.runner.stats
    total = stats.total
    endpoints: Dict[str, Dict[str, Any]] = {}
    for (name, method), entry in stats.entries.items():
        endpoints[f"{method} {name}"] = {
            "method": method,
            "name": name,
            "num_requests": entry.num_requests,
            "num_failures": entry.num_failures,
            "avg_response_time_ms": round(entry.avg_response_time, 2),
            "min_response_time_ms": round(entry.min_response_time or 0.0, 2),
            "max_response_time_ms": round(entry.max_response_time, 2),
            "median_response_time_ms": round(entry.median_response_time, 2),
            "p95_response_time_ms": round(entry.get_response_time_percentile(0.95), 2),
            "p99_response_time_ms": round(entry.get_response_time_percentile(0.99), 2),
            "rps": round(entry.total_rps, 2),
        }

    summary = {
        "total_requests": total.num_requests,
        "total_failures": total.num_failures,
        "failure_rate": round(total.fail_ratio, 4),
        "total_rps": round(total.total_rps, 2),
        "avg_response_time_ms": round(total.avg_response_time, 2),
        "median_response_time_ms": round(total.median_response_time, 2),
        "p95_response_time_ms": round(total.get_response_time_percentile(0.95), 2),
        "p99_response_time_ms": round(total.get_response_time_percentile(0.99), 2),
        "max_response_time_ms": round(total.max_response_time, 2),
        "endpoints": endpoints,
    }
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


class EnterpriseEmployeeUser(HttpUser):
    """Simulates authenticated employees exercising REST APIs and WebSocket streaming chat."""

    wait_time = between(0.2, 0.8)
    _user_seq = 0

    def on_start(self) -> None:
        EnterpriseEmployeeUser._user_seq += 1
        seq = EnterpriseEmployeeUser._user_seq
        username, password = DEMO_ACCOUNTS[seq % len(DEMO_ACCOUNTS)]
        self.username = username
        self.token: str = ""
        self.headers: Dict[str, str] = {}
        self.session_id: str = f"locust_sess_{uuid.uuid4().hex[:10]}"
        self.client_id: str = f"locust_cli_{seq}_{uuid.uuid4().hex[:6]}"
        self._turn_idx = 0

        with self.client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
            name="/api/v1/auth/login",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Login failed with HTTP {resp.status_code}")
                return
            payload = resp.json()
            token = (payload.get("data") or {}).get("access_token", "")
            if not token:
                resp.failure("Missing access_token in login response")
                return
            self.token = token
            self.headers = {"Authorization": f"Bearer {token}"}
            resp.success()

        with self.client.post(
            "/api/v1/chat/sessions",
            json={"title": f"Locust Benchmark {self.username}"},
            headers=self.headers,
            name="/api/v1/chat/sessions [POST]",
            catch_response=True,
        ) as sess_resp:
            if sess_resp.status_code == 200:
                sid = sess_resp.json().get("session_id")
                if sid:
                    self.session_id = str(sid)
                sess_resp.success()
            else:
                sess_resp.failure(f"Create session failed: HTTP {sess_resp.status_code}")

    @task(3)
    def health_probe(self) -> None:
        with self.client.get("/api/v1/health", name="/api/v1/health", catch_response=True) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status {resp.status_code}")
                return
            body = resp.json()
            if "status" not in body or "checks" not in body:
                resp.failure("Missing status/checks keys in /health response")
                return
            resp.success()

    @task(1)
    def health_integrations_probe(self) -> None:
        with self.client.get(
            "/api/v1/health/integrations",
            name="/api/v1/health/integrations",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status {resp.status_code}")
                return
            body = resp.json()
            if "overall_status" not in body or "integrations" not in body or "dependencies" not in body:
                resp.failure("Incomplete /health/integrations payload")
                return
            resp.success()

    @task(3)
    def list_chat_sessions(self) -> None:
        if not self.headers:
            return
        self.client.get(
            "/api/v1/chat/sessions",
            headers=self.headers,
            name="/api/v1/chat/sessions [GET]",
        )

    @task(2)
    def list_tickets(self) -> None:
        if not self.headers:
            return
        self.client.get(
            "/api/v1/tickets",
            headers=self.headers,
            name="/api/v1/tickets",
        )

    @task(2)
    def knowledge_status(self) -> None:
        if not self.headers:
            return
        self.client.get(
            "/api/v1/knowledge/status",
            headers=self.headers,
            name="/api/v1/knowledge/status",
        )

    @task(2)
    def ws_chat_streaming_turn(self) -> None:
        if not self.token:
            return
        self._turn_idx += 1
        prompt = SAMPLE_PROMPTS[self._turn_idx % len(SAMPLE_PROMPTS)]
        ws_url = build_ws_url(self.host or "http://127.0.0.1:8000", self.client_id, self.token)
        thread_id = f"locust_thr_{self.client_id}_{self._turn_idx}"

        ws: Optional[websocket.WebSocket] = None
        start_ts = time.perf_counter()
        ttft_ms: Optional[float] = None
        total_bytes = 0
        err: Optional[Exception] = None

        try:
            ws = websocket.create_connection(ws_url, timeout=25)
            ws.settimeout(25)
            ws.send(
                json.dumps(
                    {
                        "message": prompt,
                        "session_id": self.session_id,
                        "thread_id": thread_id,
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                raw_frame = ws.recv()
                if not raw_frame:
                    break
                total_bytes += len(raw_frame.encode("utf-8"))
                frame = json.loads(raw_frame)
                ftype = frame.get("type")
                if ftype == "token" and ttft_ms is None:
                    ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                elif ftype in ("complete", "interrupt"):
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                    break
                elif ftype == "error":
                    err = RuntimeError(str(frame.get("message") or "WebSocket error frame"))
                    break
        except Exception as exc:
            err = exc
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass

        complete_ms = (time.perf_counter() - start_ts) * 1000.0
        effective_ttft = ttft_ms if ttft_ms is not None else complete_ms

        self.environment.events.request.fire(
            request_type="WS",
            name="WS /api/v1/ws/chat [TTFT]",
            response_time=effective_ttft,
            response_length=total_bytes,
            exception=err,
        )
        self.environment.events.request.fire(
            request_type="WS",
            name="WS /api/v1/ws/chat [Complete]",
            response_time=complete_ms,
            response_length=total_bytes,
            exception=err,
        )
