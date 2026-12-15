"""Output Safety Sanitizer and Streaming PII Redaction Engine."""

import logging
import re
from typing import Any, Dict, List, Optional, Pattern, Tuple

logger = logging.getLogger(__name__)


def _mask_bank_card(match: re.Match) -> str:
    """Mask bank card numbers, preserving first 4 and last 4 digits."""
    card = match.group(0)
    prefix = card[:4]
    suffix = card[-4:]
    masked_len = len(card) - 8
    return f"{prefix}{'*' * masked_len}{suffix}"


def _mask_api_key(match: re.Match) -> str:
    """Mask API key (sk-...), preserving prefix and masking secret token."""
    key = match.group(0)
    return f"sk-{'*' * min(20, len(key) - 3)}"


def _mask_bearer_token(match: re.Match) -> str:
    """Mask HTTP Bearer token."""
    return "Bearer ********************"


# PII Regex Rules: (Category, Regex Pattern, Replacement / Function)
PII_RULES: List[Tuple[str, re.Pattern, Any]] = [
    # 1. Chinese Mobile Phone (11 digits: 13x - 19x) -> 138****5678
    (
        "PHONE_NUMBER",
        re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)"),
        r"\g<1>****\g<3>",
    ),
    # 2. Chinese National Resident ID (18 digits) -> 110101********2345
    (
        "CHINESE_ID_CARD",
        re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)"),
        r"\g<1>********\g<2>",
    ),
    # 3. Bank Card (16 to 19 digits) -> 6222************1234
    (
        "BANK_CARD",
        re.compile(r"(?<!\d)([1-9]\d{3})(\d{8,11})(\d{4})(?!\d)"),
        _mask_bank_card,
    ),
    # 4. OpenAI / Cloud API Keys (e.g. sk-...) -> sk-********************
    (
        "API_SECRET_KEY",
        re.compile(r"\b(sk-[a-zA-Z0-9]{20,})\b"),
        _mask_api_key,
    ),
    # 5. Bearer Tokens -> Bearer ********************
    (
        "BEARER_TOKEN",
        re.compile(r"\bBearer\s+[a-zA-Z0-9_\-\.]{25,}\b"),
        _mask_bearer_token,
    ),
    # 6. Email Addresses -> t***@domain.com
    (
        "EMAIL_ADDRESS",
        re.compile(r"(?i)\b([a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]*@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)\b"),
        r"\g<1>***@\g<2>",
    ),
]


def sanitize_text(text: str) -> str:
    """
    Sanitizes plain text by masking all PII patterns (Phone, ID, Bank Card, Keys).
    Pure function, safe for batch strings.
    """
    if not text or not isinstance(text, str):
        return text

    sanitized = text
    for _, pattern, repl in PII_RULES:
        if callable(repl):
            sanitized = pattern.sub(repl, sanitized)
        else:
            sanitized = pattern.sub(repl, sanitized)

    return sanitized


