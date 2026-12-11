"""Unit and cross-codepage encoding tests for Windows launcher scripts."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
UTF8_BOM = b"\xef\xbb\xbf"

BAT_TARGETS: tuple[tuple[str, str], ...] = (
    ("start_app.bat", r"scripts\start_app.ps1"),
    ("stop_app.bat", r"scripts\stop_app.ps1"),
    ("start_demo.bat", "start_demo.ps1"),
)
PS1_FILES: tuple[str, ...] = (
    "scripts/start_app.ps1",
    "scripts/stop_app.ps1",
    "start_demo.ps1",
)


def _find_emoji_chars(text: str) -> list[tuple[int, str]]:
    """Return any system emoji / pictograph codepoints present in text."""
    hits: list[tuple[int, str]] = []
    for idx, ch in enumerate(text):
        cp = ord(ch)
        if (
            0x1F300 <= cp <= 0x1FAFF
            or 0x2600 <= cp <= 0x27BF
            or cp in (0xFE0F, 0x200D, 0x20E3)
        ):
            hits.append((idx, hex(cp)))
    return hits


def _assert_strict_crlf(raw: bytes, rel_path: str) -> None:
    """Assert file uses strict CRLF line endings with zero bare LF or bare CR."""
    assert b"\r\n" in raw, f"{rel_path} must use CRLF line endings"
    without_crlf = raw.replace(b"\r\n", b"")
    assert b"\n" not in without_crlf, f"{rel_path} contains bare LF line endings"
    assert b"\r" not in without_crlf, f"{rel_path} contains stray CR bytes"


def _run_cmd_codepage(
    codepage: int,
    inner_cmd: str,
    *,
    use_devnull: bool = False,
    creationflags: int = 0,
) -> tuple[int, str, str]:
    """Run a batch/PowerShell command inside cmd.exe under the given codepage."""
    cmd_line = f'cmd.exe /d /c "chcp {codepage} >nul && {inner_cmd}"'
    proc = subprocess.run(
        cmd_line,
        cwd=str(REPO_ROOT),
        capture_output=True,
        stdin=subprocess.DEVNULL if use_devnull else None,
        creationflags=creationflags,
        timeout=45,
    )
    stdout_text = proc.stdout.decode("utf-8", errors="strict")
    stderr_text = proc.stderr.decode("utf-8", errors="strict")
    combined = f"{stdout_text}\n{stderr_text}"
    assert "is not recognized" not in combined, (
        f"cmd.exe parser failure under chcp {codepage}: {combined}"
    )
    assert "不是内部或外部命令" not in combined, (
        f"cmd.exe Chinese parser failure under chcp {codepage}: {combined}"
    )
    return proc.returncode, stdout_text, stderr_text


def test_batch_entrypoints_strict_ascii_crlf_and_safe_delegation() -> None:
    """Batch entrypoints must be pure ASCII, CRLF, and delegate without parens."""
    for rel_path, target_ps1 in BAT_TARGETS:
        path = REPO_ROOT / rel_path
        assert path.is_file(), f"Missing batch entrypoint: {rel_path}"
        raw = path.read_bytes()
        assert not raw.startswith(UTF8_BOM), f"{rel_path} must not have UTF-8 BOM"
        non_ascii = [(i, b) for i, b in enumerate(raw) if b > 0x7F]
        assert not non_ascii, f"{rel_path} contains non-ASCII bytes: {non_ascii[:5]}"
        _assert_strict_crlf(raw, rel_path)

        text = raw.decode("ascii")
        assert not _find_emoji_chars(text), f"{rel_path} contains emoji characters"
        assert 'cd /d "%~dp0"' in text
        assert (
            "powershell.exe -NoProfile -ExecutionPolicy Bypass -File" in text
        ), f"{rel_path} must delegate via PowerShell -NoProfile -ExecutionPolicy Bypass"
        assert target_ps1 in text, f"{rel_path} must reference {target_ps1}"
        assert "exit /b %errorlevel%" in text
        assert re.search(r"(?im)^\s*if\b.*\(", text) is None, (
            f"{rel_path} must use goto labels instead of parenthesized if (...) blocks"
        )


def test_powershell_launchers_utf8_bom_crlf_and_zero_emoji() -> None:
    """PowerShell scripts must have UTF-8 BOM, CRLF, safe console UTF-8, zero emojis."""
    for rel_path in PS1_FILES:
        path = REPO_ROOT / rel_path
        assert path.is_file(), f"Missing PowerShell script: {rel_path}"
        raw = path.read_bytes()
        assert raw.startswith(UTF8_BOM), f"{rel_path} must start with UTF-8 BOM"
        _assert_strict_crlf(raw, rel_path)

        text = raw[len(UTF8_BOM) :].decode("utf-8", errors="strict")
        emoji_hits = _find_emoji_chars(text)
        assert not emoji_hits, f"{rel_path} contains emoji chars: {emoji_hits}"

        assert "UTF8Encoding($false)" in text
        assert "[Console]::OutputEncoding" in text
        assert "[Console]::InputEncoding" in text
        assert "$OutputEncoding" in text


def test_powershell_launchers_contract_invariants() -> None:
    """Verify preserved functions, flags, window titles, and ASCII child commands."""
    start_text = (REPO_ROOT / "scripts/start_app.ps1").read_text(encoding="utf-8-sig")
    for token in (
        "Resolve-BackendPort",
        "Save-BackendPortFile",
        "Invoke-LauncherMain",
        r"scripts\resolve_port.py",
        "backend_port.txt",
        "--reload-dir backend",
        "title Backend-FastAPI",
        "title Frontend-Vue3",
        "npm run dev",
        "npm run dev:dify",
        "Start-Process",
        "-WorkingDirectory",
        "-DryRun",
        "-NoPause",
        ".Trim()",
    ):
        assert token in start_text, f"scripts/start_app.ps1 missing contract: {token}"

    for line in start_text.splitlines():
        if "$BackendInner =" in line or "$FrontendInner =" in line:
            assert line.isascii(), f"Child cmd /k command template must be pure ASCII: {line}"

    stop_text = (REPO_ROOT / "scripts/stop_app.ps1").read_text(encoding="utf-8-sig")
    for token in (
        "Get-ListeningPidsForPort",
        "Stop-PortListeners",
        "Stop-TerminalWindows",
        "Get-NetTCPConnection",
        "netstat.exe",
        "backend_port.txt",
        "Backend-FastAPI*",
        "Frontend-Vue3*",
        "-DryRun",
        "-NoPause",
    ):
        assert token in stop_text, f"scripts/stop_app.ps1 missing contract: {token}"

    demo_text = (REPO_ROOT / "start_demo.ps1").read_text(encoding="utf-8-sig")
    for token in (
        "Resolve-BackendPort",
        "Save-BackendPortFile",
        "--reload-dir backend",
        "Backend-FastAPI",
        "Frontend-Vue3",
        ".Trim()",
    ):
        assert token in demo_text, f"start_demo.ps1 missing contract: {token}"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 AST parser required")
def test_powershell_51_ast_parser_zero_syntax_errors() -> None:
    """Parse all .ps1 scripts with PowerShell 5.1 AST Parser and verify zero errors."""
    paths_ps = ", ".join(f"'{(REPO_ROOT / rel).resolve()}'" for rel in PS1_FILES)
    ps_script = (
        "$results = @(); "
        f"foreach ($p in @({paths_ps})) {{ "
        "$tokens = $null; $errors = $null; "
        "$null = [System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$tokens, [ref]$errors); "
        "$results += [PSCustomObject]@{ Path = $p; Errors = @($errors).Count; Messages = @($errors | ForEach-Object { $_.Message }) } "
        "}; "
        "$results | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps_script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    parsed = json.loads(proc.stdout.decode("utf-8", errors="strict"))
    if isinstance(parsed, dict):
        parsed = [parsed]
    assert len(parsed) == len(PS1_FILES)
    for item in parsed:
        assert item["Errors"] == 0, f"PS 5.1 syntax errors in {item['Path']}: {item['Messages']}"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe required")
@pytest.mark.parametrize("codepage", [936, 65001])
def test_start_app_dry_run_cross_codepage_explicit_modes(codepage: int) -> None:
    """Verify start_app.bat -Mode 1/2 -DryRun works cleanly under chcp 936 & 65001."""
    port_file = REPO_ROOT / "logs/backend_port.txt"
    port_file_before = port_file.read_bytes() if port_file.exists() else None

    rc1, out1, _ = _run_cmd_codepage(codepage, "start_app.bat -Mode 1 -DryRun")
    assert rc1 == 0
    assert "自研沉浸式 Copilot 模式" in out1
    assert "[DRY-RUN]" in out1
    assert "title Backend-FastAPI" in out1
    assert "--reload-dir backend" in out1
    assert "title Frontend-Vue3" in out1
    assert "VITE_API_PROXY_TARGET=http://127.0.0.1:" in out1
    assert "npm run dev" in out1
    assert "npm run dev:dify" not in out1

    rc2, out2, _ = _run_cmd_codepage(codepage, "start_app.bat -Mode 2 -DryRun")
    assert rc2 == 0
    assert "Dify 托管前台模式" in out2
    assert "[DRY-RUN]" in out2
    assert "title Backend-FastAPI" in out2
    assert "--reload-dir backend" in out2
    assert "title Frontend-Vue3" in out2
    assert "npm run dev:dify" in out2

    port_file_after = port_file.read_bytes() if port_file.exists() else None
    assert port_file_after == port_file_before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe required")
@pytest.mark.parametrize("codepage", [936, 65001])
def test_start_app_dry_run_cross_codepage_piped_and_default_selection(codepage: int) -> None:
    """Verify piped stdin (with cmd.exe trailing spaces) & empty Enter default under 936/65001."""
    rc1, out1, _ = _run_cmd_codepage(codepage, "echo 1 | start_app.bat -DryRun")
    assert rc1 == 0
    assert "自研沉浸式 Copilot 模式" in out1
    assert "npm run dev" in out1
    assert "npm run dev:dify" not in out1

    rc2, out2, _ = _run_cmd_codepage(codepage, "echo 2 | start_app.bat -DryRun")
    assert rc2 == 0
    assert "Dify 托管前台模式" in out2
    assert "npm run dev:dify" in out2

    rc_default, out_default, _ = _run_cmd_codepage(codepage, "echo. | start_app.bat -DryRun")
    assert rc_default == 0
    assert "自研沉浸式 Copilot 模式" in out_default
    assert "npm run dev" in out_default


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe required")
@pytest.mark.parametrize("codepage", [936, 65001])
def test_start_app_rejects_unknown_mode_cleanly(codepage: int) -> None:
    """Verify invalid -Mode exits non-zero cleanly without parser errors."""
    rc, out, _ = _run_cmd_codepage(codepage, "start_app.bat -Mode invalid_mode -DryRun")
    assert rc != 0
    assert "未知前端启动模式" in out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe required")
@pytest.mark.parametrize("codepage", [936, 65001])
def test_stop_app_dry_run_cross_codepage(codepage: int) -> None:
    """Verify stop_app.bat -DryRun executes cleanly under chcp 936 & 65001."""
    port_file = REPO_ROOT / "logs/backend_port.txt"
    port_file_before = port_file.read_bytes() if port_file.exists() else None

    rc, out, _ = _run_cmd_codepage(codepage, "stop_app.bat -DryRun")
    assert rc == 0
    assert "正在停止前后端服务" in out
    assert "[DRY-RUN]" in out
    assert "Backend-FastAPI*" in out
    assert "Frontend-Vue3*" in out

    port_file_after = port_file.read_bytes() if port_file.exists() else None
    assert port_file_after == port_file_before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe required")
def test_powershell_launchers_safe_without_interactive_console() -> None:
    """Verify scripts do not crash when stdin is DEVNULL and window is hidden."""
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    rc_start, out_start, _ = _run_cmd_codepage(
        936,
        r"powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\start_app.ps1 -Mode 1 -DryRun -NoPause",
        use_devnull=True,
        creationflags=create_no_window,
    )
    assert rc_start == 0
    assert "[DRY-RUN]" in out_start

    rc_stop, out_stop, _ = _run_cmd_codepage(
        936,
        r"powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\stop_app.ps1 -DryRun -NoPause",
        use_devnull=True,
        creationflags=create_no_window,
    )
    assert rc_stop == 0
    assert "[DRY-RUN]" in out_stop
