"""Enterprise RAG Text and Document Chunking / Splitting Engine."""

import re
from typing import Dict, List, Optional
from langchain_core.documents import Document

_HEADING_SEPARATORS = ("\n## ", "\n### ", "\n#### ")
_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_MD_TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}.*\|", re.MULTILINE)


def split_text(
    text: str,
    chunk_size: int = 500,
    chunk_overlap: int = 50,
    separators: Optional[List[str]] = None,
) -> List[str]:
    """Recursively splits a text into chunks based on semantic separators

    (Markdown headers, paragraph breaks, sentences, and punctuation).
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

    # Find the first separator present in text
    chosen_sep = ""
    for sep in seps:
        if sep == "":
            chosen_sep = ""
            break
        if sep in text:
            chosen_sep = sep
            break

    # Split using chosen separator
    if chosen_sep:
        splits = text.split(chosen_sep)
    else:
        splits = list(text)

    is_heading_sep = chosen_sep in _HEADING_SEPARATORS
    heading_prefix = chosen_sep.lstrip("\n") if is_heading_sep else ""

    # Recombine splits into chunks respecting chunk_size and chunk_overlap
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
            # Handle case where single piece itself is larger than chunk_size
            if len(effective_piece) > chunk_size:
                # Recursively split with remaining separators
                sub_seps = [sp for sp in seps if sp != chosen_sep]
                sub_chunks = split_text(effective_piece, chunk_size, chunk_overlap, sub_seps)
                chunks.extend(sub_chunks)
                current_chunk = ""
            else:
                # Avoid bleeding trailing characters from previous section across Markdown heading boundaries
                if not is_heading_sep and chunk_overlap > 0 and len(current_chunk) > chunk_overlap:
                    overlap_prefix = current_chunk[-chunk_overlap:]
                    # Try to align overlap to whitespace or punctuation boundary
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


def split_documents(
    docs: List[Document],
    chunk_size: int = 500,
    chunk_overlap: int = 50,
) -> List[Document]:
    """Splits a list of Document objects into smaller chunk Document objects,

    preserving active Markdown section breadcrumbs, table headers, and metadata.
    """
    chunked_docs: List[Document] = []

    for doc in docs:
        content = doc.page_content or ""
        meta = dict(doc.metadata) if doc.metadata else {}

        # If document is small enough, keep as single chunk
        if len(content) <= chunk_size:
            augmented_meta = meta.copy()
            augmented_meta["chunk_index"] = 0
            augmented_meta["total_chunks"] = 1
            augmented_meta["char_count"] = len(content)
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

                # Prepend table header if split occurred mid-table without repeating header row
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

            augmented_meta["char_count"] = len(final_chunk)
            chunked_docs.append(Document(page_content=final_chunk, metadata=augmented_meta))

            # Advance active heading hierarchy & active table header state sequentially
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

    return chunked_docs