def sanitize_text_detailed(text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Sanitizes text and returns the masked string along with audit records of masked entities.
    """
    if not text or not isinstance(text, str):
        return text, []

    audit_logs: List[Dict[str, Any]] = []
    sanitized = text

    for category, pattern, repl in PII_RULES:
        matches = pattern.finditer(sanitized)
        for m in matches:
            audit_logs.append({
                "category": category,
                "raw_match": m.group(0),
                "start": m.start(),
                "end": m.end(),
            })
        if callable(repl):
            sanitized = pattern.sub(repl, sanitized)
        else:
            sanitized = pattern.sub(repl, sanitized)

    return sanitized, audit_logs


_NUMERIC_CANDIDATE_RE = re.compile(r"^[1-9]\d{0,18}$")
_ID_X_CANDIDATE_RE = re.compile(r"^[1-9]\d{16}[Xx]$")
_API_KEY_CANDIDATE_RE = re.compile(r"^sk-[a-zA-Z0-9]*$")
_BEARER_CANDIDATE_RE = re.compile(r"^Bearer\s+(?:[a-zA-Z0-9_\-\.]+)?$")
_EMAIL_CANDIDATE_RE = re.compile(r"^[a-zA-Z0-9_.+-]+(?:@[a-zA-Z0-9.-]*)?$")

_SUPPRESS_API_KEY_TAIL_RE = re.compile(r"^[a-zA-Z0-9]+")
_BEARER_OVERLONG_RE = re.compile(r"^(Bearer\s+[a-zA-Z0-9_\-\.]{24,}[a-zA-Z0-9_])([.\-]*)$")
_SUPPRESS_BEARER_BODY_RE = re.compile(r"^[a-zA-Z0-9_.\-]+")
_MID_SECRET_START_RE = re.compile(r"\b(sk-[a-zA-Z0-9]*|Bearer(?:\s+[a-zA-Z0-9_\-\.]*)?)$")


def _is_word_char(ch: str) -> bool:
    return bool(ch) and (ch.isalnum() or ch == "_")


def _is_candidate_tail(tail: str, prev: str) -> bool:
    """Returns True if `tail` can still match or extend into any PII/secret pattern."""
    if not tail:
        return False
    first = tail[0]
    if not (first.isascii() and (first.isalnum() or first in "_.+-")):
        return False

    prev_is_digit = bool(prev) and prev.isdigit()
    prev_is_word = _is_word_char(prev)

    if not prev_is_digit and "1" <= first <= "9":
        if _NUMERIC_CANDIDATE_RE.match(tail) or _ID_X_CANDIDATE_RE.match(tail):
            return True

    if not prev_is_word and first == "s":
        if tail in ("s", "sk") or _API_KEY_CANDIDATE_RE.match(tail):
            return True

    if not prev_is_word and first == "B":
        if tail in ("B", "Be", "Bea", "Bear", "Beare", "Bearer") or _BEARER_CANDIDATE_RE.match(tail):
            return True

    email_boundary_ok = (not prev_is_word) if (first.isalnum() or first == "_") else prev_is_word
    if email_boundary_ok and _EMAIL_CANDIDATE_RE.match(tail):
        return True

    return False


class StreamingSanitizer:
    """
    Stateful streaming token sanitizer with on-demand candidate lookahead.
    Emits clean text (such as Chinese prose/punctuation) with 0-character delay,
    and engages bounded lookahead only when a PII/secret candidate prefix is active.
    """

    def __init__(self, window_size: int = 32):
        """
        :param window_size: Maximum lookahead buffer size in characters for active candidates.
        """
        self.window_size = max(1, int(window_size))
        self._buffer: str = ""
        self._last_emitted_char: str = ""
        self._suppress_tail_re: Optional[Pattern[str]] = None
        self._suppress_pending_sep: str = ""

    def _sanitize_with_prev(self, text: str) -> str:
        if not text:
            return ""
        if not self._last_emitted_char:
            return sanitize_text(text)
        prefix = self._last_emitted_char
        combined = sanitize_text(prefix + text)
        if combined.startswith(prefix):
            return combined[len(prefix) :]
        return sanitize_text(text)

    def _find_candidate_start(self, buf: str) -> Optional[int]:
        if not buf:
            return None
        last = buf[-1]
        if not last.isspace() and not (last.isascii() and (last.isalnum() or last in "_.+-@")):
            return None

        for idx in range(len(buf)):
            prev = buf[idx - 1] if idx > 0 else self._last_emitted_char
            if _is_candidate_tail(buf[idx:], prev):
                return idx
        return None

    def _consume_suppressed_tail(self, chunk: str) -> Tuple[str, str]:
        if self._suppress_tail_re is _SUPPRESS_API_KEY_TAIL_RE:
            m = self._suppress_tail_re.match(chunk)
            if m is None:
                self._suppress_tail_re = None
                return "", chunk
            rest = chunk[m.end() :]
            if not rest:
                return "", ""
            self._suppress_tail_re = None
            return "", rest

        work = self._suppress_pending_sep + chunk
        self._suppress_pending_sep = ""
        if not work:
            return "", ""

        if all(c in ".-" for c in work):
            if len(work) <= 4:
                self._suppress_pending_sep = work
                return "", ""
            self._suppress_tail_re = None
            return "", work

        m = _SUPPRESS_BEARER_BODY_RE.match(work)
        if m is None:
            self._suppress_tail_re = None
            return "", work

        matched = m.group(0)
        rest = work[m.end() :]
        body = matched.rstrip(".-")
        trailing_seps = matched[len(body) :]
        if rest:
            self._suppress_tail_re = None
            return "", trailing_seps + rest

        if len(trailing_seps) > 4:
            self._suppress_tail_re = None
            return "", trailing_seps

        self._suppress_pending_sep = trailing_seps
        return "", ""

    def _find_first_closed_pii_match(self, buf: str) -> Optional[Tuple[int, int]]:
        """Finds the earliest PII/secret entity inside `buf` whose right boundary is already closed."""
        if len(buf) < 2:
            return None
        prefix = self._last_emitted_char
        combined = prefix + buf
        offset = len(prefix)

        earliest: Optional[Tuple[int, int]] = None
        best_key: Optional[Tuple[int, int, int]] = None
        for rule_idx, (category, pattern, _) in enumerate(PII_RULES):
            for m in pattern.finditer(combined):
                start = max(0, m.start() - offset)
                end = m.end() - offset
                if end <= 0 or end >= len(buf):
                    continue
                next_ch = buf[end]
                if category in ("PHONE_NUMBER", "CHINESE_ID_CARD", "BANK_CARD"):
                    if next_ch.isdigit():
                        continue
                elif category == "API_SECRET_KEY":
                    if _is_word_char(next_ch):
                        continue
                elif category == "BEARER_TOKEN":
                    if _is_word_char(next_ch) or next_ch in ".-":
                        continue
                elif category == "EMAIL_ADDRESS":
                    if next_ch.isascii() and (next_ch.isalnum() or next_ch in "_.+-"):
                        continue

                key = (start, rule_idx, -end)
                if best_key is None or key < best_key:
                    best_key = key
                    earliest = (start, end)
                break
        return earliest

    def _try_suppress_overlong_secret(self, out_parts: List[str]) -> bool:
        """Handles overlong `sk-` / `Bearer` secrets at the head of `self._buffer`."""
        prev_char = self._last_emitted_char
        prev_is_word = _is_word_char(prev_char)
        if prev_is_word:
            return False

        if (
            len(self._buffer) > max(self.window_size, 23)
            and self._buffer.startswith("sk-")
            and _API_KEY_CANDIDATE_RE.match(self._buffer)
        ):
            masked_key = f"sk-{'*' * 20}"
            out_parts.append(masked_key)
            self._last_emitted_char = "*"
            self._buffer = ""
            self._suppress_tail_re = _SUPPRESS_API_KEY_TAIL_RE
            return True

        if len(self._buffer) > max(self.window_size, 32) and self._buffer.startswith("Bearer"):
            m_bearer = _BEARER_OVERLONG_RE.match(self._buffer)
            if m_bearer is not None:
                out_parts.append("Bearer ********************")
                self._last_emitted_char = "*"
                self._suppress_pending_sep = m_bearer.group(2)
                self._buffer = ""
                self._suppress_tail_re = _SUPPRESS_BEARER_BODY_RE
                return True

        return False

    def _compute_max_lookahead(self) -> int:
        prev_char = self._last_emitted_char
        prev_is_digit = bool(prev_char) and prev_char.isdigit()
        prev_is_word = _is_word_char(prev_char)
        if "@" in self._buffer and _EMAIL_CANDIDATE_RE.match(self._buffer):
            return max(self.window_size, 256)
        is_secret_candidate = not prev_is_word and (
            (self._buffer in ("s", "sk") or bool(_API_KEY_CANDIDATE_RE.match(self._buffer)))
            or (
                self._buffer in ("B", "Be", "Bea", "Bear", "Beare", "Bearer")
                or bool(_BEARER_CANDIDATE_RE.match(self._buffer))
            )
        )
        if is_secret_candidate:
            return max(self.window_size, 33)
        is_numeric_candidate = not prev_is_digit and bool(
            _NUMERIC_CANDIDATE_RE.match(self._buffer) or _ID_X_CANDIDATE_RE.match(self._buffer)
        )
        if is_numeric_candidate:
            return max(self.window_size, 20)
        if self._buffer:
            first = self._buffer[0]
            email_boundary_ok = (not prev_is_word) if (first.isalnum() or first == "_") else prev_is_word
            if email_boundary_ok and _EMAIL_CANDIDATE_RE.match(self._buffer):
                return max(self.window_size, 65)
        return self.window_size

    def process_chunk(self, chunk: str) -> str:
        """
        Processes incoming chunk with 0-char hold on normal text and bounded
        on-demand lookahead whenever a PII/secret candidate prefix is detected.
        """
        if not chunk:
            return ""

        out_parts: List[str] = []
        if self._suppress_tail_re is not None:
            sup_prefix, chunk = self._consume_suppressed_tail(chunk)
            if sup_prefix:
                out_parts.append(sup_prefix)
                self._last_emitted_char = sup_prefix[-1]
            if not chunk:
                return "".join(out_parts)

        self._buffer += chunk
        cand_idx = self._find_candidate_start(self._buffer)
        if cand_idx is None:
            emitted = self._sanitize_with_prev(self._buffer)
            self._buffer = ""
            if emitted:
                out_parts.append(emitted)
                self._last_emitted_char = emitted[-1]
            return "".join(out_parts)

        if cand_idx > 0:
            safe_head = self._buffer[:cand_idx]
            self._buffer = self._buffer[cand_idx:]
            emitted_head = self._sanitize_with_prev(safe_head)
            if emitted_head:
                out_parts.append(emitted_head)
                self._last_emitted_char = emitted_head[-1]

        if self._try_suppress_overlong_secret(out_parts):
            return "".join(out_parts)

        while True:
            max_lookahead = self._compute_max_lookahead()
            if len(self._buffer) <= max_lookahead:
                break

            closed = self._find_first_closed_pii_match(self._buffer)
            if closed is not None:
                _, end_pos = closed
                segment = self._buffer[:end_pos]
                self._buffer = self._buffer[end_pos:]
                emitted_seg = self._sanitize_with_prev(segment)
                if emitted_seg:
                    out_parts.append(emitted_seg)
                    self._last_emitted_char = emitted_seg[-1]
                continue

            safe_cut = len(self._buffer) - max_lookahead
            mid_secret = _MID_SECRET_START_RE.search(self._buffer)
            if mid_secret is not None and mid_secret.start() > 0 and mid_secret.start() < safe_cut:
                prefix_head = self._buffer[: mid_secret.start()]
                self._buffer = self._buffer[mid_secret.start() :]
                emitted_prefix = self._sanitize_with_prev(prefix_head)
                if emitted_prefix:
                    out_parts.append(emitted_prefix)
                    self._last_emitted_char = emitted_prefix[-1]
                if self._try_suppress_overlong_secret(out_parts):
                    return "".join(out_parts)
                continue

            overflow_head = self._buffer[:safe_cut]
            self._buffer = self._buffer[safe_cut:]
            emitted_overflow = self._sanitize_with_prev(overflow_head)
            if emitted_overflow:
                out_parts.append(emitted_overflow)
                self._last_emitted_char = emitted_overflow[-1]
            break

        return "".join(out_parts)

    def flush(self) -> str:
        """
        Flushes any remaining buffer or pending punctuation at stream termination.
        """
        out_parts: List[str] = []
        if self._suppress_pending_sep:
            out_parts.append(self._suppress_pending_sep)
            self._last_emitted_char = self._suppress_pending_sep[-1]
            self._suppress_pending_sep = ""
        self._suppress_tail_re = None

        if self._buffer:
            final_chunk = self._sanitize_with_prev(self._buffer)
            self._buffer = ""
            if final_chunk:
                out_parts.append(final_chunk)
                self._last_emitted_char = final_chunk[-1]
        return "".join(out_parts)

    def reset(self) -> None:
        """Resets the internal buffer and suppression state."""
        self._buffer = ""
        self._last_emitted_char = ""
        self._suppress_tail_re = None
        self._suppress_pending_sep = ""
