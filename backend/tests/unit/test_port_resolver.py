"""Unit tests for scripts/resolve_port.py TCP port probing & fallback resolution."""

from __future__ import annotations

import errno
import io
import json
import socket
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import resolve_port  # noqa: E402


class _FakeSocket:
    """In-memory TCP socket stub for deterministic bind-failure tests."""

    def __init__(
        self,
        fail_ports: dict[int, OSError],
        ephemeral_port: int = 45678,
        attempts: list[tuple[str, int]] | None = None,
    ) -> None:
        self._fail_ports = fail_ports
        self._ephemeral_port = ephemeral_port
        self._attempts = attempts
        self._bound: tuple[str, int] | None = None

    def __enter__(self) -> _FakeSocket:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    def bind(self, address: tuple[str, int]) -> None:
        host, port = address
        if self._attempts is not None:
            self._attempts.append((host, port))
        if port in self._fail_ports:
            raise self._fail_ports[port]
        assigned_port = self._ephemeral_port if port == 0 else port
        self._bound = (host, assigned_port)

    def getsockname(self) -> tuple[str, int]:
        assert self._bound is not None
        return self._bound


def _make_winerror_10013() -> PermissionError:
    err = PermissionError(
        errno.EACCES,
        "An attempt was made to access a socket in a way forbidden by its access permissions",
    )
    setattr(err, "winerror", 10013)
    return err


def test_real_socket_bind_detects_available_and_occupied_port() -> None:
    """Real loopback socket occupation must make is_port_available return False."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        occupied_port = int(blocker.getsockname()[1])

        assert resolve_port.is_port_available(occupied_port, host="127.0.0.1") is False

    # Grab another free ephemeral port and probe real candidate fallback against occupied port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker2:
        blocker2.bind(("127.0.0.1", 0))
        blocker2.listen(1)
        busy_port = int(blocker2.getsockname()[1])
        free_port = resolve_port.probe_ephemeral_port(host="127.0.0.1")

        # Note: probe_ephemeral_port closes its socket, so free_port can be probed next
        warn_buf = io.StringIO()
        resolved = resolve_port.resolve_backend_port(
            candidates=(busy_port, free_port),
            host="127.0.0.1",
            env_var=None,
            warn_stream=warn_buf,
        )
        assert resolved == free_port
        assert f"fallback port {free_port}" in warn_buf.getvalue()


def test_skips_winerror_10013_eacces_and_eaddrinuse_in_candidate_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PermissionError/WSAEACCES(10013), EACCES, and EADDRINUSE must fall back in exact order."""
    attempts: list[tuple[str, int]] = []
    fail_ports: dict[int, OSError] = {
        8000: _make_winerror_10013(),
        18000: OSError(errno.EACCES, "Permission denied"),
        18001: OSError(errno.EADDRINUSE, "Address already in use"),
    }

    def fake_socket(*args: object, **kwargs: object) -> _FakeSocket:
        return _FakeSocket(fail_ports=fail_ports, attempts=attempts)

    monkeypatch.setattr(resolve_port.socket, "socket", fake_socket)

    warn_buf = io.StringIO()
    selected = resolve_port.resolve_backend_port(
        candidates=resolve_port.DEFAULT_BACKEND_PORT_CANDIDATES,
        environ={},
        warn_stream=warn_buf,
    )

    assert selected == 28000
    assert attempts == [
        ("127.0.0.1", 8000),
        ("127.0.0.1", 18000),
        ("127.0.0.1", 18001),
        ("127.0.0.1", 28000),
    ]
    assert "selected fallback port 28000" in warn_buf.getvalue()


def test_deduplicates_candidates_before_probing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Duplicate candidate ports should only be probed once."""
    attempts: list[tuple[str, int]] = []
    fail_ports: dict[int, OSError] = {
        18000: OSError(errno.EADDRINUSE, "Address already in use"),
    }

    def fake_socket(*args: object, **kwargs: object) -> _FakeSocket:
        return _FakeSocket(fail_ports=fail_ports, attempts=attempts)

    monkeypatch.setattr(resolve_port.socket, "socket", fake_socket)

    warn_buf = io.StringIO()
    selected = resolve_port.resolve_backend_port(
        candidates=(18000, 18000, 18001),
        environ={},
        warn_stream=warn_buf,
    )

    assert selected == 18001
    assert attempts == [("127.0.0.1", 18000), ("127.0.0.1", 18001)]


def test_ephemeral_fallback_when_all_candidates_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Falls back to OS ephemeral port (port 0) when all candidates fail, or raises if disabled."""
    attempts: list[tuple[str, int]] = []
    fail_ports: dict[int, OSError] = {
        p: _make_winerror_10013() for p in resolve_port.DEFAULT_BACKEND_PORT_CANDIDATES
    }

    def fake_socket(*args: object, **kwargs: object) -> _FakeSocket:
        return _FakeSocket(
            fail_ports=fail_ports,
            ephemeral_port=51234,
            attempts=attempts,
        )

    monkeypatch.setattr(resolve_port.socket, "socket", fake_socket)

    warn_buf = io.StringIO()
    selected = resolve_port.resolve_backend_port(
        environ={},
        allow_ephemeral=True,
        warn_stream=warn_buf,
    )
    assert selected == 51234
    assert attempts[-1] == ("127.0.0.1", 0)
    assert "ephemeral port 51234" in warn_buf.getvalue()

    with pytest.raises(RuntimeError, match="No available port found"):
        resolve_port.resolve_backend_port(
            environ={},
            allow_ephemeral=False,
            warn_stream=io.StringIO(),
        )


