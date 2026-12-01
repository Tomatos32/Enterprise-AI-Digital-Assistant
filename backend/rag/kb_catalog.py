"""Dynamic Knowledge Base Catalog Manager for Catalog-Aware Cognitive Prompts.

Extracts compact, zero-hardcoding structural metadata (filename, title, category,
source_type, and H1/H2/sheet headings) from built-in and admin-uploaded documents,
maintains a thread-safe versioned in-memory index, prioritizes uploaded custom
documents, and strictly enforces token budgets (<= 400 tokens).
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.documents import Document

from backend.core.metrics import estimate_token_count
from backend.rag.loader import load_sample_kb_documents, load_uploaded_data_documents

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SAMPLE_KB_DIR = _PROJECT_ROOT / "docs" / "sample_kb"
DEFAULT_UPLOADED_DATA_DIR = _PROJECT_ROOT / "backend" / "data"

DEFAULT_CATALOG_TOKEN_BUDGET = 380
MAX_CATALOG_TOKEN_BUDGET = 400
_HEADING_RE = re.compile(r"^\s*(#{1,3})\s+(.+?)\s*$")
_MARKDOWN_CLEAN_RE = re.compile(r"[*`]+")
# Strip redundant long English parenthetical translations while preserving short acronyms like (ZTNA)/(SLA)/(P/M)/(LLM)
_ACRONYM_WITH_ENGLISH_RE = re.compile(
    r"([（(][A-Z0-9/+]{1,8})\s+[A-Za-z][a-z]+(?:\s+[A-Za-z0-9&.,:+-]+)*([)）])"
)
_ENGLISH_PAREN_RE = re.compile(
    r"\s*[（(](?=[A-Za-z0-9\s/&.,:+-]*[a-z]{2,})[A-Za-z0-9\s/&.,:+-]{8,}[)）]"
)


@dataclass
class KBCatalogEntry:
    """Compact structural summary for a single knowledge base document."""

    filename: str
    title: str
    category: str = "GENERAL"
    source_type: str = "builtin"
    headings: List[str] = field(default_factory=list)


def _clean_label(raw: str, max_len: int = 36) -> str:
    """Normalizes headings/titles into compact single-line labels."""
    text = _MARKDOWN_CLEAN_RE.sub("", str(raw or "")).strip()
    text = text.rstrip("#").strip()
    text = _ACRONYM_WITH_ENGLISH_RE.sub(r"\1\2", text)
    text = _ENGLISH_PAREN_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[:max_len].rstrip()
    return text


def _safe_uploaded_category_overrides() -> Dict[str, str]:
    """Fetches admin-assigned uploaded category overrides from ledger without hard failure."""
    try:
        from backend.core.knowledge_ledger import get_uploaded_documents_map

        doc_map = get_uploaded_documents_map()
        overrides: Dict[str, str] = {}
        for filename, entry in doc_map.items():
            cat = entry.get("category")
            if isinstance(cat, str) and cat.strip():
                overrides[str(filename)] = cat.strip().upper()
        return overrides
    except Exception as exc:
        logger.debug("[KBCatalog] Uploaded category overrides unavailable: %s", exc)
        return {}


def _extract_doc_structure(
    doc: Document,
    *,
    default_source_type: str = "builtin",
) -> Tuple[Tuple[str, str], str, str, str, List[str]]:
    """Extracts (key, title, category, source_type, headings) from a LangChain Document."""
    meta = getattr(doc, "metadata", None) or {}
    raw_filename = meta.get("filename") or Path(str(meta.get("source") or "unknown")).name
    filename = str(raw_filename or "unknown").strip() or "unknown"

    raw_src_type = str(meta.get("source_type") or default_source_type).strip().lower()
    source_type = "uploaded" if raw_src_type == "uploaded" else "builtin"

    raw_cat = str(meta.get("category") or "GENERAL").strip().upper()
    category = raw_cat or "GENERAL"

    content = str(getattr(doc, "page_content", "") or "")
    headings: List[str] = []
    seen_headings = set()

    def _add_heading(candidate: str) -> None:
        cleaned = _clean_label(candidate, max_len=36)
        if cleaned and cleaned not in seen_headings:
            seen_headings.add(cleaned)
            headings.append(cleaned)

    sheet_name = meta.get("sheet")
    if isinstance(sheet_name, str) and sheet_name.strip():
        _add_heading(f"Sheet:{sheet_name.strip()}")

    first_h1: Optional[str] = None
    for line in content.splitlines():
        match = _HEADING_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        heading_text = match.group(2).strip()
        is_excel_sheet = heading_text.lower().startswith("excel sheet:")
        if is_excel_sheet:
            heading_text = heading_text.split(":", 1)[1].strip()
            heading_text = f"Sheet:{heading_text}" if heading_text else ""
        cleaned_heading = _clean_label(heading_text, max_len=36)
        if not cleaned_heading:
            continue
        if level == 1 and first_h1 is None:
            first_h1 = cleaned_heading
        # Deduplicate H1 from headings so document title never occupies a heading slot
        if level >= 2 or is_excel_sheet:
            _add_heading(cleaned_heading)
        if len(headings) >= 20:
            break

    section_path = meta.get("section_path") or meta.get("section_header")
    if isinstance(section_path, str) and section_path.strip():
        for part in section_path.split(">"):
            _add_heading(part)

    raw_title = meta.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        title = _clean_label(raw_title.lstrip("#").strip(), max_len=36)
    elif first_h1:
        title = first_h1
    else:
        title = _clean_label(Path(filename).stem, max_len=36) or filename

    # For plain text / PDF files lacking markdown headings, extract concise opening topic line
    if not headings and content.strip():
        for line in content.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ">", "---", "|")):
                continue
            head_clause = re.split(r"[：:。！？!?]", stripped, maxsplit=1)[0].strip()
            candidate_heading = _clean_label(head_clause or stripped, max_len=36)
            if candidate_heading and candidate_heading != title:
                _add_heading(candidate_heading)
                break

    return (source_type, filename), title, category, source_type, headings


def _aggregate_entries(
    raw_docs: Sequence[Document],
    *,
    default_source_type: str = "builtin",
) -> List[KBCatalogEntry]:
    """Merges multi-page/multi-sheet/multi-chunk Documents into per-document catalog entries."""
    grouped: Dict[Tuple[str, str], KBCatalogEntry] = {}
    for doc in raw_docs:
        key, title, category, source_type, doc_headings = _extract_doc_structure(
            doc,
            default_source_type=default_source_type,
        )
        filename = key[1]
        existing = grouped.get(key)
        if existing is None:
            filtered_headings = [h for h in doc_headings if h != title]
            grouped[key] = KBCatalogEntry(
                filename=filename,
                title=title,
                category=category,
                source_type=source_type,
                headings=filtered_headings[:20],
            )
            continue

        if existing.category == "GENERAL" and category != "GENERAL":
            existing.category = category
        stem_clean = _clean_label(Path(filename).stem, max_len=36)
        if existing.title == stem_clean and title != stem_clean:
            existing.title = title
        seen = set(existing.headings)
        for h in doc_headings:
            if h != existing.title and h not in seen and len(existing.headings) < 20:
                seen.add(h)
                existing.headings.append(h)

    return list(grouped.values())


_HEADING_NUM_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s*")


def _format_entry_line(
    entry: KBCatalogEntry,
    max_headings: int,
    max_heading_len: Optional[int] = None,
    strip_heading_num: bool = False,
) -> str:
    """Formats a single catalog entry compactly for prompt injection."""
    tag = f"[UPLOADED|{entry.category}]" if entry.source_type == "uploaded" else f"[{entry.category}]"
    if max_headings > 0 and entry.headings:
        selected = entry.headings[:max_headings]
        if strip_heading_num:
            selected = [_HEADING_NUM_PREFIX_RE.sub("", h) or h for h in selected]
        if max_heading_len is not None and max_heading_len > 0:
            selected = [h[:max_heading_len].rstrip() if len(h) > max_heading_len else h for h in selected]
        headings_str = "/".join(selected)
        return f"- {tag} {entry.title} ({headings_str})"
    return f"- {tag} {entry.title}"


class KBCatalogManager:
    """Thread-safe Knowledge Base catalog cache with uploaded-first token budget compression."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: Dict[Tuple[str, str], KBCatalogEntry] = {}
        self._upload_order: Dict[Tuple[str, str], int] = {}
        self._upload_seq: int = 0
        self._version: int = 0
        self._estimated_tokens: int = 0
        self._updated_at: Optional[str] = None

    def _ordered_entries(self) -> Tuple[List[KBCatalogEntry], List[KBCatalogEntry]]:
        uploaded = [e for e in self._entries.values() if e.source_type == "uploaded"]
        builtin = [e for e in self._entries.values() if e.source_type != "uploaded"]
        # Newest upserted uploaded documents first so custom docs are never truncated
        uploaded.sort(
            key=lambda e: (-self._upload_order.get((e.source_type, e.filename), 0), e.filename),
        )
        builtin.sort(key=lambda e: (e.filename, e.category))
        return uploaded, builtin

    def _render_within_budget(self, max_tokens: int = DEFAULT_CATALOG_TOKEN_BUDGET) -> str:
        budget = max(40, min(int(max_tokens), MAX_CATALOG_TOKEN_BUDGET))
        uploaded, builtin = self._ordered_entries()
        if not uploaded and not builtin:
            return ""

        compression_levels: Tuple[Tuple[int, int, Optional[int], bool], ...] = (
            (4, 4, None, False),
            (4, 3, None, False),
            (3, 3, None, False),
            (4, 3, 13, True),
            (2, 3, 13, True),
            (4, 2, None, False),
            (2, 2, None, False),
            (4, 1, None, False),
            (4, 0, None, False),
            (2, 0, None, False),
            (1, 0, None, False),
            (0, 0, None, False),
        )
        for u_headings, b_headings, b_h_len, strip_num in compression_levels:
            lines = (
                [_format_entry_line(e, u_headings) for e in uploaded]
                + [
                    _format_entry_line(
                        e,
                        b_headings,
                        max_heading_len=b_h_len,
                        strip_heading_num=strip_num,
                    )
                    for e in builtin
                ]
            )
            candidate = "\n".join(lines)
            if estimate_token_count(candidate) <= budget:
                return candidate

        # Greedy packing prioritizing uploaded entries first when catalog count is large
        packed: List[str] = []
        for entry in uploaded + builtin:
            line = _format_entry_line(entry, 1 if entry.source_type == "uploaded" else 0)
            trial = "\n".join(packed + [line]) if packed else line
            if estimate_token_count(trial) <= budget:
                packed.append(line)
                continue
            compact_line = _format_entry_line(entry, 0)
            trial_compact = "\n".join(packed + [compact_line]) if packed else compact_line
            if estimate_token_count(trial_compact) <= budget:
                packed.append(compact_line)
                continue
            if not packed:
                trimmed = compact_line
                while trimmed and estimate_token_count(trimmed) > budget:
                    trimmed = trimmed[:-1].rstrip()
                if trimmed:
                    packed.append(trimmed)
            break

        return "\n".join(packed)

    def _touch_version(self) -> None:
        self._version += 1
        self._updated_at = datetime.now(timezone.utc).isoformat()
        rendered = self._render_within_budget(DEFAULT_CATALOG_TOKEN_BUDGET)
        self._estimated_tokens = estimate_token_count(rendered) if rendered else 0

    def get_status(self) -> Dict[str, Any]:
        """Returns current catalog version, counts, token estimate, and timestamp."""
        with self._lock:
            builtin_count = sum(1 for e in self._entries.values() if e.source_type != "uploaded")
            uploaded_count = sum(1 for e in self._entries.values() if e.source_type == "uploaded")
            return {
                "version": self._version,
                "doc_count": len(self._entries),
                "builtin_count": builtin_count,
                "uploaded_count": uploaded_count,
                "estimated_tokens": self._estimated_tokens,
                "updated_at": self._updated_at,
            }

    def get_prompt(self, max_tokens: int = DEFAULT_CATALOG_TOKEN_BUDGET) -> str:
        """Returns compact catalog summary within <= 400 tokens, lazy-loading on version == 0."""
        with self._lock:
            if self._version == 0:
                self.refresh()
            return self._render_within_budget(max_tokens=max_tokens)

    def get_entries(self, lazy_load: bool = True) -> List[KBCatalogEntry]:
        """Returns ordered copies of live catalog entries for catalog-aware query alignment."""
        with self._lock:
            if self._version == 0 and lazy_load:
                self.refresh()
            uploaded, builtin = self._ordered_entries()
            return [
                KBCatalogEntry(
                    filename=e.filename,
                    title=e.title,
                    category=e.category,
                    source_type=e.source_type,
                    headings=list(e.headings),
                )
                for e in (uploaded + builtin)
            ]

    def refresh(
        self,
        sample_kb_dir: Optional[Path] = None,
        uploaded_data_dir: Optional[Path] = None,
        raw_docs: Optional[Sequence[Document]] = None,
    ) -> Dict[str, Any]:
        """Rebuilds the catalog from raw_docs or disk directories."""
        if raw_docs is not None:
            entries = _aggregate_entries(raw_docs, default_source_type="builtin")
        else:
            kb_dir = sample_kb_dir if sample_kb_dir is not None else DEFAULT_SAMPLE_KB_DIR
            data_dir = uploaded_data_dir if uploaded_data_dir is not None else DEFAULT_UPLOADED_DATA_DIR
            builtin_docs = load_sample_kb_documents(kb_dir)
            overrides = _safe_uploaded_category_overrides()
            uploaded_docs = load_uploaded_data_documents(data_dir, category_overrides=overrides)
            entries = _aggregate_entries(builtin_docs + uploaded_docs, default_source_type="builtin")

        with self._lock:
            self._entries.clear()
            self._upload_order.clear()
            for entry in entries:
                key = (entry.source_type, entry.filename)
                self._entries[key] = entry
                if entry.source_type == "uploaded":
                    self._upload_seq += 1
                    self._upload_order[key] = self._upload_seq
            self._touch_version()
            return self.get_status()

    def upsert_documents(self, raw_docs: Sequence[Document]) -> Dict[str, Any]:
        """Incrementally inserts or updates catalog entries for newly indexed documents."""
        if not raw_docs:
            return self.get_status()
        entries = _aggregate_entries(raw_docs, default_source_type="uploaded")
        with self._lock:
            if self._version == 0 and not self._entries:
                # Preserve existing baseline KB entries before incremental upsert
                try:
                    builtin_docs = load_sample_kb_documents(DEFAULT_SAMPLE_KB_DIR)
                    for b_entry in _aggregate_entries(builtin_docs, default_source_type="builtin"):
                        self._entries[(b_entry.source_type, b_entry.filename)] = b_entry
                except Exception:
                    pass
            for entry in entries:
                key = (entry.source_type, entry.filename)
                self._entries[key] = entry
                if entry.source_type == "uploaded":
                    self._upload_seq += 1
                    self._upload_order[key] = self._upload_seq
            self._touch_version()
            return self.get_status()

    def remove_document(self, filename: str) -> Dict[str, Any]:
        """Removes matching filename entries from the catalog and bumps version if changed."""
        target = Path(str(filename or "")).name.strip()
        if not target:
            return self.get_status()
        with self._lock:
            keys_to_remove = [k for k in self._entries if k[1] == target]
            if not keys_to_remove:
                return self.get_status()
            for k in keys_to_remove:
                self._entries.pop(k, None)
                self._upload_order.pop(k, None)
            self._touch_version()
            return self.get_status()

    def reset(self) -> None:
        """Clears cached catalog state back to uninitialized version 0 (for test isolation)."""
        with self._lock:
            self._entries.clear()
            self._upload_order.clear()
            self._upload_seq = 0
            self._version = 0
            self._estimated_tokens = 0
            self._updated_at = None


