"""Enterprise Multimodal Document Parser with Column Layout Reconstruction,

Cross-Page Table Merging, and Multi-Level Excel Header Flattening.
"""

from io import BytesIO
import logging
from pathlib import Path
import re
from statistics import median
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import docx
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph
from langchain_core.documents import Document
import openpyxl
import pdfplumber
from pydantic import BaseModel, Field
import pymupdf

logger = logging.getLogger(__name__)
_MD_HEADING_LINE_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_DOCX_HEADING_STYLE_RE = re.compile(r"^(?:heading|标题)\s*(\d+)$", re.IGNORECASE)


class ParsedChunk(BaseModel):
    """Structured representation of a parsed multimodal document chunk."""

    content: str = Field(..., description="Markdown or text content of the chunk")
    chunk_type: str = Field("text", description="Type of chunk: 'text' or 'table'")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Metadata associated with the chunk")

    def to_langchain_document(self) -> Document:
        """Converts to a LangChain Document object for vector store compatibility."""
        meta = dict(self.metadata)
        meta["chunk_type"] = self.chunk_type
        return Document(page_content=self.content, metadata=meta)


class MultimodalDocumentParser:
    """Unified Multimodal Document Parser supporting PDFs, Word (.docx), and multi-sheet Excel workbooks."""

    # =========================================================================
    # 1. PDF Parsing with pdfplumber Tables, PyMuPDF Layout & Column Reorder
    # =========================================================================

    @staticmethod
    def _normalize_cell_text(val: Any) -> str:
        """Collapses internal newlines and escapes Markdown pipe delimiters."""
        if val is None:
            return ""
        collapsed = re.sub(r"\s*\n+\s*", " ", str(val)).strip()
        return collapsed.replace("|", "\\|")

    @staticmethod
    def _format_markdown_table(headers: List[str], data_rows: List[List[str]]) -> str:
        """Formats headers and rows into a clean rectangular Markdown table."""
        col_count = max(1, len(headers))
        safe_headers = [h if h else f"Col_{idx + 1}" for idx, h in enumerate(headers)]
        md_lines = [
            "| " + " | ".join(safe_headers) + " |",
            "| " + " | ".join(["---"] * col_count) + " |",
        ]
        for row in data_rows:
            padded = list(row) + [""] * max(0, col_count - len(row))
            padded = padded[:col_count]
            md_lines.append("| " + " | ".join(padded) + " |")
        return "\n".join(md_lines)

    @classmethod
    def _normalize_pdfplumber_table(cls, table_obj: Any) -> Optional[Dict[str, Any]]:
        """Extracts a pdfplumber Table while filling merged None cells via cell-bbox ownership."""
        raw_rows = table_obj.extract()
        if not raw_rows:
            return None

        num_rows = len(raw_rows)
        num_cols = max((len(r) for r in raw_rows), default=0)
        if num_cols == 0:
            return None

        grid: List[List[Optional[str]]] = [
            list(r) + [None] * (num_cols - len(r)) for r in raw_rows
        ]
        row_objs = getattr(table_obj, "rows", None) or []
        cell_bboxes: List[List[Optional[Tuple[float, float, float, float]]]] = []
        if len(row_objs) == num_rows:
            for r_obj in row_objs:
                r_cells = list(getattr(r_obj, "cells", []) or [])
                if len(r_cells) == num_cols:
                    cell_bboxes.append(r_cells)
                else:
                    cell_bboxes = []
                    break

        if cell_bboxes:
            col_bounds: List[Optional[Tuple[float, float]]] = [None] * num_cols
            row_bounds: List[Optional[Tuple[float, float]]] = [None] * num_rows
            owners: List[Tuple[Tuple[float, float, float, float], Optional[str]]] = []
            for r_idx in range(num_rows):
                for c_idx in range(num_cols):
                    bbox = cell_bboxes[r_idx][c_idx]
                    if bbox is not None:
                        owners.append((bbox, grid[r_idx][c_idx]))
                        if row_bounds[r_idx] is None:
                            row_bounds[r_idx] = (bbox[1], bbox[3])
                        if col_bounds[c_idx] is None:
                            col_bounds[c_idx] = (bbox[0], bbox[2])

            for r_idx in range(num_rows):
                for c_idx in range(num_cols):
                    if grid[r_idx][c_idx] is not None:
                        continue
                    rb = row_bounds[r_idx]
                    cb = col_bounds[c_idx]
                    if rb is not None and cb is not None:
                        xc = (cb[0] + cb[1]) / 2.0
                        yc = (rb[0] + rb[1]) / 2.0
                        for (ox0, oy0, ox1, oy1), oval in owners:
                            if (ox0 - 1.0) <= xc <= (ox1 + 1.0) and (oy0 - 1.0) <= yc <= (oy1 + 1.0):
                                grid[r_idx][c_idx] = oval
                                break

        # Fallback fill for any remaining None cells (horizontal first on row 0, vertical/left below)
        normalized_rows: List[List[str]] = []
        for r_idx in range(num_rows):
            row_vals: List[str] = []
            for c_idx in range(num_cols):
                raw_val = grid[r_idx][c_idx]
                if raw_val is None:
                    if r_idx == 0 and c_idx > 0:
                        text_val = row_vals[c_idx - 1]
                    elif r_idx > 0 and normalized_rows[r_idx - 1][c_idx]:
                        text_val = normalized_rows[r_idx - 1][c_idx]
                    elif c_idx > 0:
                        text_val = row_vals[c_idx - 1]
                    else:
                        text_val = ""
                else:
                    text_val = cls._normalize_cell_text(raw_val)
                row_vals.append(text_val)
            if any(cell for cell in row_vals):
                normalized_rows.append(row_vals)

        if not normalized_rows:
            return None

        headers = normalized_rows[0]
        data_rows = normalized_rows[1:]
        md_content = cls._format_markdown_table(headers, data_rows)
        return {
            "headers": headers,
            "rows": data_rows,
            "column_count": len(headers),
            "row_count": len(data_rows),
            "markdown": md_content,
            "bbox": tuple(getattr(table_obj, "bbox", (0.0, 0.0, 0.0, 0.0))),
        }

    @staticmethod
    def _inside_any_bbox(
        line_bbox: Sequence[float],
        table_bboxes: Sequence[Sequence[float]],
        tol: float = 1.5,
    ) -> bool:
        """Checks whether a text line's geometric center falls inside any detected table bbox."""
        if not table_bboxes:
            return False
        cx = (float(line_bbox[0]) + float(line_bbox[2])) / 2.0
        cy = (float(line_bbox[1]) + float(line_bbox[3])) / 2.0
        for tx0, ty0, tx1, ty1 in table_bboxes:
            if (float(tx0) - tol) <= cx <= (float(tx1) + tol) and (float(ty0) - tol) <= cy <= (float(ty1) + tol):
                return True
        return False

    @classmethod
    def _extract_page_lines(
        cls,
        fitz_page: Any,
        table_bboxes: Sequence[Sequence[float]],
    ) -> List[Dict[str, Any]]:
        """Extracts non-table text lines with coordinates, font sizes, and bold metadata via PyMuPDF."""
        page_dict = fitz_page.get_text("dict") or {}
        lines_out: List[Dict[str, Any]] = []
        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                bbox = line.get("bbox")
                if not bbox or cls._inside_any_bbox(bbox, table_bboxes):
                    continue
                spans = line.get("spans", [])
                text_parts: List[str] = []
                weighted_sizes: List[Tuple[float, int]] = []
                bold_chars = 0
                total_chars = 0
                for span in spans:
                    s_text = str(span.get("text") or "")
                    if not s_text:
                        continue
                    text_parts.append(s_text)
                    char_len = len(s_text.strip())
                    if char_len > 0:
                        total_chars += char_len
                        weighted_sizes.append((float(span.get("size") or 10.0), char_len))
                        if int(span.get("flags") or 0) & 16:
                            bold_chars += char_len
                line_text = "".join(text_parts).strip()
                if not line_text:
                    continue
                dominant_size = (
                    sum(sz * cnt for sz, cnt in weighted_sizes) / total_chars
                    if total_chars > 0
                    else 10.0
                )
                is_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.7
                lines_out.append(
                    {
                        "x0": float(bbox[0]),
                        "y0": float(bbox[1]),
                        "x1": float(bbox[2]),
                        "y1": float(bbox[3]),
                        "text": line_text,
                        "size": dominant_size,
                        "is_bold": is_bold,
                        "char_count": total_chars,
                    }
                )
        lines_out.sort(key=lambda ln: (round(ln["y0"], 1), round(ln["x0"], 1)))
        return lines_out

    @classmethod
    def _reorder_page_lines(
        cls,
        lines: List[Dict[str, Any]],
        page_width: float,
        detect_columns: bool = True,
    ) -> List[Dict[str, Any]]:
        """Reorders non-table lines for two-column PDFs using coordinate gaps or multi-space splits."""
        if not detect_columns or len(lines) < 2:
            return lines

        mid_x = max(100.0, page_width / 2.0)
        left_only = [ln for ln in lines if ln["x1"] <= mid_x + 12.0]
        right_only = [ln for ln in lines if ln["x0"] >= mid_x - 12.0]

        if len(left_only) >= 2 and len(right_only) >= 2:
            left_y_min = min(ln["y0"] for ln in left_only)
            left_y_max = max(ln["y1"] for ln in left_only)
            right_y_min = min(ln["y0"] for ln in right_only)
            right_y_max = max(ln["y1"] for ln in right_only)
            has_vertical_overlap = min(left_y_max, right_y_max) > max(left_y_min, right_y_min)
            if has_vertical_overlap:
                col_top = min(left_y_min, right_y_min)
                col_bot = max(left_y_max, right_y_max)
                spanning = [
                    ln for ln in lines if ln["x1"] > mid_x + 12.0 and ln["x0"] < mid_x - 12.0
                ]
                header_lines = [ln for ln in spanning if ln["y1"] <= col_top + 4.0]
                footer_lines = [ln for ln in spanning if ln["y0"] >= col_bot - 4.0]
                mid_spanning = [
                    ln
                    for ln in spanning
                    if ln not in header_lines and ln not in footer_lines
                ]
                header_lines.sort(key=lambda ln: (round(ln["y0"], 1), ln["x0"]))
                left_only.sort(key=lambda ln: (round(ln["y0"], 1), ln["x0"]))
                right_only.sort(key=lambda ln: (round(ln["y0"], 1), ln["x0"]))
                mid_spanning.sort(key=lambda ln: (round(ln["y0"], 1), ln["x0"]))
                footer_lines.sort(key=lambda ln: (round(ln["y0"], 1), ln["x0"]))
                return [*header_lines, *left_only, *mid_spanning, *right_only, *footer_lines]

        # Compatibility fallback for single-string multi-column synthetic lines (4+ spaces / tabs)
        has_inline_multi = any(
            not (ln["text"].startswith("|") and ln["text"].endswith("|"))
            and len(re.split(r"\s{4,}|\t+", ln["text"])) >= 2
            for ln in lines
        )
        if not has_inline_multi:
            return lines

        left_col: List[Dict[str, Any]] = []
        right_col: List[Dict[str, Any]] = []
        for ln in lines:
            txt = ln["text"]
            if txt.startswith("|") and txt.endswith("|"):
                left_col.append(ln)
                continue
            parts = [p.strip() for p in re.split(r"\s{4,}|\t+", txt) if p.strip()]
            if len(parts) >= 2:
                left_col.append({**ln, "text": parts[0]})
                right_col.append({**ln, "text": " ".join(parts[1:])})
            else:
                left_col.append(ln)
        return [*left_col, *right_col]

    @staticmethod
    def _decorate_heading_prefix(line: Dict[str, Any], body_size: float) -> str:
        """Applies Markdown heading prefixes based on relative font size when appropriate."""
        txt = line["text"].strip()
        if not txt or txt.startswith("#") or (txt.startswith("|") and txt.endswith("|")):
            return txt
        size = float(line.get("size") or body_size)
        is_bold = bool(line.get("is_bold"))
        if body_size <= 0:
            return txt
        if size >= body_size * 1.45 and len(txt) <= 100:
            return f"# {txt}"
        if size >= body_size * 1.22 and len(txt) <= 100:
            return f"## {txt}"
        if size >= body_size * 1.08 and is_bold and len(txt) <= 80:
            return f"### {txt}"
        return txt

    @classmethod
    def _group_lines_into_prose_segments(
        cls,
        lines: List[Dict[str, Any]],
        table_bboxes: Sequence[Sequence[float]],
        body_size: float,
    ) -> List[Dict[str, Any]]:
        """Groups non-table lines into reading-order prose segments separated by vertical table positions."""
        if not lines:
            return []

        sorted_tables = sorted(table_bboxes, key=lambda b: float(b[1]))
        # Assign each line to a vertical band between tables so reading order is preserved
        buckets: Dict[int, List[Dict[str, Any]]] = {}
        for ln in lines:
            cy = (ln["y0"] + ln["y1"]) / 2.0
            band = 0
            for t_idx, tb in enumerate(sorted_tables):
                if cy > float(tb[3]):
                    band = t_idx + 1
            buckets.setdefault(band, []).append(ln)

        segments: List[Dict[str, Any]] = []
        for band_idx in sorted(buckets.keys()):
            band_lines = buckets[band_idx]
            paragraphs: List[str] = []
            current_para: List[str] = []
            prev_ln: Optional[Dict[str, Any]] = None
            for ln in band_lines:
                decorated = cls._decorate_heading_prefix(ln, body_size)
                is_heading = bool(_MD_HEADING_LINE_RE.match(decorated))
                if prev_ln is not None:
                    line_h = max(6.0, prev_ln["y1"] - prev_ln["y0"])
                    y_gap = ln["y0"] - prev_ln["y1"]
                    col_jump = ln["y0"] + 4.0 < prev_ln["y0"]
                    if is_heading or y_gap > line_h * 0.85 or col_jump:
                        if current_para:
                            paragraphs.append("\n".join(current_para))
                            current_para = []
                current_para.append(decorated)
                if is_heading:
                    paragraphs.append("\n".join(current_para))
                    current_para = []
                prev_ln = ln
            if current_para:
                paragraphs.append("\n".join(current_para))

            seg_text = "\n\n".join(p.strip() for p in paragraphs if p.strip()).strip()
            if seg_text:
                segments.append(
                    {
                        "kind": "text",
                        "y0": band_lines[0]["y0"],
                        "text": seg_text,
                    }
                )
        return segments

    @classmethod
    def _extract_markdown_tables_from_text(cls, text: str) -> List[Dict[str, Any]]:
        """Identifies embedded tabular structures formatted with pipes or aligned columns."""
        tables = []
        lines = text.splitlines()
        current_table_lines: List[str] = []
        in_table = False

        for line in lines:
            line_str = line.strip()
            # Pipe-separated table detection
            if line_str.startswith("|") and line_str.endswith("|"):
                in_table = True
                current_table_lines.append(line_str)
            elif in_table:
                # Table ended
                if len(current_table_lines) >= 2:
                    table_obj = cls._parse_raw_markdown_table(current_table_lines)
                    if table_obj:
                        tables.append(table_obj)
                current_table_lines = []
                in_table = False

        if in_table and len(current_table_lines) >= 2:
            table_obj = cls._parse_raw_markdown_table(current_table_lines)
            if table_obj:
                tables.append(table_obj)

        return tables

    @staticmethod
    def _parse_raw_markdown_table(table_lines: List[str]) -> Optional[Dict[str, Any]]:
        """Parses a markdown table into headers, rows, and structured representation."""
        if not table_lines:
            return None

        # Filter out delimiter row (e.g. |---|---|)
        cleaned_rows = []
        for row in table_lines:
            if re.match(r"^\|(\s*:?-+:?\s*\|)+$", row.strip()):
                continue
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            cleaned_rows.append(cells)

        if not cleaned_rows:
            return None

        headers = cleaned_rows[0]
        data_rows = cleaned_rows[1:]

        # Build clean markdown table string
        md_lines = []
        md_lines.append("| " + " | ".join(headers) + " |")
        md_lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for r in data_rows:
            # Pad or truncate row to match headers count
            row_cells = r + [""] * max(0, len(headers) - len(r))
            row_cells = row_cells[: len(headers)]
            md_lines.append("| " + " | ".join(row_cells) + " |")

        md_content = "\n".join(md_lines)
        return {
            "headers": headers,
            "rows": data_rows,
            "column_count": len(headers),
            "row_count": len(data_rows),
            "markdown": md_content,
        }

    @staticmethod
    def _update_heading_state(active_headings: Dict[int, str], text: str) -> str:
        """Updates active Markdown heading hierarchy from a text block and returns current section_path."""
        for line in text.splitlines():
            m = _MD_HEADING_LINE_RE.match(line.strip())
            if m:
                lvl = len(m.group(1))
                active_headings[lvl] = m.group(2).strip()
                for deeper in [k for k in active_headings if k > lvl]:
                    del active_headings[deeper]
        if not active_headings:
            return ""
        return " > ".join(active_headings[k] for k in sorted(active_headings))

    @classmethod
    def _flush_pending_pdf_table(
        cls,
        pending_table: Optional[Dict[str, Any]],
        chunks: List[ParsedChunk],
        source_name: str,
    ) -> None:
        """Flushes an accumulated cross-page table into chunks."""
        if pending_table is None:
            return
        meta: Dict[str, Any] = {
            "source": source_name,
            "start_page": pending_table["start_page"],
            "end_page": pending_table["end_page"],
            "table_meta": {
                "columns": pending_table["headers"],
                "row_count": pending_table["row_count"],
                "is_merged_cross_page": pending_table["start_page"] != pending_table["end_page"],
            },
        }
        if pending_table.get("section_path"):
            meta["section_path"] = pending_table["section_path"]
        chunks.append(
            ParsedChunk(
                content=pending_table["markdown"],
                chunk_type="table",
                metadata=meta,
            )
        )

    @classmethod
    def parse_pdf(
        cls,
        file_input: Union[str, Path, bytes, BytesIO],
        detect_columns: bool = True,
        merge_cross_page_tables: bool = True,
        source_name: str = "document.pdf",
    ) -> List[ParsedChunk]:
        """Parses PDF using pdfplumber tables + PyMuPDF coordinate text layout & cross-page merging."""
        if isinstance(file_input, (str, Path)):
            path_obj = Path(file_input)
            if not path_obj.exists():
                raise FileNotFoundError(f"PDF file not found: {file_input}")
            source_name = path_obj.name
            pdf_bytes = path_obj.read_bytes()
        elif isinstance(file_input, bytes):
            pdf_bytes = file_input
        else:
            file_input.seek(0)
            pdf_bytes = file_input.read()

        if not pdf_bytes:
            raise ValueError(f"Empty PDF content: {source_name}")

        fitz_doc: Any = None
        plumber_doc: Any = None
        try:
            fitz_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            plumber_doc = pdfplumber.open(BytesIO(pdf_bytes))
        except Exception as exc:
            if fitz_doc is not None:
                try:
                    fitz_doc.close()
                except Exception:
                    pass
            if plumber_doc is not None:
                try:
                    plumber_doc.close()
                except Exception:
                    pass
            raise ValueError(f"Invalid or corrupted PDF '{source_name}': {exc}") from exc

        try:
            if len(fitz_doc) == 0 or len(plumber_doc.pages) == 0:
                raise ValueError(f"PDF contains zero pages: {source_name}")

            num_pages = min(len(fitz_doc), len(plumber_doc.pages))
            page_records: List[Dict[str, Any]] = []
            all_font_sizes: List[float] = []

            for page_idx in range(num_pages):
                fitz_page = fitz_doc[page_idx]
                plumber_page = plumber_doc.pages[page_idx]
                native_tables_raw = plumber_page.find_tables() or []
                native_tables: List[Dict[str, Any]] = []
                table_bboxes: List[Tuple[float, float, float, float]] = []
                for tbl in native_tables_raw:
                    norm_tbl = cls._normalize_pdfplumber_table(tbl)
                    if norm_tbl is not None:
                        native_tables.append(norm_tbl)
                        table_bboxes.append(norm_tbl["bbox"])

                raw_lines = cls._extract_page_lines(fitz_page, table_bboxes=table_bboxes)
                reordered_lines = cls._reorder_page_lines(
                    raw_lines,
                    page_width=float(fitz_page.rect.width or 612.0),
                    detect_columns=detect_columns,
                )
                for ln in reordered_lines:
                    all_font_sizes.extend([float(ln["size"])] * max(1, min(10, ln["char_count"])))

                page_records.append(
                    {
                        "page_num": page_idx + 1,
                        "tables": native_tables,
                        "table_bboxes": table_bboxes,
                        "lines": reordered_lines,
                    }
                )

            body_font_size = float(median(all_font_sizes)) if all_font_sizes else 10.0

            chunks: List[ParsedChunk] = []
            pending_table: Optional[Dict[str, Any]] = None
            active_headings: Dict[int, str] = {}

            for rec in page_records:
                page_num = rec["page_num"]
                tables_on_page: List[Dict[str, Any]] = list(rec["tables"])
                table_bboxes = rec["table_bboxes"]
                lines = rec["lines"]

                # Secondary pipe-text table fallback ONLY when 0 native vector tables exist on page
                page_items: List[Dict[str, Any]] = []
                if tables_on_page:
                    prose_segments = cls._group_lines_into_prose_segments(
                        lines, table_bboxes=table_bboxes, body_size=body_font_size
                    )
                    for seg in prose_segments:
                        page_items.append(seg)
                    for t_obj in tables_on_page:
                        page_items.append(
                            {"kind": "table", "y0": float(t_obj["bbox"][1]), "table": t_obj}
                        )
                    page_items.sort(key=lambda item: float(item["y0"]))
                else:
                    prose_segments = cls._group_lines_into_prose_segments(
                        lines, table_bboxes=[], body_size=body_font_size
                    )
                    joined_text = "\n\n".join(seg["text"] for seg in prose_segments)
                    synthetic_tables = (
                        cls._extract_markdown_tables_from_text(joined_text)
                        if joined_text
                        else []
                    )
                    if synthetic_tables:
                        remaining = joined_text
                        for st in synthetic_tables:
                            # Strip original pipe lines matching this table
                            pipe_lines = [
                                ln["text"]
                                for ln in lines
                                if ln["text"].startswith("|") and ln["text"].endswith("|")
                            ]
                            for pl in pipe_lines:
                                remaining = remaining.replace(pl, "")
                        clean_paras = [
                            p.strip()
                            for p in re.split(r"\n\s*\n+", remaining)
                            if len(p.strip()) > 15
                        ]
                        if clean_paras:
                            page_items.append(
                                {"kind": "text", "y0": 0.0, "text": "\n\n".join(clean_paras)}
                            )
                        for idx_t, st in enumerate(synthetic_tables):
                            page_items.append(
                                {"kind": "table", "y0": float(idx_t + 1), "table": st}
                            )
                    elif joined_text:
                        page_items.append({"kind": "text", "y0": 0.0, "text": joined_text})

                if not page_items:
                    continue

                # Check cross-page continuation only on the first item of the page
                if merge_cross_page_tables and pending_table is not None:
                    first_item = page_items[0]
                    if first_item["kind"] == "table":
                        ft = first_item["table"]
                        same_cols = ft["column_count"] == pending_table["column_count"]
                        same_headers = ft["headers"] == pending_table["headers"]
                        if same_cols or same_headers:
                            added_rows = (
                                list(ft["rows"])
                                if same_headers
                                else [list(ft["headers"]), *ft["rows"]]
                            )
                            pending_table["rows"].extend(added_rows)
                            pending_table["row_count"] += len(added_rows)
                            pending_table["end_page"] = page_num
                            pending_table["markdown"] = cls._format_markdown_table(
                                pending_table["headers"], pending_table["rows"]
                            )
                            page_items = page_items[1:]
                        else:
                            cls._flush_pending_pdf_table(pending_table, chunks, source_name)
                            pending_table = None
                    else:
                        cls._flush_pending_pdf_table(pending_table, chunks, source_name)
                        pending_table = None

                for item_idx, item in enumerate(page_items):
                    if item["kind"] == "text":
                        sec_path = cls._update_heading_state(active_headings, item["text"])
                        text_meta: Dict[str, Any] = {
                            "source": source_name,
                            "page": page_num,
                            "layout": "reordered_column" if detect_columns else "standard",
                        }
                        if sec_path:
                            text_meta["section_path"] = sec_path
                        chunks.append(
                            ParsedChunk(
                                content=item["text"],
                                chunk_type="text",
                                metadata=text_meta,
                            )
                        )
                    else:
                        t_data = item["table"]
                        cur_sec = (
                            " > ".join(active_headings[k] for k in sorted(active_headings))
                            if active_headings
                            else ""
                        )
                        is_last_item = item_idx == len(page_items) - 1
                        if merge_cross_page_tables and is_last_item:
                            pending_table = {
                                "headers": list(t_data["headers"]),
                                "rows": list(t_data["rows"]),
                                "column_count": t_data["column_count"],
                                "row_count": t_data["row_count"],
                                "markdown": t_data["markdown"],
                                "start_page": page_num,
                                "end_page": page_num,
                                "section_path": cur_sec,
                            }
                        else:
                            t_meta: Dict[str, Any] = {
                                "source": source_name,
                                "page": page_num,
                                "table_meta": {
                                    "columns": t_data["headers"],
                                    "row_count": t_data["row_count"],
                                    "is_merged_cross_page": False,
                                },
                            }
                            if cur_sec:
                                t_meta["section_path"] = cur_sec
                            chunks.append(
                                ParsedChunk(
                                    content=t_data["markdown"],
                                    chunk_type="table",
                                    metadata=t_meta,
                                )
                            )

            cls._flush_pending_pdf_table(pending_table, chunks, source_name)
            return chunks
        finally:
            fitz_doc.close()
            plumber_doc.close()

    # =========================================================================
    # 2. Excel Parsing with Multi-Sheet and Multi-Level Header Flattening
    # =========================================================================

    @classmethod
    def _flatten_excel_headers(cls, sheet: openpyxl.worksheet.worksheet.Worksheet, max_header_rows: int = 3) -> List[str]:
        """Inspects merged cells and top rows to construct flattened composite column names."""
        # Unroll values in top N rows
        top_rows: List[List[str]] = []
        for r_idx in range(1, min(max_header_rows + 1, sheet.max_row + 1)):
            row_vals = []
            for c_idx in range(1, sheet.max_column + 1):
                cell_val = sheet.cell(row=r_idx, column=c_idx).value
                # Check if cell is part of merged range
                for merged_range in sheet.merged_cells.ranges:
                    if (
                        merged_range.min_row <= r_idx <= merged_range.max_row
                        and merged_range.min_col <= c_idx <= merged_range.max_col
                    ):
                        # Use top-left cell value
                        cell_val = sheet.cell(
                            row=merged_range.min_row, column=merged_range.min_col
                        ).value
                        break
                row_vals.append(str(cell_val).strip() if cell_val is not None else "")
            top_rows.append(row_vals)

        if not top_rows:
            return [f"Col_{i+1}" for i in range(sheet.max_column)]

        # Determine effective header depth (rows with non-empty categories)
        flattened_headers = []
        num_cols = sheet.max_column

        for col_i in range(num_cols):
            hierarchy = []
            for row_j in range(len(top_rows)):
                val = top_rows[row_j][col_i] if col_i < len(top_rows[row_j]) else ""
                if val and val not in hierarchy:
                    hierarchy.append(val)

            if hierarchy:
                flattened_headers.append("_".join(hierarchy))
            else:
                flattened_headers.append(f"Column_{col_i + 1}")

        return flattened_headers

    @classmethod
    def parse_excel(
        cls,
        file_input: Union[str, Path, bytes, BytesIO],
        max_header_rows: int = 2,
        source_name: str = "workbook.xlsx",
    ) -> List[ParsedChunk]:
        """Parses multi-sheet Excel workbooks with merged cell and hierarchical header support."""
        if isinstance(file_input, (str, Path)):
            path_obj = Path(file_input)
            source_name = path_obj.name
            wb = openpyxl.load_workbook(str(path_obj), data_only=True)
        elif isinstance(file_input, bytes):
            wb = openpyxl.load_workbook(BytesIO(file_input), data_only=True)
        else:
            wb = openpyxl.load_workbook(file_input, data_only=True)

        chunks: List[ParsedChunk] = []

        for sheet_name in wb.sheetnames:
            sheet = wb[sheet_name]
            if sheet.max_row is None or sheet.max_row <= 0 or sheet.max_column <= 0:
                continue

            headers = cls._flatten_excel_headers(sheet, max_header_rows=max_header_rows)
            start_data_row = max_header_rows + 1

            data_rows = []
            for r_idx in range(start_data_row, sheet.max_row + 1):
                row_cells = []
                is_empty_row = True
                for c_idx in range(1, sheet.max_column + 1):
                    val = sheet.cell(row=r_idx, column=c_idx).value
                    # Check merged cell top-left value
                    for merged_range in sheet.merged_cells.ranges:
                        if (
                            merged_range.min_row <= r_idx <= merged_range.max_row
                            and merged_range.min_col <= c_idx <= merged_range.max_col
                        ):
                            val = sheet.cell(
                                row=merged_range.min_row, column=merged_range.min_col
                            ).value
                            break
                    val_str = str(val).strip() if val is not None else ""
                    if val_str:
                        is_empty_row = False
                    row_cells.append(val_str)

                if not is_empty_row:
                    data_rows.append(row_cells)

            if not data_rows:
                continue

            # Build Markdown Table representation
            md_lines = [
                f"### 工作表: {sheet_name}",
                "| " + " | ".join(headers) + " |",
                "| " + " | ".join(["---"] * len(headers)) + " |",
            ]
            for r in data_rows:
                # Pad to headers length
                padded = r + [""] * max(0, len(headers) - len(r))
                padded = padded[: len(headers)]
                md_lines.append("| " + " | ".join(padded) + " |")

            table_md = "\n".join(md_lines)
            chunks.append(
                ParsedChunk(
                    content=table_md,
                    chunk_type="table",
                    metadata={
                        "source": source_name,
                        "sheet_name": sheet_name,
                        "table_meta": {
                            "columns": headers,
                            "row_count": len(data_rows),
                            "sheet_name": sheet_name,
                        },
                    },
                )
            )

        return chunks

    # =========================================================================
    # 3. Word (.docx) Parsing with Body Order, Heading Hierarchy & Tables
    # =========================================================================

    @staticmethod
    def _detect_docx_heading_level(para: DocxParagraph) -> Optional[int]:
        """Maps Word paragraph styles or outlineLvl XML to Markdown heading level 1..4."""
        style_name = (para.style.name if para.style else "") or ""
        if style_name.strip().lower() == "title":
            return 1
        m = _DOCX_HEADING_STYLE_RE.match(style_name.strip())
        if m:
            return max(1, min(4, int(m.group(1))))

        p_pr = getattr(para._p, "pPr", None)
        if p_pr is not None:
            outline_el = p_pr.find(qn("w:outlineLvl"))
            if outline_el is not None:
                raw_lvl = outline_el.get(qn("w:val"))
                if raw_lvl is not None and str(raw_lvl).isdigit():
                    lvl = int(raw_lvl) + 1
                    if 1 <= lvl <= 4:
                        return lvl
        return None

    @classmethod
    def parse_docx(
        cls,
        file_input: Union[str, Path, bytes, BytesIO],
        source_name: str = "document.docx",
    ) -> List[ParsedChunk]:
        """Parses a .docx document preserving body order, heading hierarchy, and merged tables."""
        if isinstance(file_input, (str, Path)):
            path_obj = Path(file_input)
            if not path_obj.exists():
                raise FileNotFoundError(f"DOCX file not found: {file_input}")
            source_name = path_obj.name
            docx_bytes = path_obj.read_bytes()
        elif isinstance(file_input, bytes):
            docx_bytes = file_input
        else:
            file_input.seek(0)
            docx_bytes = file_input.read()

        if not docx_bytes:
            raise ValueError(f"Empty DOCX content: {source_name}")

        try:
            doc = docx.Document(BytesIO(docx_bytes))
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted DOCX '{source_name}': {exc}") from exc

        chunks: List[ParsedChunk] = []
        active_headings: Dict[int, str] = {}
        prose_lines: List[str] = []
        prose_section_path = ""

        def _flush_prose() -> None:
            nonlocal prose_lines, prose_section_path
            if not prose_lines:
                return
            content = "\n\n".join(prose_lines).strip()
            if content:
                meta: Dict[str, Any] = {"source": source_name}
                if prose_section_path:
                    meta["section_path"] = prose_section_path
                chunks.append(ParsedChunk(content=content, chunk_type="text", metadata=meta))
            prose_lines = []
            prose_section_path = ""

        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                para = DocxParagraph(child, doc)
                text = para.text.strip()
                if not text:
                    continue
                heading_lvl = cls._detect_docx_heading_level(para)
                if heading_lvl is not None:
                    active_headings[heading_lvl] = text
                    for deeper in [k for k in active_headings if k > heading_lvl]:
                        del active_headings[deeper]
                    sec_path = " > ".join(active_headings[k] for k in sorted(active_headings))
                    if not prose_lines:
                        prose_section_path = sec_path
                    prose_lines.append(f"{'#' * heading_lvl} {text}")
                else:
                    if not prose_lines and active_headings:
                        prose_section_path = " > ".join(
                            active_headings[k] for k in sorted(active_headings)
                        )
                    prose_lines.append(text)
            elif isinstance(child, CT_Tbl):
                _flush_prose()
                tbl = DocxTable(child, doc)
                table_rows: List[List[str]] = []
                banner_caption: Optional[str] = None
                for r_idx, row in enumerate(tbl.rows):
                    cells = list(row.cells)
                    if not cells:
                        continue
                    row_vals = [cls._normalize_cell_text(c.text) for c in cells]
                    if not any(row_vals):
                        continue
                    if (
                        r_idx == 0
                        and len(cells) > 1
                        and len({id(c._tc) for c in cells}) == 1
                        and len(tbl.rows) >= 2
                    ):
                        banner_caption = row_vals[0]
                        continue
                    table_rows.append(row_vals)

                if not table_rows:
                    if banner_caption:
                        prose_lines.append(banner_caption)
                    continue

                headers = table_rows[0]
                data_rows = table_rows[1:]
                table_md = cls._format_markdown_table(headers, data_rows)
                if banner_caption:
                    table_md = f"**{banner_caption}**\n{table_md}"

                sec_path = (
                    " > ".join(active_headings[k] for k in sorted(active_headings))
                    if active_headings
                    else ""
                )
                t_meta: Dict[str, Any] = {
                    "source": source_name,
                    "table_meta": {
                        "columns": headers,
                        "row_count": len(data_rows),
                        "is_merged_cross_page": False,
                    },
                }
                if sec_path:
                    t_meta["section_path"] = sec_path
                chunks.append(ParsedChunk(content=table_md, chunk_type="table", metadata=t_meta))

        _flush_prose()
        return chunks

    # =========================================================================
    # 4. Universal Entrypoint
    # =========================================================================

    @classmethod
    def parse_document(
        cls,
        file_path: Union[str, Path],
        detect_columns: bool = True,
        merge_cross_page_tables: bool = True,
    ) -> List[ParsedChunk]:
        """Universal document parsing entrypoint dispatching by file extension."""
        path_obj = Path(file_path)
        if not path_obj.exists():
            raise FileNotFoundError(f"Document file not found: {file_path}")

        suffix = path_obj.suffix.lower()
        if suffix == ".pdf":
            return cls.parse_pdf(
                path_obj,
                detect_columns=detect_columns,
                merge_cross_page_tables=merge_cross_page_tables,
                source_name=path_obj.name,
            )
        elif suffix == ".docx":
            return cls.parse_docx(path_obj, source_name=path_obj.name)
        elif suffix in [".xlsx", ".xls"]:
            return cls.parse_excel(path_obj, source_name=path_obj.name)
        elif suffix in [".md", ".markdown", ".txt", ".csv"]:
            content = path_obj.read_text(encoding="utf-8", errors="ignore")
            # Extract tables if present
            tables = cls._extract_markdown_tables_from_text(content)
            chunks = []
            if tables:
                for t in tables:
                    chunks.append(
                        ParsedChunk(
                            content=t["markdown"],
                            chunk_type="table",
                            metadata={
                                "source": path_obj.name,
                                "table_meta": {"columns": t["headers"], "row_count": t["row_count"]},
                            },
                        )
                    )
                # Remaining text
                clean_text = content
                for t in tables:
                    clean_text = clean_text.replace(t["markdown"], "")
                paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", clean_text) if len(p.strip()) > 15]
                for p in paragraphs:
                    chunks.append(
                        ParsedChunk(content=p, chunk_type="text", metadata={"source": path_obj.name})
                    )
            else:
                paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", content) if len(p.strip()) > 15]
                for p in paragraphs:
                    chunks.append(
                        ParsedChunk(content=p, chunk_type="text", metadata={"source": path_obj.name})
                    )
            return chunks
        else:
            # Fallback
            text = path_obj.read_text(encoding="utf-8", errors="ignore")
            return [ParsedChunk(content=text, chunk_type="text", metadata={"source": path_obj.name})]