def test_backend_port_env_override_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify BACKEND_PORT override, blocked fallback warning, strict mode, and empty values."""
    attempts: list[tuple[str, int]] = []
    fail_ports: dict[int, OSError] = {
        8000: _make_winerror_10013(),
        19000: OSError(errno.EADDRINUSE, "Address already in use"),
    }

    def fake_socket(*args: object, **kwargs: object) -> _FakeSocket:
        return _FakeSocket(fail_ports=fail_ports, attempts=attempts)

    monkeypatch.setattr(resolve_port.socket, "socket", fake_socket)

    # 1. Valid available BACKEND_PORT succeeds directly without warning
    warn_ok = io.StringIO()
    assert (
        resolve_port.resolve_backend_port(
            environ={"BACKEND_PORT": "29000"},
            warn_stream=warn_ok,
        )
        == 29000
    )
    assert warn_ok.getvalue() == ""

    # 2. Blocked BACKEND_PORT warns and falls back to candidates
    warn_fb = io.StringIO()
    assert (
        resolve_port.resolve_backend_port(
            environ={"BACKEND_PORT": "19000"},
            warn_stream=warn_fb,
        )
        == 18000
    )
    assert "BACKEND_PORT=19000 is unavailable" in warn_fb.getvalue()

    # 3. strict_override=True raises RuntimeError when BACKEND_PORT is unavailable
    with pytest.raises(RuntimeError, match="BACKEND_PORT=19000"):
        resolve_port.resolve_backend_port(
            environ={"BACKEND_PORT": "19000"},
            strict_override=True,
            warn_stream=io.StringIO(),
        )

    # 4. Empty or whitespace-only BACKEND_PORT is ignored cleanly
    warn_ws = io.StringIO()
    assert (
        resolve_port.resolve_backend_port(
            environ={"BACKEND_PORT": "   "},
            warn_stream=warn_ws,
        )
        == 18000
    )
    assert "selected fallback port 18000" in warn_ws.getvalue()


@pytest.mark.parametrize("bad_value", [0, -1, 65536, "not_a_port", "", "   ", True, False, 8000.5])
def test_validate_port_rejects_invalid_inputs(bad_value: object) -> None:
    """Out-of-range, non-integer, boolean, and malformed strings must raise ValueError."""
    with pytest.raises(ValueError):
        resolve_port.validate_port(bad_value)


def test_malformed_env_override_raises_value_error() -> None:
    """Non-empty malformed BACKEND_PORT must fail fast with ValueError."""
    with pytest.raises(ValueError):
        resolve_port.resolve_backend_port(environ={"BACKEND_PORT": "not_a_port"})


def test_cli_main_stdout_and_json_and_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI main() emits clean single integer or JSON on stdout and warnings/errors on stderr."""
    fail_ports: dict[int, OSError] = {8000: _make_winerror_10013()}

    def fake_socket(*args: object, **kwargs: object) -> _FakeSocket:
        return _FakeSocket(fail_ports=fail_ports)

    monkeypatch.setattr(resolve_port.socket, "socket", fake_socket)
    monkeypatch.delenv("BACKEND_PORT", raising=False)

    # Default plain output
    rc = resolve_port.main(["--candidates", "8000,18000"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out.strip() == "18000"
    assert "WARNING:" in captured.err

    # JSON output
    rc_json = resolve_port.main(["--candidates", "8000", "18001", "--json"])
    captured_json = capsys.readouterr()
    assert rc_json == 0
    parsed = json.loads(captured_json.out.strip())
    assert parsed == {
        "host": "127.0.0.1",
        "port": 18001,
        "url": "http://127.0.0.1:18001",
    }
    assert "WARNING:" in captured_json.err

    # Invalid input returns non-zero exit code with error on stderr
    for bad_arg in ("0", "-1", "65536", "not_a_port"):
        rc_bad = resolve_port.main(["--candidates", bad_arg])
        captured_bad = capsys.readouterr()
        assert rc_bad != 0
        assert captured_bad.out == ""
        assert "ERROR:" in captured_bad.err

    # --no-ephemeral returns non-zero when all candidates fail
    rc_none = resolve_port.main(["--candidates", "8000", "--no-ephemeral"])
    captured_none = capsys.readouterr()
    assert rc_none == 1
    assert captured_none.out == ""
    assert "ERROR:" in captured_none.err
