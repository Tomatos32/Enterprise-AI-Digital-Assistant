"""Zero-dependency TCP port probing utility for local backend startup.

Probes candidate ports using real IPv4 TCP socket binding on loopback without
SO_REUSEADDR so Windows Hyper-V/WinNAT kernel port exclusions (WinError 10013 /
WSAEACCES) and active listeners (EADDRINUSE) are detected and bypassed cleanly.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from typing import Mapping, Sequence, TextIO

DEFAULT_HOST: str = "127.0.0.1"
DEFAULT_BACKEND_PORT_CANDIDATES: tuple[int, ...] = (8000, 18000, 18001, 28000, 38000, 8080)


def validate_port(value: object) -> int:
    """Validate and normalize a TCP port number in range 1..65535."""
    if isinstance(value, bool):
        raise ValueError(f"Invalid port value (boolean is not allowed): {value!r}")
    if isinstance(value, int):
        port = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Invalid port value: empty string")
        is_neg_int = stripped.startswith("-") and stripped[1:].isdigit()
        if not stripped.isascii() or not (stripped.isdigit() or is_neg_int):
            raise ValueError(f"Invalid port value: {value!r}")
        port = int(stripped, 10)
    else:
        raise ValueError(f"Invalid port value (expected int or str): {value!r}")

    if port < 1 or port > 65535:
        raise ValueError(f"Port out of valid range (1-65535): {port}")
    return port


def is_port_available(port: int | str, host: str = DEFAULT_HOST) -> bool:
    """Attempt a real TCP bind on (host, port) without SO_REUSEADDR."""
    port_num = validate_port(port)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port_num))
        return True
    except OSError:
        return False


def probe_ephemeral_port(host: str = DEFAULT_HOST) -> int:
    """Ask the OS kernel for an available ephemeral TCP port via port 0."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        assigned = int(sock.getsockname()[1])
    return validate_port(assigned)


def parse_port_env(
    env_var: str = "BACKEND_PORT",
    environ: Mapping[str, str] | None = None,
) -> int | None:
    """Parse an optional port override from environment variables."""
    env_map = os.environ if environ is None else environ
    raw = env_map.get(env_var)
    if raw is None or not raw.strip():
        return None
    return validate_port(raw)


def resolve_backend_port(
    candidates: Sequence[int | str] = DEFAULT_BACKEND_PORT_CANDIDATES,
    host: str = DEFAULT_HOST,
    env_var: str | None = "BACKEND_PORT",
    strict_override: bool = False,
    allow_ephemeral: bool = True,
    environ: Mapping[str, str] | None = None,
    warn_stream: TextIO | None = None,
) -> int:
    """Resolve the first bindable backend TCP port in priority order."""
    validated_candidates = [validate_port(item) for item in candidates]
    stream = sys.stderr if warn_stream is None else warn_stream

    override_port = parse_port_env(env_var, environ=environ) if env_var else None
    if override_port is not None:
        if is_port_available(override_port, host=host):
            return override_port
        if strict_override:
            raise RuntimeError(f"Configured {env_var}={override_port} is unavailable on {host}.")
        print(
            f"[resolve_port] WARNING: {env_var}={override_port} is unavailable on {host}; "
            "falling back to candidate ports.",
            file=stream,
        )

    deduped: list[int] = []
    seen: set[int] = set()
    if override_port is not None:
        seen.add(override_port)
    for port in validated_candidates:
        if port not in seen:
            seen.add(port)
            deduped.append(port)

    for idx, port in enumerate(deduped):
        if is_port_available(port, host=host):
            if idx > 0 or override_port is not None:
                primary = override_port if override_port is not None else deduped[0]
                print(
                    f"[resolve_port] WARNING: Primary port {primary} is unavailable on {host}; "
                    f"selected fallback port {port}.",
                    file=stream,
                )
            return port

    if not allow_ephemeral:
        raise RuntimeError(
            f"No available port found on {host} among candidates {deduped}."
        )

    ephemeral_port = probe_ephemeral_port(host=host)
    print(
        f"[resolve_port] WARNING: All candidate ports unavailable on {host}; "
        f"selected ephemeral port {ephemeral_port}.",
        file=stream,
    )
    return ephemeral_port


def _parse_candidates_arg(raw_items: Sequence[str]) -> tuple[int, ...]:
    """Parse comma- and/or space-separated candidate port tokens."""
    parsed: list[int] = []
    for item in raw_items:
        parts = item.split(",")
        for part in parts:
            token = part.strip()
            if not token:
                raise ValueError("Candidate port list contains an empty entry.")
            parsed.append(validate_port(token))
    if not parsed:
        raise ValueError("Candidate port list cannot be empty.")
    return tuple(parsed)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for resolve_port."""
    parser = argparse.ArgumentParser(
        description="Probe and resolve an available local TCP port for FastAPI/Uvicorn.",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Loopback or interface address to bind (default: {DEFAULT_HOST}).",
    )
    parser.add_argument(
        "--candidates",
        nargs="+",
        default=None,
        help="Comma- or space-separated candidate ports in priority order.",
    )
    parser.add_argument(
        "--env-var",
        default="BACKEND_PORT",
        help="Environment variable name for port override (default: BACKEND_PORT).",
    )
    parser.add_argument(
        "--strict-override",
        action="store_true",
        help="Fail instead of falling back if the env override port is unavailable.",
    )
    parser.add_argument(
        "--no-ephemeral",
        action="store_true",
        help="Fail instead of allocating an OS ephemeral port if all candidates fail.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON object {host, port, url} to stdout instead of plain port integer.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint printing the resolved port (or JSON) to stdout."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        candidates = (
            _parse_candidates_arg(args.candidates)
            if args.candidates is not None
            else DEFAULT_BACKEND_PORT_CANDIDATES
        )
        env_var = args.env_var.strip() or None
        port = resolve_backend_port(
            candidates=candidates,
            host=args.host,
            env_var=env_var,
            strict_override=args.strict_override,
            allow_ephemeral=not args.no_ephemeral,
        )
    except ValueError as exc:
        print(f"[resolve_port] ERROR: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as exc:
        print(f"[resolve_port] ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = {
            "host": args.host,
            "port": port,
            "url": f"http://{args.host}:{port}",
        }
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
