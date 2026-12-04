"""Unit Test Suite for Multimodal Document Parser with Column Layout Reconstruction,

Cross-Page Table Merging, and Multi-Sheet Multi-Level Excel Headers.
"""

from unittest.mock import patch

import docx
import openpyxl
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from backend.core.multimodal_parser import MultimodalDocumentParser, ParsedChunk
from backend.tasks.celery_app import celery_app
from backend.tasks.ingestion_tasks import async_parse_multimodal_file

# Configure Celery Task Eager mode for tests
celery_app.conf.update(
    task_always_eager=True,
    task_eager_propagates=True,
    task_store_eager_result=True,
    result_backend="cache+memory://",
)


def _create_sample_multicol_pdf(file_path):
    """Generates a synthetic PDF with two distinct text columns and markdown table syntax."""
    c = canvas.Canvas(str(file_path), pagesize=letter)
    # Page 1: multi-column format with large spaces between columns
    c.drawString(50, 750, "LeftCol Paragraph 1 Content        RightCol Heading Title")
    c.drawString(50, 730, "LeftCol Paragraph 2 Additional     RightCol Description Body")
    c.drawString(50, 710, "LeftCol Paragraph 3 Conclusion     RightCol Footer Note")

    # Add a markdown-styled table with ascii headers
    c.drawString(50, 650, "| Department | Budget_Limit | Approver |")
    c.drawString(50, 630, "| Engineering | 20000 | Zhang_Director |")
    c.drawString(50, 610, "| Marketing | 15000 | Li_Manager |")

    c.showPage()
    # Page 2: Continuation table
    c.drawString(50, 750, "| Department | Budget_Limit | Approver |")
    c.drawString(50, 730, "| Operations | 10000 | Wang_Lead |")
    c.drawString(50, 710, "| Administration | 5000 | Zhao_Lead |")
    c.showPage()
    c.save()


def _create_sample_hierarchical_excel(file_path):
    """Generates a synthetic Excel workbook with multi-sheet and merged header cells."""
    wb = openpyxl.Workbook()

    # Sheet 1: 部门采购与报销 (Multi-level header)
    ws1 = wb.active
    ws1.title = "采购报销标准"

    # Merge top row for categories
    ws1.merge_cells("A1:B1")
    ws1["A1"] = "基本信息"
    ws1.merge_cells("C1:D1")
    ws1["C1"] = "财务预算控制"

    # Row 2 sub-headers
    ws1["A2"] = "部门名称"
    ws1["B2"] = "岗位职级"
    ws1["C2"] = "单笔限额"
    ws1["D2"] = "年度总预算"

    # Row 3 & 4 data
    ws1.append(["研发部", "资深架构师", "20000", "500000"])
    ws1.append(["销售部", "大区总监", "30000", "800000"])

    # Sheet 2: 资产清单 (Second Sheet)
    ws2 = wb.create_sheet(title="IT资产清单")
    ws2.append(["资产编号", "设备型号", "领用人", "状态"])
    ws2.append(["AST-001", "MacBook Pro M3", "张三", "在用"])
    ws2.append(["AST-002", "Dell UltraSharp 4K", "李四", "闲置"])

    wb.save(str(file_path))


