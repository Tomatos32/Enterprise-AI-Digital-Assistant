"""Enterprise RAG Parent-Child & Table-Aware Document Chunking Engine."""

from functools import lru_cache
import hashlib
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.documents import Document
import tiktoken

CHUNKING_VERSION = "parent_child_v1"
DEFAULT_PARENT_CHUNK_TOKENS = 1024
DEFAULT_PARENT_OVERLAP_TOKENS = 128
DEFAULT_CHILD_CHUNK_TOKENS = 256
DEFAULT_CHILD_OVERLAP_TOKENS = 32

_HEADING_SEPARATORS = ("\n## ", "\n### ", "\n#### ")
_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_MD_TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}.*\|$")
_HTML_TABLE_OPEN_RE = re.compile(r"<table\b[^>]*>", re.IGNORECASE)
_HTML_TABLE_CLOSE_RE = re.compile(r"</table>", re.IGNORECASE)
_HTML_THEAD_RE = re.compile(r"<thead\b[^>]*>.*?</thead>", re.IGNORECASE | re.DOTALL)
_HTML_TBODY_RE = re.compile(r"<tbody\b[^>]*>(.*?)</tbody>", re.IGNORECASE | re.DOTALL)
_HTML_TR_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
_HTML_TH_RE = re.compile(r"<th\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def _get_tokenizer() -> tiktoken.Encoding:
    """Returns cached cl100k_base tiktoken encoding."""
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """Counts BPE tokens using cl100k_base with safe fallback."""
    if not text:
        return 0
    try:
        return len(_get_tokenizer().encode(text, disallowed_special=()))
    except Exception:
        return max(1, len(text) // 2)


def _derive_source_name(meta: Dict[str, Any]) -> str:
    raw = meta.get("source_file") or meta.get("filename") or meta.get("source") or "document"
    name = Path(str(raw)).name.strip()
    return name or "document"


def split_text(
    text: str,
    chunk_size: int = 500,
    chunk_overlap: int = 50,
    separators: Optional[List[str]] = None,
) -> List[str]:
    """Recursively splits text into character-bounded chunks on semantic separators.

    Preserves Markdown heading prefixes on the section chunks they introduce.
    """
    if not text or not text.strip():
        return []

    if len(text) <= chunk_size:
        return [text.strip()]

    default_separators = [
        "\n## ",
        "\n### ",
        "\n#### ",
        "\n\n",
        "\n",
        "。\n",
        "；\n",
        "。",
        "；",
        "！",
        "？",
        "; ",
        "! ",
        "? ",
        " ",
        "",
    ]
    seps = separators or default_separators

    chosen_sep = ""
    for sep in seps:
        if sep == "":
            chosen_sep = ""
            break
        if sep in text:
            chosen_sep = sep
            break

    splits = text.split(chosen_sep) if chosen_sep else list(text)
    is_heading_sep = chosen_sep in _HEADING_SEPARATORS
    heading_prefix = chosen_sep.lstrip("\n") if is_heading_sep else ""

    chunks: List[str] = []
    current_chunk = ""
    total_splits = len(splits)

    for idx, s in enumerate(splits):
        if chosen_sep == "":
            piece = s
        elif is_heading_sep:
            section_text = s if idx == 0 else (heading_prefix + s)
            if not section_text.strip():
                continue
            piece = ("\n" + section_text) if current_chunk else section_text
        else:
            piece = (s + chosen_sep) if idx < total_splits - 1 else s

        if not piece.strip():
            continue

        if len(current_chunk) + len(piece) <= chunk_size:
            current_chunk += piece
        else:
            if current_chunk.strip():
                chunks.append(current_chunk.strip())
            effective_piece = piece.strip() if is_heading_sep else piece
            if len(effective_piece) > chunk_size:
                sub_seps = [sp for sp in seps if sp != chosen_sep]
                chunks.extend(split_text(effective_piece, chunk_size, chunk_overlap, sub_seps))
                current_chunk = ""
            else:
                if not is_heading_sep and chunk_overlap > 0 and len(current_chunk) > chunk_overlap:
                    overlap_prefix = current_chunk[-chunk_overlap:]
                    boundary = max(
                        overlap_prefix.rfind("\n"),
                        overlap_prefix.rfind("。"),
                        overlap_prefix.rfind(" "),
                    )
                    if boundary != -1:
                        overlap_prefix = overlap_prefix[boundary + 1 :]
                    current_chunk = overlap_prefix + effective_piece
                else:
                    current_chunk = effective_piece

    if current_chunk.strip():
        chunks.append(current_chunk.strip())

    return chunks


def _extract_last_table_header(text: str) -> Optional[str]:
    """Detects the most recent Markdown table header + separator pair in a chunk."""
    lines = text.splitlines()
    last_header: Optional[str] = None
    for idx in range(len(lines) - 1):
        row = lines[idx].strip()
        sep_row = lines[idx + 1].strip()
        if row.startswith("|") and sep_row.startswith("|") and _MD_TABLE_SEP_RE.match(sep_row):
            last_header = f"{row}\n{sep_row}"
    return last_header


def _split_markdown_table_by_budget(
    table_text: str,
    max_tokens: int,
    overlap_rows: int = 0,
) -> List[str]:
    """Splits a Markdown table on row boundaries while repeating header + separator on every slice."""
    cleaned = table_text.strip()
    if not cleaned:
        return []
    if count_tokens(cleaned) <= max_tokens:
        return [cleaned]

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if len(lines) < 3 or not (lines[0].startswith("|") and _MD_TABLE_SEP_RE.match(lines[1])):
        return [cleaned]

    header_block = f"{lines[0]}\n{lines[1]}"
    data_rows = lines[2:]
    if not data_rows:
        return [cleaned]

    header_tokens = count_tokens(header_block)
    slices: List[str] = []
    cur_rows: List[str] = []
    cur_tokens = header_tokens

    for row in data_rows:
        row_tokens = count_tokens("\n" + row)
        if cur_rows and (cur_tokens + row_tokens > max_tokens):
            slices.append(header_block + "\n" + "\n".join(cur_rows))
            carry: List[str] = []
            if overlap_rows > 0:
                candidate_carry = cur_rows[-overlap_rows:]
                carry_tokens = sum(count_tokens("\n" + r) for r in candidate_carry)
                if header_tokens + carry_tokens + row_tokens <= max_tokens:
                    carry = candidate_carry
            cur_rows = list(carry)
            cur_tokens = header_tokens + sum(count_tokens("\n" + r) for r in cur_rows)
        cur_rows.append(row)
        cur_tokens += row_tokens

    if cur_rows:
        slices.append(header_block + "\n" + "\n".join(cur_rows))

    return slices


def _split_html_table_by_budget(html_text: str, max_tokens: int) -> List[str]:
    """Splits an oversized HTML <table> on <tr> boundaries while repeating header rows."""
    cleaned = html_text.strip()
    if not cleaned:
        return []
    if count_tokens(cleaned) <= max_tokens:
        return [cleaned]

    open_m = _HTML_TABLE_OPEN_RE.search(cleaned)
    close_m = _HTML_TABLE_CLOSE_RE.search(cleaned)
    if not open_m or not close_m or close_m.start() <= open_m.end():
        return [cleaned]

    table_open = open_m.group(0)
    inner = cleaned[open_m.end() : close_m.start()]

    thead_m = _HTML_THEAD_RE.search(inner)
    thead_html = thead_m.group(0).strip() if thead_m else ""
    body_source = (
        inner[: thead_m.start()] + inner[thead_m.end() :] if thead_m else inner
    )
    tbody_m = _HTML_TBODY_RE.search(body_source)
    has_tbody = tbody_m is not None
    rows_html_region = tbody_m.group(1) if tbody_m else body_source
    all_trs = [tr.strip() for tr in _HTML_TR_RE.findall(rows_html_region) if tr.strip()]
    if not all_trs:
        return [cleaned]

    header_tr = ""
    if not thead_html and (_HTML_TH_RE.search(all_trs[0]) or len(all_trs) > 1):
        header_tr = all_trs[0]
        data_trs = all_trs[1:]
    else:
        data_trs = all_trs

    if not data_trs:
        return [cleaned]

    def _assemble_table(rows: List[str]) -> str:
        parts = [table_open]
        if thead_html:
            parts.append(thead_html)
        if has_tbody:
            parts.append("<tbody>")
        if header_tr:
            parts.append(header_tr)
        parts.extend(rows)
        if has_tbody:
            parts.append("</tbody>")
        parts.append("</table>")
        return "\n".join(parts)

    slices: List[str] = []
    cur_trs: List[str] = []
    for tr in data_trs:
        candidate = _assemble_table([*cur_trs, tr])
        if cur_trs and count_tokens(candidate) > max_tokens:
            slices.append(_assemble_table(cur_trs))
            cur_trs = [tr]
        else:
            cur_trs.append(tr)
    if cur_trs:
        slices.append(_assemble_table(cur_trs))
    return slices


def _take_token_tail(text: str, max_tokens: int) -> str:
    """Extracts up to max_tokens from the tail of text, snapped to a clean boundary."""
    if max_tokens <= 0 or not text.strip():
        return ""
    enc = _get_tokenizer()
    toks = enc.encode(text, disallowed_special=())
    if len(toks) <= max_tokens:
        tail = text.strip()
    else:
        tail = enc.decode(toks[-max_tokens:])
    boundary = max(tail.find("\n"), tail.find("。"), tail.find(". "), tail.find(" "))
    if 0 <= boundary < len(tail) - 1:
        snapped = tail[boundary + 1 :].strip()
        if snapped:
            return snapped
    return tail.strip()


_PROSE_SPLIT_SEPS: Tuple[str, ...] = (
    "\n\n",
    "\n",
    "。\n",
    "；\n",
    "。",
    "；",
    "！",
    "？",
    ". ",
    "; ",
    "! ",
    "? ",
    " ",
)


def _split_prose_by_tokens(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
    seps: Tuple[str, ...] = _PROSE_SPLIT_SEPS,
) -> List[str]:
    """Splits prose text into token-bounded chunks with semantic separator & overlap alignment."""
    stripped = text.strip()
    if not stripped:
        return []
    if count_tokens(stripped) <= max_tokens:
        return [stripped]

    chosen_sep = ""
    chosen_idx = -1
    for idx_s, sep in enumerate(seps):
        if sep in stripped:
            chosen_sep = sep
            chosen_idx = idx_s
            break

    if not chosen_sep:
        enc = _get_tokenizer()
        toks = enc.encode(stripped, disallowed_special=())
        step = max(1, max_tokens - max(0, min(overlap_tokens, max_tokens // 2)))
        out: List[str] = []
        for start in range(0, len(toks), step):
            piece = enc.decode(toks[start : start + max_tokens]).strip()
            if piece:
                out.append(piece)
            if start + max_tokens >= len(toks):
                break
        return out

    raw_parts = stripped.split(chosen_sep)
    pieces: List[str] = []
    for idx, part in enumerate(raw_parts):
        piece = (part + chosen_sep) if idx < len(raw_parts) - 1 else part
        if piece.strip():
            pieces.append(piece)

    rem_seps = seps[chosen_idx + 1 :]
    chunks: List[str] = []
    current = ""
    for piece in pieces:
        candidate = (current + piece) if current else piece
        if count_tokens(candidate.strip()) <= max_tokens:
            current = candidate
            continue

        if current.strip():
            chunks.append(current.strip())

        if count_tokens(piece.strip()) > max_tokens:
            chunks.extend(
                _split_prose_by_tokens(
                    piece.strip(),
                    max_tokens=max_tokens,
                    overlap_tokens=overlap_tokens,
                    seps=rem_seps,
                )
            )
            current = ""
        else:
            overlap = _take_token_tail(current, overlap_tokens) if current and overlap_tokens > 0 else ""
            if overlap and count_tokens(overlap + "\n" + piece.strip()) <= max_tokens:
                current = overlap + ("\n" if "\n" not in chosen_sep else chosen_sep) + piece.lstrip()
            else:
                current = piece

    if current.strip():
        chunks.append(current.strip())

    return chunks


def _segment_structural_blocks(
    text: str,
    initial_section_path: str = "",
) -> List[Dict[str, Any]]:
    """Parses text into ordered structural blocks (heading, markdown_table, html_table, prose)."""
    lines = text.splitlines()
    n = len(lines)
    idx = 0
    active_headings: Dict[int, str] = {}
    if initial_section_path:
        for lvl_idx, part in enumerate(initial_section_path.split(" > "), start=1):
            clean_part = part.strip()
            if clean_part and lvl_idx <= 4:
                active_headings[lvl_idx] = clean_part

    def _cur_sec() -> Tuple[str, str]:
        if not active_headings:
            return initial_section_path, (
                initial_section_path.split(" > ")[-1].strip() if initial_section_path else ""
            )
        keys = sorted(active_headings)
        return " > ".join(active_headings[k] for k in keys), active_headings[keys[-1]]

    blocks: List[Dict[str, Any]] = []
    prose_buf: List[str] = []

    def _flush_prose() -> None:
        nonlocal prose_buf
        if not prose_buf:
            return
        body = "\n".join(prose_buf).strip()
        prose_buf = []
        if not body:
            return
        sec_path, sec_hdr = _cur_sec()
        # Split multi-paragraph prose cleanly by blank lines for tighter packing
        for para in re.split(r"\n\s*\n+", body):
            p_clean = para.strip()
            if p_clean:
                blocks.append(
                    {
                        "kind": "prose",
                        "text": p_clean,
                        "section_path": sec_path,
                        "section_header": sec_hdr,
                    }
                )

    while idx < n:
        raw_line = lines[idx]
        stripped = raw_line.strip()

        # 1. Markdown Heading
        m_hdr = _MD_HEADING_RE.match(stripped)
        if m_hdr:
            _flush_prose()
            lvl = len(m_hdr.group(1))
            title = m_hdr.group(2).strip()
            active_headings[lvl] = title
            for deeper in [k for k in active_headings if k > lvl]:
                del active_headings[deeper]
            sec_path, sec_hdr = _cur_sec()
            blocks.append(
                {
                    "kind": "heading",
                    "text": stripped,
                    "level": lvl,
                    "section_path": sec_path,
                    "section_header": sec_hdr,
                }
            )
            idx += 1
            continue

        # 2. Markdown Table (header line + |---| separator line)
        if (
            stripped.startswith("|")
            and idx + 1 < n
            and lines[idx + 1].strip().startswith("|")
            and _MD_TABLE_SEP_RE.match(lines[idx + 1].strip())
        ):
            _flush_prose()
            tbl_lines = [stripped, lines[idx + 1].strip()]
            idx += 2
            while idx < n and lines[idx].strip().startswith("|"):
                tbl_lines.append(lines[idx].strip())
                idx += 1
            sec_path, sec_hdr = _cur_sec()
            blocks.append(
                {
                    "kind": "markdown_table",
                    "text": "\n".join(tbl_lines),
                    "section_path": sec_path,
                    "section_header": sec_hdr,
                }
            )
            continue

        # 3. HTML Table
        if _HTML_TABLE_OPEN_RE.search(stripped):
            _flush_prose()
            html_lines = [raw_line]
            closed = bool(_HTML_TABLE_CLOSE_RE.search(stripped))
            idx += 1
            while not closed and idx < n:
                html_lines.append(lines[idx])
                if _HTML_TABLE_CLOSE_RE.search(lines[idx]):
                    closed = True
                idx += 1
            sec_path, sec_hdr = _cur_sec()
            blocks.append(
                {
                    "kind": "html_table",
                    "text": "\n".join(html_lines).strip(),
                    "section_path": sec_path,
                    "section_header": sec_hdr,
                }
            )
            continue

        prose_buf.append(raw_line)
        idx += 1

    _flush_prose()
    return blocks


def _group_headings_with_content(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Attaches leading heading lines to the following content block so headings never dangle."""
    grouped: List[Dict[str, Any]] = []
    pending_headings: List[Dict[str, Any]] = []

    for blk in blocks:
        if blk["kind"] == "heading":
            pending_headings.append(blk)
            continue

        if pending_headings:
            heading_prefix = "\n".join(h["text"] for h in pending_headings)
            if blk["kind"] in ("markdown_table", "html_table"):
                # Keep table block pure for table splitting, precede with lightweight heading unit or attach if fits
                grouped.append(
                    {
                        "kind": "prose",
                        "text": heading_prefix,
                        "section_path": pending_headings[-1]["section_path"],
                        "section_header": pending_headings[-1]["section_header"],
                        "stick_with_next": True,
                    }
                )
                grouped.append(blk)
            else:
                grouped.append(
                    {
                        "kind": blk["kind"],
                        "text": f"{heading_prefix}\n{blk['text']}",
                        "section_path": blk["section_path"] or pending_headings[-1]["section_path"],
                        "section_header": blk["section_header"] or pending_headings[-1]["section_header"],
                    }
                )
            pending_headings = []
        else:
            grouped.append(blk)

    if pending_headings:
        grouped.append(
            {
                "kind": "prose",
                "text": "\n".join(h["text"] for h in pending_headings),
                "section_path": pending_headings[-1]["section_path"],
                "section_header": pending_headings[-1]["section_header"],
            }
        )
    return grouped


def _expand_units_to_budget(
    units: List[Dict[str, Any]],
    max_tokens: int,
    overlap_tokens: int,
    table_overlap_rows: int = 0,
) -> List[Dict[str, Any]]:
    """Splits any single unit exceeding max_tokens while preserving table headers and prose overlap."""
    expanded: List[Dict[str, Any]] = []
    for unit in units:
        txt = unit["text"]
        if count_tokens(txt) <= max_tokens:
            expanded.append(unit)
            continue
        kind = unit["kind"]
        if kind == "markdown_table":
            parts = _split_markdown_table_by_budget(
                txt, max_tokens=max_tokens, overlap_rows=table_overlap_rows
            )
        elif kind == "html_table":
            parts = _split_html_table_by_budget(txt, max_tokens=max_tokens)
        else:
            parts = _split_prose_by_tokens(
                txt, max_tokens=max_tokens, overlap_tokens=overlap_tokens
            )
        for p in parts:
            expanded.append(
                {
                    "kind": kind,
                    "text": p,
                    "section_path": unit.get("section_path", ""),
                    "section_header": unit.get("section_header", ""),
                }
            )
    return expanded


def _pack_units(
    units: List[Dict[str, Any]],
    max_tokens: int,
    overlap_tokens: int,
    allow_prose_overlap: bool = True,
) -> List[Dict[str, Any]]:
    """Packs normalized structural units into chunks bounded by max_tokens."""
    if not units:
        return []

    packed: List[Dict[str, Any]] = []
    buf: List[Dict[str, Any]] = []

    def _buf_text(items: List[Dict[str, Any]]) -> str:
        return "\n\n".join(item["text"] for item in items if item["text"].strip()).strip()

    def _flush() -> None:
        nonlocal buf
        if not buf:
            return
        text = _buf_text(buf)
        if text:
            # Prefer deepest/latest non-empty section metadata from the packed units
            sec_path = ""
            sec_hdr = ""
            for item in buf:
                if item.get("section_path"):
                    sec_path = item["section_path"]
                    sec_hdr = item.get("section_header", "")
                    break
            packed.append(
                {
                    "text": text,
                    "section_path": sec_path,
                    "section_header": sec_hdr,
                    "last_section_path": next(
                        (it["section_path"] for it in reversed(buf) if it.get("section_path")),
                        "",
                    ),
                }
            )
        buf = []

    idx = 0
    while idx < len(units):
        unit = units[idx]
        # Never leave a heading-before-table isolated at chunk tail
        if unit.get("stick_with_next") and idx + 1 < len(units):
            combined_pair_tokens = count_tokens(unit["text"] + "\n" + units[idx + 1]["text"])
            cur_and_pair = _buf_text([*buf, unit, units[idx + 1]])
            if buf and count_tokens(cur_and_pair) > max_tokens and combined_pair_tokens <= max_tokens:
                _flush()

        candidate_text = _buf_text([*buf, unit])
        if not buf or count_tokens(candidate_text) <= max_tokens:
            buf.append(unit)
            idx += 1
            continue

        prev_items = list(buf)
        _flush()

        # Optional token overlap ONLY for prose units inside same section
        if (
            allow_prose_overlap
            and overlap_tokens > 0
            and unit["kind"] == "prose"
            and prev_items
            and prev_items[-1]["kind"] == "prose"
            and prev_items[-1].get("section_path") == unit.get("section_path")
        ):
            overlap_str = _take_token_tail(prev_items[-1]["text"], overlap_tokens)
            if overlap_str and count_tokens(overlap_str + "\n\n" + unit["text"]) <= max_tokens:
                buf.append(
                    {
                        "kind": "prose",
                        "text": overlap_str,
                        "section_path": unit.get("section_path", ""),
                        "section_header": unit.get("section_header", ""),
                    }
                )
        buf.append(unit)
        idx += 1

    _flush()
    return packed


def _attach_section_breadcrumb(
    chunk_text: str,
    section_path: str,
    section_header: str,
) -> str:
    """Prepends [章节路径: ...] when a chunk belongs to a section whose heading isn't in the text."""
    if not section_path:
        return chunk_text
    if section_header and section_header in chunk_text:
        return chunk_text
    if f"[章节路径: {section_path}]" in chunk_text:
        return chunk_text
    return f"[章节路径: {section_path}]\n{chunk_text}"


def _build_parent_child_chunks_for_doc(
    doc: Document,
    *,
    source_file: str,
    parent_counter_start: int,
    chunk_counter_start: int,
    parent_chunk_tokens: int,
    parent_overlap_tokens: int,
    child_chunk_tokens: int,
    child_overlap_tokens: int,
) -> Tuple[List[Document], int, int]:
    """Builds ~1024-token Parents and ~256-token Children for a single input Document."""
    content = (doc.page_content or "").strip()
    meta = dict(doc.metadata) if doc.metadata else {}
    initial_sec = str(meta.get("section_path") or meta.get("section_header") or "").strip()

    if not content:
        return [], parent_counter_start, chunk_counter_start

    raw_blocks = _segment_structural_blocks(content, initial_section_path=initial_sec)
    grouped_units = _group_headings_with_content(raw_blocks)
    parent_units = _expand_units_to_budget(
        grouped_units,
        max_tokens=parent_chunk_tokens,
        overlap_tokens=parent_overlap_tokens,
        table_overlap_rows=1,
    )
    parents = _pack_units(
        parent_units,
        max_tokens=parent_chunk_tokens,
        overlap_tokens=parent_overlap_tokens,
        allow_prose_overlap=True,
    )

    p_idx = parent_counter_start
    g_chunk_idx = chunk_counter_start
    emitted_children: List[Document] = []
    doc_chunk_idx = 0

    for parent in parents:
        parent_sec = parent["section_path"] or initial_sec
        parent_hdr = parent["section_header"] or (
            parent_sec.split(" > ")[-1].strip() if parent_sec else ""
        )
        parent_text = _attach_section_breadcrumb(parent["text"], parent_sec, parent_hdr)
        parent_tokens = count_tokens(parent_text)
        parent_hash = hashlib.md5(parent_text.encode("utf-8")).hexdigest()[:8]
        parent_id = f"{source_file}::parent_{p_idx}_{parent_hash}"
        p_idx += 1

        if parent_tokens <= child_chunk_tokens:
            child_texts = [
                {
                    "text": parent_text,
                    "section_path": parent_sec,
                    "section_header": parent_hdr,
                }
            ]
        else:
            # Reserve tokens for section breadcrumb when splitting parent into children
            prefix_budget = count_tokens(f"[章节路径: {parent_sec}]\n") if parent_sec else 0
            effective_child_budget = max(96, child_chunk_tokens - prefix_budget)
            child_blocks = _segment_structural_blocks(
                parent["text"], initial_section_path=parent_sec
            )
            child_grouped = _group_headings_with_content(child_blocks)
            child_units = _expand_units_to_budget(
                child_grouped,
                max_tokens=effective_child_budget,
                overlap_tokens=child_overlap_tokens,
                table_overlap_rows=0,
            )
            child_texts = _pack_units(
                child_units,
                max_tokens=effective_child_budget,
                overlap_tokens=child_overlap_tokens,
                allow_prose_overlap=True,
            )

        for c_idx, child_item in enumerate(child_texts):
            c_sec = child_item.get("section_path") or parent_sec
            c_hdr = child_item.get("section_header") or (
                c_sec.split(" > ")[-1].strip() if c_sec else ""
            )
            final_child_text = _attach_section_breadcrumb(child_item["text"], c_sec, c_hdr)
            child_tokens = count_tokens(final_child_text)
            c_hash = hashlib.md5(final_child_text.encode("utf-8")).hexdigest()[:8]

            c_meta = meta.copy()
            c_meta["source_file"] = source_file
            c_meta["parent_id"] = parent_id
            c_meta["parent_content"] = parent_text
            c_meta["parent_token_count"] = parent_tokens
            c_meta["child_token_count"] = child_tokens
            c_meta["token_count"] = child_tokens
            c_meta["child_index"] = c_idx
            c_meta["chunk_index"] = doc_chunk_idx
            c_meta["char_count"] = len(final_child_text)
            c_meta["chunk_id"] = f"{source_file}#chunk_{g_chunk_idx}_{c_hash}"
            c_meta["chunking_version"] = CHUNKING_VERSION
            if c_sec:
                c_meta["section_path"] = c_sec
            if c_hdr:
                c_meta["section_header"] = c_hdr

            emitted_children.append(Document(page_content=final_child_text, metadata=c_meta))
            doc_chunk_idx += 1
            g_chunk_idx += 1

    total_for_doc = len(emitted_children)
    for d in emitted_children:
        d.metadata["total_chunks"] = total_for_doc

    return emitted_children, p_idx, g_chunk_idx


def _split_documents_legacy(
    docs: List[Document],
    chunk_size: int,
    chunk_overlap: int,
) -> List[Document]:
    """Backward-compatible character-based splitting when callers pass explicit chunk_size."""
    chunked_docs: List[Document] = []
    file_parent_counters: Dict[str, int] = {}
    file_chunk_counters: Dict[str, int] = {}
    legacy_version = f"char_{chunk_size}"

    for doc in docs:
        content = doc.page_content or ""
        meta = dict(doc.metadata) if doc.metadata else {}
        source_file = _derive_source_name(meta)
        p_idx = file_parent_counters.get(source_file, 0)
        g_idx = file_chunk_counters.get(source_file, 0)

        parent_text = content.strip() if content.strip() else content
        parent_tokens = count_tokens(parent_text)
        parent_hash = hashlib.md5(parent_text.encode("utf-8")).hexdigest()[:8]
        parent_id = f"{source_file}::parent_{p_idx}_{parent_hash}"
        file_parent_counters[source_file] = p_idx + 1

        if len(content) <= chunk_size:
            augmented_meta = meta.copy()
            augmented_meta["chunk_index"] = 0
            augmented_meta["total_chunks"] = 1
            augmented_meta["char_count"] = len(content)
            augmented_meta["source_file"] = source_file
            augmented_meta["parent_id"] = parent_id
            augmented_meta["parent_content"] = parent_text
            augmented_meta["parent_token_count"] = parent_tokens
            augmented_meta["child_token_count"] = parent_tokens
            augmented_meta["token_count"] = parent_tokens
            augmented_meta["child_index"] = 0
            augmented_meta["chunking_version"] = legacy_version
            c_hash = hashlib.md5(content.encode("utf-8")).hexdigest()[:8]
            augmented_meta["chunk_id"] = f"{source_file}#chunk_{g_idx}_{c_hash}"
            file_chunk_counters[source_file] = g_idx + 1
            lines = content.splitlines()
            first_line = lines[0].strip() if lines else ""
            if first_line.startswith("#"):
                header_text = re.sub(r"^#+\s*", "", first_line)
                augmented_meta["section_header"] = header_text
                augmented_meta["section_path"] = header_text
            chunked_docs.append(Document(page_content=content, metadata=augmented_meta))
            continue

        text_chunks = split_text(content, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        total = len(text_chunks)
        active_headings: Dict[int, str] = {}
        active_table_header: Optional[str] = None

        for idx, raw_chunk in enumerate(text_chunks):
            augmented_meta = meta.copy()
            augmented_meta["chunk_index"] = idx
            augmented_meta["total_chunks"] = total
            augmented_meta["source_file"] = source_file

            lines = raw_chunk.splitlines()
            first_line = lines[0].strip() if lines else ""
            starts_with_heading = bool(_MD_HEADING_RE.match(first_line))
            final_chunk = raw_chunk

            if starts_with_heading:
                current_header = re.sub(r"^#+\s*", "", first_line)
                augmented_meta["section_header"] = current_header
                m_first = _MD_HEADING_RE.match(first_line)
                if m_first:
                    lvl_first = len(m_first.group(1))
                    parent_parts = [
                        active_headings[lvl]
                        for lvl in sorted(active_headings)
                        if lvl < lvl_first
                    ]
                    path_parts = [*parent_parts, current_header]
                    augmented_meta["section_path"] = " > ".join(path_parts)
            elif active_headings:
                breadcrumb = " > ".join(active_headings[lvl] for lvl in sorted(active_headings))
                deepest_heading = active_headings[max(active_headings)]
                augmented_meta["section_header"] = deepest_heading
                augmented_meta["section_path"] = breadcrumb

                table_prefix = ""
                if (
                    raw_chunk.lstrip().startswith("|")
                    and active_table_header
                    and not _MD_TABLE_SEP_RE.search(raw_chunk)
                ):
                    table_prefix = f"{active_table_header}\n"

                if deepest_heading not in raw_chunk:
                    final_chunk = f"[章节路径: {breadcrumb}]\n{table_prefix}{raw_chunk}"
                elif table_prefix:
                    final_chunk = f"{table_prefix}{raw_chunk}"

            c_tokens = count_tokens(final_chunk)
            c_hash = hashlib.md5(final_chunk.encode("utf-8")).hexdigest()[:8]
            augmented_meta["char_count"] = len(final_chunk)
            augmented_meta["token_count"] = c_tokens
            augmented_meta["child_token_count"] = c_tokens
            augmented_meta["child_index"] = idx
            augmented_meta["parent_id"] = parent_id
            augmented_meta["parent_content"] = parent_text
            augmented_meta["parent_token_count"] = parent_tokens
            augmented_meta["chunk_id"] = f"{source_file}#chunk_{g_idx}_{c_hash}"
            augmented_meta["chunking_version"] = legacy_version
            g_idx += 1

            chunked_docs.append(Document(page_content=final_chunk, metadata=augmented_meta))

            saw_heading = False
            for line in lines:
                m_hdr = _MD_HEADING_RE.match(line.strip())
                if m_hdr:
                    lvl = len(m_hdr.group(1))
                    title = m_hdr.group(2).strip()
                    active_headings[lvl] = title
                    for deeper in [k for k in active_headings if k > lvl]:
                        del active_headings[deeper]
                    active_table_header = None
                    saw_heading = True

            detected_tbl_hdr = _extract_last_table_header(raw_chunk)
            if detected_tbl_hdr:
                active_table_header = detected_tbl_hdr
            elif not raw_chunk.lstrip().startswith("|") and not saw_heading:
                if not any(ln.strip().startswith("|") for ln in lines):
                    active_table_header = None

        file_chunk_counters[source_file] = g_idx

    return chunked_docs


def split_documents(
    docs: List[Document],
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
    *,
    parent_chunk_tokens: int = DEFAULT_PARENT_CHUNK_TOKENS,
    parent_overlap_tokens: int = DEFAULT_PARENT_OVERLAP_TOKENS,
    child_chunk_tokens: int = DEFAULT_CHILD_CHUNK_TOKENS,
    child_overlap_tokens: int = DEFAULT_CHILD_OVERLAP_TOKENS,
    parent_child: bool = True,
) -> List[Document]:
    """Splits Document objects using Parent-Child hierarchical token splitting (default)
    or legacy char-bounded splitting when an explicit chunk_size is supplied.
    """
    if not docs:
        return []

    if chunk_size is not None or not parent_child:
        effective_size = int(chunk_size if chunk_size is not None else 500)
        effective_overlap = int(
            chunk_overlap if chunk_overlap is not None else min(50, max(0, effective_size // 5))
        )
        return _split_documents_legacy(docs, chunk_size=effective_size, chunk_overlap=effective_overlap)

    all_children: List[Document] = []
    file_parent_counters: Dict[str, int] = {}
    file_chunk_counters: Dict[str, int] = {}

    for doc in docs:
        meta = dict(doc.metadata) if doc.metadata else {}
        source_file = _derive_source_name(meta)
        p_start = file_parent_counters.get(source_file, 0)
        c_start = file_chunk_counters.get(source_file, 0)
        children, p_next, c_next = _build_parent_child_chunks_for_doc(
            doc,
            source_file=source_file,
            parent_counter_start=p_start,
            chunk_counter_start=c_start,
            parent_chunk_tokens=parent_chunk_tokens,
            parent_overlap_tokens=parent_overlap_tokens,
            child_chunk_tokens=child_chunk_tokens,
            child_overlap_tokens=child_overlap_tokens,
        )
        file_parent_counters[source_file] = p_next
        file_chunk_counters[source_file] = c_next
        all_children.extend(children)

    return all_children