_GLOBAL_KB_CATALOG_MANAGER = KBCatalogManager()


def get_kb_catalog_manager() -> KBCatalogManager:
    """Returns process-wide thread-safe KBCatalogManager singleton."""
    return _GLOBAL_KB_CATALOG_MANAGER


def get_kb_catalog_prompt(max_tokens: int = DEFAULT_CATALOG_TOKEN_BUDGET) -> str:
    """Returns compact dynamic catalog prompt text bounded within <= 400 tokens."""
    return _GLOBAL_KB_CATALOG_MANAGER.get_prompt(max_tokens=max_tokens)


def refresh_kb_catalog(
    sample_kb_dir: Optional[Path] = None,
    uploaded_data_dir: Optional[Path] = None,
    raw_docs: Optional[Sequence[Document]] = None,
) -> Dict[str, Any]:
    """Rebuilds the live KB catalog from raw_docs or configured directories."""
    return _GLOBAL_KB_CATALOG_MANAGER.refresh(
        sample_kb_dir=sample_kb_dir,
        uploaded_data_dir=uploaded_data_dir,
        raw_docs=raw_docs,
    )


def upsert_kb_catalog_documents(raw_docs: Sequence[Document]) -> Dict[str, Any]:
    """Incrementally updates the live KB catalog after document upload/ingestion."""
    return _GLOBAL_KB_CATALOG_MANAGER.upsert_documents(raw_docs)


def remove_kb_catalog_document(filename: str) -> Dict[str, Any]:
    """Removes a deleted document from the live KB catalog."""
    return _GLOBAL_KB_CATALOG_MANAGER.remove_document(filename)


def get_kb_catalog_status() -> Dict[str, Any]:
    """Returns live KB catalog version, document counts, and token budget usage."""
    return _GLOBAL_KB_CATALOG_MANAGER.get_status()


def reset_kb_catalog() -> None:
    """Resets the KB catalog singleton back to version 0 (test isolation)."""
    _GLOBAL_KB_CATALOG_MANAGER.reset()


__all__ = [
    "KBCatalogEntry",
    "KBCatalogManager",
    "get_kb_catalog_manager",
    "get_kb_catalog_prompt",
    "refresh_kb_catalog",
    "upsert_kb_catalog_documents",
    "remove_kb_catalog_document",
    "get_kb_catalog_status",
    "reset_kb_catalog",
]