class TestMultimodalDocumentParser:
    """Test suite verifying PDF column reconstruction, cross-page tables, and Excel parsing."""

    def test_parsed_chunk_model(self):
        chunk = ParsedChunk(
            content="### 部门规章说明",
            chunk_type="text",
            metadata={"source": "test.pdf", "page": 1},
        )
        assert chunk.content == "### 部门规章说明"
        assert chunk.chunk_type == "text"
        assert chunk.metadata["page"] == 1

        langchain_doc = chunk.to_langchain_document()
        assert langchain_doc.page_content == "### 部门规章说明"
        assert langchain_doc.metadata["chunk_type"] == "text"
        assert langchain_doc.metadata["source"] == "test.pdf"

    def test_pdf_multicol_and_crosspage_table_parsing(self, tmp_path):
        pdf_path = tmp_path / "enterprise_policy.pdf"
        _create_sample_multicol_pdf(pdf_path)

        chunks = MultimodalDocumentParser.parse_pdf(
            pdf_path,
            detect_columns=True,
            merge_cross_page_tables=True,
        )

        assert len(chunks) >= 1
        # Verify table chunk extraction
        table_chunks = [c for c in chunks if c.chunk_type == "table"]
        assert len(table_chunks) >= 1

        first_table = table_chunks[0]
        assert "Department" in first_table.content
        assert "Budget_Limit" in first_table.content
        assert "Engineering" in first_table.content
        assert "table_meta" in first_table.metadata
        assert first_table.metadata["table_meta"]["columns"] == ["Department", "Budget_Limit", "Approver"]
        # Verify cross-page table merge
        assert first_table.metadata["table_meta"]["is_merged_cross_page"] is True
        assert first_table.metadata["table_meta"]["row_count"] == 4

    def test_excel_multisheet_and_hierarchical_headers(self, tmp_path):
        excel_path = tmp_path / "budget_and_assets.xlsx"
        _create_sample_hierarchical_excel(excel_path)

        chunks = MultimodalDocumentParser.parse_excel(excel_path, max_header_rows=2)

        assert len(chunks) == 2
        # Sheet 1 Check
        sheet1_chunk = next(c for c in chunks if c.metadata.get("sheet_name") == "采购报销标准")
        assert sheet1_chunk.chunk_type == "table"
        assert "基本信息_部门名称" in sheet1_chunk.content or "部门名称" in sheet1_chunk.content
        assert "财务预算控制_单笔限额" in sheet1_chunk.content or "单笔限额" in sheet1_chunk.content
        assert "研发部" in sheet1_chunk.content
        assert "资深架构师" in sheet1_chunk.content

        # Sheet 2 Check
        sheet2_chunk = next(c for c in chunks if c.metadata.get("sheet_name") == "IT资产清单")
        assert sheet2_chunk.chunk_type == "table"
        assert "MacBook Pro M3" in sheet2_chunk.content
        assert "AST-001" in sheet2_chunk.content

    def test_universal_parse_document_dispatch(self, tmp_path):
        # Markdown test
        md_file = tmp_path / "guide.md"
        md_file.write_text(
            "# 员工指南\n\n| 事项 | 要求 |\n|---|---|\n| 考勤 | 9:00前打卡 |\n\n这是指南详细正文内容描述段落，用于验证段落提取。",
            encoding="utf-8",
        )
        chunks = MultimodalDocumentParser.parse_document(md_file)
        assert len(chunks) >= 2
        types = [c.chunk_type for c in chunks]
        assert "table" in types
        assert "text" in types

    @patch("backend.tasks.ingestion_tasks.upsert_documents")
    def test_async_parse_multimodal_file_task(self, mock_upsert, tmp_path):
        mock_upsert.return_value = 2
        excel_path = tmp_path / "test_async_assets.xlsx"
        _create_sample_hierarchical_excel(excel_path)

        task = async_parse_multimodal_file.delay(
            file_path_str=str(excel_path),
            detect_columns=True,
            merge_cross_page_tables=True,
            index_to_vector_store=True,
            category="financial_budget",
        )

        assert task.status == "SUCCESS"
        result = task.result
        assert result["status"] == "COMPLETED"
        assert result["filename"] == "test_async_assets.xlsx"
        assert result["chunks_count"] == 2
        assert result["table_chunks_count"] == 2
        assert result["chunks_indexed"] == 2

    def test_real_pdf_table_with_merged_multiline_cells_and_two_column_layout(self, tmp_path):
        # 1. Real grid-lined PDF table with horizontal + vertical SPAN and multiline cell + prose
        pdf_table_path = tmp_path / "real_merged_table.pdf"
        styles = getSampleStyleSheet()
        doc = SimpleDocTemplate(str(pdf_table_path), pagesize=letter)
        table_data = [
            ["Department", "Approval Policy", None],
            ["Engineering", "Hardware\nRequest", "Up to 20000"],
            [None, "Software\nLicense", "Up to 10000"],
            ["IT", "", "Standard 14 days"],
        ]
        tbl = Table(table_data)
        tbl.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                    ("SPAN", (1, 0), (2, 0)),
                    ("SPAN", (0, 1), (0, 2)),
                ]
            )
        )
        elems = [
            Paragraph("Introductory policy overview before the approval table.", styles["Normal"]),
            tbl,
            Paragraph("Closing compliance verification notice after the table.", styles["Normal"]),
        ]
        doc.build(elems)

        chunks = MultimodalDocumentParser.parse_pdf(pdf_table_path)
        table_chunks = [c for c in chunks if c.chunk_type == "table"]
        text_chunks = [c for c in chunks if c.chunk_type == "text"]
        assert len(table_chunks) == 1
        t_md = table_chunks[0].content
        assert "| Department | Approval Policy | Approval Policy |" in t_md
        assert "| Engineering | Hardware Request | Up to 20000 |" in t_md
        assert "| Engineering | Software License | Up to 10000 |" in t_md
        assert "| IT |  | Standard 14 days |" in t_md
        assert table_chunks[0].metadata["table_meta"]["row_count"] == 3

        combined_prose = "\n".join(c.content for c in text_chunks)
        assert "Introductory policy overview before the approval table." in combined_prose
        assert "Closing compliance verification notice after the table." in combined_prose
        assert "Up to 20000" not in combined_prose

        # 2. Coordinate-based two-column PDF layout reordering
        col_pdf_path = tmp_path / "two_column_coords.pdf"
        c = canvas.Canvas(str(col_pdf_path), pagesize=letter)
        c.drawString(50, 740, "LeftColFirstSentence")
        c.drawString(340, 740, "RightColFirstSentence")
        c.drawString(50, 720, "LeftColSecondSentence")
        c.drawString(340, 720, "RightColSecondSentence")
        c.showPage()
        c.save()

        col_chunks = MultimodalDocumentParser.parse_pdf(col_pdf_path, detect_columns=True)
        col_text = "\n".join(ch.content for ch in col_chunks)
        assert col_text.index("LeftColSecondSentence") < col_text.index("RightColFirstSentence")

        # 3. Corrupt PDF stream raises ValueError
        try:
            MultimodalDocumentParser.parse_pdf(b"not-a-valid-pdf-stream")
            raise AssertionError("Expected ValueError on corrupt PDF")
        except ValueError:
            pass

    def test_real_docx_headings_body_order_and_merged_tables(self, tmp_path):
        docx_path = tmp_path / "enterprise_handbook.docx"
        document = docx.Document()
        document.add_heading("Enterprise Travel Policy", level=1)
        document.add_heading("Accommodation Limits", level=2)
        document.add_paragraph("Employees traveling to Tier-1 cities follow the cap table below.")

        tbl = document.add_table(rows=3, cols=3)
        tbl.cell(0, 0).text = "City Tier"
        tbl.cell(0, 1).text = "Allowance Cap"
        tbl.cell(0, 1).merge(tbl.cell(0, 2))
        tbl.cell(1, 0).text = "Tier-1"
        tbl.cell(1, 1).text = "Beijing\nShanghai"
        tbl.cell(1, 2).text = "550 CNY"
        tbl.cell(2, 0).merge(tbl.cell(1, 0))
        tbl.cell(2, 1).text = "Shenzhen"
        tbl.cell(2, 2).text = "550 CNY"

        document.add_heading("Exception Approval", level=2)
        document.add_paragraph("Over-limit stays require director sign-off prior to booking.")
        document.save(str(docx_path))

        chunks = MultimodalDocumentParser.parse_document(docx_path)
        assert len(chunks) == 3
        assert chunks[0].chunk_type == "text"
        assert "# Enterprise Travel Policy" in chunks[0].content
        assert "## Accommodation Limits" in chunks[0].content
        assert chunks[1].chunk_type == "table"
        assert chunks[1].metadata["section_path"] == "Enterprise Travel Policy > Accommodation Limits"
        assert "| City Tier | Allowance Cap | Allowance Cap |" in chunks[1].content
        assert "| Tier-1 | Beijing Shanghai | 550 CNY |" in chunks[1].content
        assert "| Tier-1 | Shenzhen | 550 CNY |" in chunks[1].content
        assert chunks[1].metadata["table_meta"]["row_count"] == 2
        assert chunks[2].chunk_type == "text"
        assert chunks[2].metadata["section_path"] == "Enterprise Travel Policy > Exception Approval"

        try:
            MultimodalDocumentParser.parse_docx(b"not-a-valid-docx-zip")
            raise AssertionError("Expected ValueError on corrupt DOCX")
        except ValueError:
            pass
