from __future__ import annotations
import io
import sys
import time
import zipfile
from pathlib import Path

import fitz
import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

# Ensure backend root is importable
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.converters.design_formats import pdf_to_svg
from app.converters.forward import convert_to_pdf
from app.converters.inspector import inspect_document
from app.converters.reverse import convert_pdf_to_doc
from app.main import app
from app.models import ConversionOptions


# ---------------------------------------------------------------------------
# Fixture helpers to synthesize rich styled test documents
# ---------------------------------------------------------------------------

def _create_styled_docx(path: Path) -> Path:
    doc = Document()

    # Set colored page background (#F0F4F8) + displayBackgroundShape
    bg = OxmlElement("w:background")
    bg.set(qn("w:color"), "F0F4F8")
    doc.element.insert(0, bg)
    disp = OxmlElement("w:displayBackgroundShape")
    doc.settings.element.append(disp)

    # Heading with custom font, size, bold, color
    p1 = doc.add_paragraph()
    r1 = p1.add_run("DocMorph Studio Quarterly Report")
    r1.font.name = "Georgia"
    r1.font.size = Pt(18.5)
    r1.bold = True
    r1.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)

    # Body paragraph with italic, colored text, and yellow highlighted run
    p2 = doc.add_paragraph()
    r2a = p2.add_run("Executive Summary: ")
    r2a.font.name = "Calibri"
    r2a.font.size = Pt(11.5)
    r2a.bold = True
    r2a.italic = True
    r2a.font.color.rgb = RGBColor(0xB9, 0x1C, 0x1C)

    r2b = p2.add_run("Revenue increased by 24% across all regions.")
    r2b.font.name = "Calibri"
    r2b.font.size = Pt(11.5)
    r2b.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
    rPr = r2b._r.get_or_add_rPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), "FEF08A")
    rPr.append(shd)

    # Table with shaded header
    tbl = doc.add_table(rows=2, cols=2)
    headers = ["Metric", "Result"]
    values = ["Conversion Fidelity", "98.5%"]
    for c_i, htxt in enumerate(headers):
        cell = tbl.cell(0, c_i)
        tcPr = cell._tc.get_or_add_tcPr()
        cshd = OxmlElement("w:shd")
        cshd.set(qn("w:val"), "clear")
        cshd.set(qn("w:color"), "auto")
        cshd.set(qn("w:fill"), "1E3A8A")
        tcPr.append(cshd)
        run = cell.paragraphs[0].add_run(htxt)
        run.font.name = "Calibri"
        run.font.size = Pt(11)
        run.bold = True
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    for c_i, vtxt in enumerate(values):
        cell = tbl.cell(1, c_i)
        run = cell.paragraphs[0].add_run(vtxt)
        run.font.name = "Calibri"
        run.font.size = Pt(10.5)
        run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    doc.save(str(path))
    return path


def _create_styled_pdf(path: Path) -> Path:
    """Create a rich multi-color/background PDF with table, highlight rect, and custom fonts/sizes."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # Full page soft cream background (#FAF5EB)
    page.draw_rect(page.rect, color=None, fill=(250 / 255, 245 / 255, 235 / 255))

    # Title in deep indigo (#1E3A8A)
    page.insert_text(
        fitz.Point(56, 80),
        "Styled Architecture Brief",
        fontname="helv",
        fontsize=20.0,
        color=(30 / 255, 58 / 255, 138 / 255),
    )

    # Inline yellow highlight box (#FEF08A) behind crimson text (#B91C1C)
    hl_rect = fitz.Rect(54, 108, 360, 132)
    page.draw_rect(hl_rect, color=None, fill=(254 / 255, 240 / 255, 138 / 255))
    page.insert_text(
        fitz.Point(58, 125),
        "Highlighted critical status: Active",
        fontname="tiro",
        fontsize=12.5,
        color=(185 / 255, 28 / 255, 28 / 255),
    )

    # Regular body paragraph
    page.insert_text(
        fitz.Point(56, 165),
        "Standard paragraph preserving exact font size and color metrics.",
        fontname="helv",
        fontsize=11.5,
        color=(15 / 255, 23 / 255, 42 / 255),
    )

    # Draw a 2x2 table with shaded header (#3B5BDB)
    # Header row
    page.draw_rect(fitz.Rect(56, 200, 260, 228), color=(0.2, 0.2, 0.2), fill=(59 / 255, 91 / 255, 219 / 255), width=0.8)
    page.draw_rect(fitz.Rect(260, 200, 480, 228), color=(0.2, 0.2, 0.2), fill=(59 / 255, 91 / 255, 219 / 255), width=0.8)
    page.insert_text(fitz.Point(64, 218), "Component", fontname="hebo", fontsize=11.0, color=(1, 1, 1))
    page.insert_text(fitz.Point(268, 218), "Status", fontname="hebo", fontsize=11.0, color=(1, 1, 1))

    # Data row
    page.draw_rect(fitz.Rect(56, 228, 260, 256), color=(0.4, 0.4, 0.4), fill=(1, 1, 1), width=0.8)
    page.draw_rect(fitz.Rect(260, 228, 480, 256), color=(0.4, 0.4, 0.4), fill=(1, 1, 1), width=0.8)
    page.insert_text(fitz.Point(64, 246), "Vector Engine", fontname="helv", fontsize=10.5, color=(0.06, 0.09, 0.16))
    page.insert_text(fitz.Point(268, 246), "Verified", fontname="helv", fontsize=10.5, color=(0.06, 0.45, 0.25))

    doc.save(str(path))
    doc.close()
    return path


def _create_scanned_pdf(path: Path) -> Path:
    """Create an image-only PDF (no selectable text) for OCR verification."""
    img = Image.new("RGB", (1200, 1600), (245, 247, 250))
    draw = ImageDraw.Draw(img)
    # Try loading a clean Windows TTF so OCR reads large sharp letters reliably
    font_lg = None
    for candidate in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        if Path(candidate).exists():
            font_lg = ImageFont.truetype(candidate, 46)
            font_md = ImageFont.truetype(candidate, 32)
            break
    if font_lg is None:
        font_lg = ImageFont.load_default()
        font_md = font_lg

    draw.text((100, 140), "INVOICE DOCUMENT 2026", fill=(20, 45, 130), font=font_lg)
    draw.text((100, 240), "Total Amount Due: $1,450.00", fill=(15, 23, 42), font=font_md)
    draw.text((100, 310), "Payment Status: Approved", fill=(16, 120, 60), font=font_md)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buf.read())
    doc.save(str(path))
    doc.close()
    return path


# ---------------------------------------------------------------------------
# Unit & Conversion Engine Tests
# ---------------------------------------------------------------------------

def test_doc_to_pdf_conversions(tmp_path: Path):
    docx_src = _create_styled_docx(tmp_path / "styled.docx")
    html_src = tmp_path / "sample.html"
    html_src.write_text(
        "<html><body style='background:#EDF2FF;color:#1E293B;font-family:Arial;'>"
        "<h1 style='color:#3B5BDB;'>HTML Heading</h1><p>Styled HTML paragraph.</p></body></html>",
        encoding="utf-8",
    )
    md_src = tmp_path / "notes.md"
    md_src.write_text("# Markdown Title\n\n- Item one\n- Item two\n\n| ColA | ColB |\n| --- | --- |\n| 1 | 2 |\n", encoding="utf-8")
    txt_src = tmp_path / "readme.txt"
    txt_src.write_text("Plain text line one.\nPlain text line two.\n", encoding="utf-8")

    for src, expected_substr in [
        (docx_src, "Quarterly Report"),
        (html_src, "HTML Heading"),
        (md_src, "Markdown Title"),
        (txt_src, "Plain text line one"),
    ]:
        out_pdf = tmp_path / f"{src.stem}_out.pdf"
        convert_to_pdf(src, out_pdf, ConversionOptions(preserve_background=True, theme="paper"))
        assert out_pdf.exists() and out_pdf.stat().st_size > 1000
        doc = fitz.open(str(out_pdf))
        try:
            full_text = "\n".join(p.get_text("text") for p in doc)
            assert expected_substr in full_text
        finally:
            doc.close()


def test_pdf_inspector_extracts_styles_and_background(tmp_path: Path):
    pdf_src = _create_styled_pdf(tmp_path / "styled.pdf")
    res = inspect_document(pdf_src, file_id="test_insp_1", original_filename="styled.pdf")
    assert res.page_count == 1
    assert res.is_scanned is False
    assert res.fingerprint.has_page_background is True
    assert res.fingerprint.page_background_color is not None
    # Soft cream #FAF5EB should be detected
    assert res.fingerprint.page_background_color.upper() == "#FAF5EB"
    assert len(res.fingerprint.fonts) >= 1
    assert len(res.fingerprint.text_colors) >= 2
    assert "#FEF08A" in [c.upper() for c in res.fingerprint.background_colors]
    assert len(res.preview_pages) == 1


@pytest.mark.parametrize("mode", ["exact", "flow"])
def test_pdf_to_docx_preserves_styles_and_background(tmp_path: Path, mode: str):
    pdf_src = _create_styled_pdf(tmp_path / "styled.pdf")
    out_docx = tmp_path / f"out_{mode}.docx"
    opts = ConversionOptions(
        preserve_background=True,
        font_overrides={"Helvetica": "Arial"},
        auto_ocr=False,
    )
    convert_pdf_to_doc(pdf_src, out_docx, target_format="docx", mode=mode, options=opts)
    assert out_docx.exists() and out_docx.stat().st_size > 2000

    doc = Document(str(out_docx))
    # Verify page background XML was preserved (#FAF5EB)
    bg_elem = doc.element.find(qn("w:background"))
    assert bg_elem is not None
    assert bg_elem.get(qn("w:color")).upper() == "FAF5EB"
    assert doc.settings.element.find(qn("w:displayBackgroundShape")) is not None

    # Gather text, colors, sizes, fonts, and shading across paragraphs and tables
    all_texts = []
    all_fonts = set()
    all_colors = set()
    all_sizes = set()
    has_shading = False

    def inspect_para(p):
        nonlocal has_shading
        all_texts.append(p.text)
        pPr = p._p.find(qn("w:pPr"))
        if pPr is not None and pPr.find(qn("w:shd")) is not None:
            has_shading = True
        for r in p.runs:
            if r.font.name:
                all_fonts.add(r.font.name)
            if r.font.size:
                all_sizes.add(round(r.font.size.pt, 1))
            if r.font.color and r.font.color.rgb:
                all_colors.add(str(r.font.color.rgb).upper())
            rPr = r._r.find(qn("w:rPr"))
            if rPr is not None and rPr.find(qn("w:shd")) is not None:
                has_shading = True

    for p in doc.paragraphs:
        inspect_para(p)
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                tcPr = cell._tc.find(qn("w:tcPr"))
                if tcPr is not None and tcPr.find(qn("w:shd")) is not None:
                    has_shading = True
                for p in cell.paragraphs:
                    inspect_para(p)

    joined = "\n".join(all_texts)
    assert "Styled Architecture Brief" in joined
    assert "Highlighted critical status" in joined
    assert "Arial" in all_fonts
    assert any(sz >= 18.0 for sz in all_sizes)
    assert len(all_colors) >= 2
    if mode == "flow":
        assert has_shading is True


def test_pdf_to_other_doc_formats(tmp_path: Path):
    pdf_src = _create_styled_pdf(tmp_path / "styled.pdf")

    # HTML (exact & flow)
    html_exact = tmp_path / "exact.html"
    convert_pdf_to_doc(pdf_src, html_exact, "html", mode="exact")
    html_content = html_exact.read_text(encoding="utf-8")
    assert "Styled Architecture Brief" in html_content
    assert "#FAF5EB" in html_content.upper()
    assert "#1E3A8A" in html_content.upper()

    # RTF
    rtf_out = tmp_path / "out.rtf"
    convert_pdf_to_doc(pdf_src, rtf_out, "rtf", mode="flow")
    rtf_txt = rtf_out.read_text(encoding="utf-8", errors="ignore")
    assert rtf_txt.startswith("{\\rtf1")
    assert "Styled Architecture Brief" in rtf_txt

    # ODT
    odt_out = tmp_path / "out.odt"
    convert_pdf_to_doc(pdf_src, odt_out, "odt", mode="flow")
    assert odt_out.exists() and odt_out.stat().st_size > 1000
    assert zipfile.is_zipfile(odt_out)

    # PPTX
    pptx_out = tmp_path / "out.pptx"
    convert_pdf_to_doc(pdf_src, pptx_out, "pptx", mode="flow")
    assert pptx_out.exists() and pptx_out.stat().st_size > 5000

    # MD & TXT
    md_out = tmp_path / "out.md"
    convert_pdf_to_doc(pdf_src, md_out, "md", mode="flow")
    assert "# Styled Architecture Brief" in md_out.read_text(encoding="utf-8")

    txt_out = tmp_path / "out.txt"
    convert_pdf_to_doc(pdf_src, txt_out, "txt", mode="flow")
    assert "Styled Architecture Brief" in txt_out.read_text(encoding="utf-8")


def test_scanned_pdf_ocr_to_docx_and_txt(tmp_path: Path):
    scanned_pdf = _create_scanned_pdf(tmp_path / "scanned.pdf")
    insp = inspect_document(scanned_pdf, file_id="test_scan_1", original_filename="scanned.pdf")
    assert insp.is_scanned is True

    out_docx = tmp_path / "ocr_out.docx"
    convert_pdf_to_doc(scanned_pdf, out_docx, target_format="docx", mode="ocr", options=ConversionOptions(dpi=250))
    assert out_docx.exists() and out_docx.stat().st_size > 2000
    doc = Document(str(out_docx))
    docx_txt = "\n".join(p.text for p in doc.paragraphs)
    assert "INVOICE" in docx_txt.upper()
    assert "1,450" in docx_txt or "1450" in docx_txt

    out_txt = tmp_path / "ocr_out.txt"
    # Verify auto_ocr=True triggers automatically even when mode="flow"
    convert_pdf_to_doc(
        scanned_pdf,
        out_txt,
        target_format="txt",
        mode="flow",
        options=ConversionOptions(auto_ocr=True, dpi=250),
    )
    txt_content = out_txt.read_text(encoding="utf-8")
    assert "INVOICE" in txt_content.upper()


# ---------------------------------------------------------------------------
# FastAPI End-to-End API Contract Tests
# ---------------------------------------------------------------------------

def test_fastapi_endpoints_end_to_end(tmp_path: Path):
    client = TestClient(app)

    # 1. Health, formats, system-fonts
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_fmt = client.get("/api/formats")
    assert r_fmt.status_code == 200
    assert "pdf" in r_fmt.json()["inputs"]
    assert "docx" in r_fmt.json()["matrix"]["pdf"]

    r_fonts = client.get("/api/system-fonts")
    assert r_fonts.status_code == 200
    assert len(r_fonts.json()["fonts"]) > 5

    # 2. Inspect PDF
    pdf_path = _create_styled_pdf(tmp_path / "api_test.pdf")
    with open(pdf_path, "rb") as f:
        r_insp = client.post("/api/inspect", files={"file": ("api_test.pdf", f, "application/pdf")})
    assert r_insp.status_code == 200
    insp_data = r_insp.json()
    file_id = insp_data["file_id"]
    assert insp_data["page_count"] == 1
    assert insp_data["fingerprint"]["has_page_background"] is True

    # Preview endpoint check
    r_prev = client.get(insp_data["preview_pages"][0])
    assert r_prev.status_code == 200
    assert r_prev.headers["content-type"] == "image/png"

    # 3. Single Convert + Job Poll + Download
    r_conv = client.post("/api/convert", json={
        "file_id": file_id,
        "target_format": "docx",
        "mode": "flow",
        "options": {"preserve_background": True},
    })
    assert r_conv.status_code == 200
    job_id = r_conv.json()["job_id"]

    job_data = None
    for _ in range(30):
        rj = client.get(f"/api/jobs/{job_id}")
        assert rj.status_code == 200
        job_data = rj.json()
        if job_data["status"] in ("done", "error"):
            break
        time.sleep(0.2)
    assert job_data is not None and job_data["status"] == "done", job_data
    assert job_data["fidelity_score"] is not None and job_data["fidelity_score"] > 50.0
    assert len(job_data["converted_previews"]) >= 1

    r_dl = client.get(job_data["download_url"])
    assert r_dl.status_code == 200
    assert len(r_dl.content) > 2000

    # 4. Batch convert + ZIP download
    r_batch = client.post("/api/batch/convert", json={
        "items": [
            {"file_id": file_id, "target_format": "html", "mode": "exact", "options": {}},
            {"file_id": file_id, "target_format": "txt", "mode": "flow", "options": {}},
        ]
    })
    assert r_batch.status_code == 200
    batch_id = r_batch.json()["batch_id"]
    b_data = None
    for _ in range(30):
        rb = client.get(f"/api/batch/{batch_id}")
        assert rb.status_code == 200
        b_data = rb.json()
        if b_data["status"] == "done":
            break
        time.sleep(0.2)
    assert b_data is not None and b_data["status"] == "done"

    r_zip = client.get(f"/api/batch/{batch_id}/download")
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
        names = zf.namelist()
        assert "api_test.html" in names
        assert "api_test.txt" in names

    # 5. History & Delete
    r_hist = client.get("/api/history")
    assert r_hist.status_code == 200
    assert any(it["job_id"] == job_id for it in r_hist.json()["items"])

    r_del = client.delete(f"/api/history/{job_id}")
    assert r_del.status_code == 200
    r_hist2 = client.get("/api/history")
    assert not any(it["job_id"] == job_id for it in r_hist2.json()["items"])

    # Clean up batch job history entries created by test
    for bjob in b_data["jobs"]:
        client.delete(f"/api/history/{bjob['job_id']}")


def test_multipage_dense_pdf_pagination_and_heading_separation(tmp_path: Path):
    """Regression test: dense 2-page PDF with bullets + headings keeps 2 pages and separates headings."""
    from app.utils.office import word_convert

    pdf_path = tmp_path / "dense_2page.pdf"
    doc = fitz.open()
    for pno in range(2):
        page = doc.new_page(width=595, height=842)
        y = 42.0
        page.insert_text(fitz.Point(50, y), f"Section {pno + 1} Overview", fontname="helv", fontsize=18.0, color=(0.1, 0.2, 0.5))
        y += 26.0
        for b_idx in range(18):
            page.insert_text(fitz.Point(68, y), f"\u2022 Bullet item {b_idx + 1} with collaborative exchange details.", fontname="helv", fontsize=10.0, color=(0.1, 0.1, 0.1))
            y += 18.0
            if b_idx == 8:
                page.insert_text(fitz.Point(50, y), "High School Exchange", fontname="helv", fontsize=18.0, color=(0.1, 0.2, 0.5))
                y += 24.0
    doc.save(str(pdf_path))
    doc.close()

    for mode in ("exact", "flow"):
        out_docx = tmp_path / f"dense_{mode}.docx"
        convert_pdf_to_doc(pdf_path, out_docx, "docx", mode=mode, options=ConversionOptions(preserve_background=True))
        d = Document(str(out_docx))
        # Ensure heading was NOT merged onto bullet item 9
        para_texts = [p.text.strip() for p in d.paragraphs if p.text.strip()]
        assert any(t == "High School Exchange" for t in para_texts), f"{mode} merged heading: {para_texts}"
        # Render via Word COM and confirm exact 2-page count (no 3rd orphan page)
        rendered_pdf = tmp_path / f"dense_{mode}_rendered.pdf"
        word_convert(out_docx, rendered_pdf, "pdf")
        rdoc = fitz.open(str(rendered_pdf))
        try:
            assert len(rdoc) == 2, f"{mode} expanded to {len(rdoc)} pages"
        finally:
            rdoc.close()


def test_photoshop_psd_bidirectional_and_inspector(tmp_path: Path):
    """Test .psd inspection, .psd -> .pdf, and .pdf -> layered .psd."""
    import numpy as np
    import psd_tools
    import pytoshop
    from pytoshop.user import nested_layers

    # 1. Create a valid .psd file with pytoshop
    src_psd = tmp_path / "design.psd"
    arr = np.full((240, 360, 4), [59, 91, 219, 255], dtype=np.uint8)
    layer = nested_layers.Image(
        name="Cobalt Backdrop",
        color_mode=pytoshop.enums.ColorMode.rgb,
        channels={0: arr[:, :, 0], 1: arr[:, :, 1], 2: arr[:, :, 2], -1: arr[:, :, 3]},
    )
    psd = nested_layers.nested_layers_to_psd(
        [layer],
        color_mode=pytoshop.enums.ColorMode.rgb,
        size=(360, 240),
        compression=pytoshop.enums.Compression.raw,
    )
    with open(src_psd, "wb") as fh:
        psd.write(fh)

    # 2. Inspect .psd
    insp = inspect_document(src_psd, "test_psd_01", "design.psd")
    assert insp.ext == "psd"
    assert insp.page_count == 1
    assert insp.fingerprint.has_page_background is True
    assert insp.fingerprint.page_background_color is not None
    assert "pdf" in insp.recommended_targets

    # 3. Convert .psd -> .pdf
    out_pdf = tmp_path / "design.pdf"
    convert_to_pdf(src_psd, out_pdf, ConversionOptions(preserve_background=True, auto_ocr=False))
    assert out_pdf.exists() and out_pdf.stat().st_size > 0

    # 4. Convert .pdf -> .psd (layered)
    out_psd = tmp_path / "rebuilt.psd"
    convert_pdf_to_doc(out_pdf, out_psd, "psd", mode="exact", options=ConversionOptions(preserve_background=True, dpi=150))
    assert out_psd.exists() and out_psd.stat().st_size > 0
    loaded = psd_tools.PSDImage.open(str(out_psd))
    assert loaded.width > 0 and loaded.height > 0 and len(loaded) >= 1


def test_coreldraw_cdr_fallback_and_powerpoint_formats(tmp_path: Path):
    """Test .cdr X4+ container fallback -> PDF and .pptx/.ppsx -> PDF / .pptx."""
    import io
    import zipfile
    from PIL import Image
    from pptx import Presentation

    # 1. Create a CorelDRAW X4+ ZIP-structured .cdr container with embedded preview PNG
    src_cdr = tmp_path / "poster.cdr"
    img = Image.new("RGB", (600, 400), (237, 242, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    with zipfile.ZipFile(src_cdr, "w") as zf:
        zf.writestr("META-INF/manifest.xml", "<manifest/>")
        zf.writestr("previews/thumbnail.png", buf.getvalue())

    out_cdr_pdf = tmp_path / "poster.pdf"
    convert_to_pdf(src_cdr, out_cdr_pdf, ConversionOptions(preserve_background=True))
    assert out_cdr_pdf.exists() and out_cdr_pdf.stat().st_size > 0

    # 2. PowerPoint .pptx & .ppsx -> PDF and PDF -> .pptx
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Quarterly Slide Deck"
    slide.placeholders[1].text = "Key Metrics & Formatting"
    src_ppsx = tmp_path / "deck.ppsx"
    prs.save(str(src_ppsx))

    out_ppsx_pdf = tmp_path / "deck.pdf"
    convert_to_pdf(src_ppsx, out_ppsx_pdf, ConversionOptions(preserve_background=True))
    assert out_ppsx_pdf.exists() and out_ppsx_pdf.stat().st_size > 0

    out_pptx = tmp_path / "deck_rebuilt.pptx"
    convert_pdf_to_doc(out_ppsx_pdf, out_pptx, "pptx", mode="flow")
    assert out_pptx.exists() and out_pptx.stat().st_size > 0
    prs2 = Presentation(str(out_pptx))
    assert len(prs2.slides) >= 1

    # 3. PDF -> editable SVG (CorelDRAW/Illustrator vector) and SVG -> PDF
    out_svg = tmp_path / "deck.svg"
    convert_pdf_to_doc(out_ppsx_pdf, out_svg, "svg", mode="exact")
    assert out_svg.exists() and "<svg" in out_svg.read_text(encoding="utf-8")

    out_svg_pdf = tmp_path / "from_svg.pdf"
    convert_to_pdf(out_svg, out_svg_pdf, ConversionOptions(preserve_background=True))
    assert out_svg_pdf.exists() and out_svg_pdf.stat().st_size > 0


def test_jpeg_and_image_upload_to_pdf_svg_vector_and_docx(tmp_path: Path):
    """Test .jpg/.png inspection, .jpg -> searchable .pdf, .jpg -> editable vector .svg, and .jpg -> .docx."""
    from PIL import Image, ImageDraw
    from app.converters.reverse import convert_doc_to_doc

    # Create a styled JPEG graphic with colored background, geometric shape, and text
    src_jpg = tmp_path / "flyer.jpg"
    img = Image.new("RGB", (720, 480), (246, 247, 249))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(40, 40), (680, 140)], fill=(59, 91, 219))
    draw.ellipse([(60, 180), (220, 340)], fill=(16, 185, 129))
    draw.text((70, 75), "DOCMORPH VECTOR", fill=(255, 255, 255))
    img.save(str(src_jpg), format="JPEG", quality=95)

    # 1. Inspect .jpg
    insp = inspect_document(src_jpg, "test_jpg_01", "flyer.jpg")
    assert insp.ext == "jpg"
    assert insp.page_count == 1
    assert insp.is_scanned is True
    assert "pdf" in insp.recommended_targets
    assert "svg" in insp.recommended_targets

    # 2. .jpg -> .pdf
    out_pdf = tmp_path / "flyer.pdf"
    convert_to_pdf(src_jpg, out_pdf, ConversionOptions(preserve_background=True, auto_ocr=True))
    assert out_pdf.exists() and out_pdf.stat().st_size > 0

    # 3. .jpg -> CorelDRAW 4-layer editable .svg (flow/exact preserve Layer_1..4 + RGBA artwork; ocr traces pure <path>s)
    out_svg_flow = tmp_path / "flyer_flow.svg"
    convert_doc_to_doc(src_jpg, out_svg_flow, "svg", mode="flow", options=ConversionOptions(preserve_background=True, auto_ocr=True))
    svg_flow_txt = out_svg_flow.read_text(encoding="utf-8")
    assert "<svg" in svg_flow_txt
    for layer_id in (
        "Layer_1_Background_And_Watermarks",
        "Layer_2_Borders_And_Artwork",
        "Layer_3_Shapes_And_Lines",
        "Layer_4_Editable_Text",
    ):
        assert f'id="{layer_id}"' in svg_flow_txt
    assert 'id="Artwork_Object_' in svg_flow_txt or "<rect" in svg_flow_txt

    out_svg_vec = tmp_path / "flyer_ocr_vec.svg"
    convert_doc_to_doc(src_jpg, out_svg_vec, "svg", mode="ocr", options=ConversionOptions(preserve_background=True, auto_ocr=True))
    svg_vec_txt = out_svg_vec.read_text(encoding="utf-8")
    assert "<svg" in svg_vec_txt
    assert 'id="Layer_2_Borders_And_Artwork"' in svg_vec_txt
    assert "<path" in svg_vec_txt

    # 4. .jpg -> .docx
    out_docx = tmp_path / "flyer.docx"
    convert_doc_to_doc(src_jpg, out_docx, "docx", mode="ocr", options=ConversionOptions(preserve_background=True, auto_ocr=True))
    assert out_docx.exists() and out_docx.stat().st_size > 0


def test_vector_tracer_outline_shadow_serif_and_spaces(tmp_path: Path):
    """Verify 4-layer CorelDRAW SVG, outline+shadow detection, serif classification, and slash/bracket space restoration."""
    from PIL import Image, ImageDraw, ImageFont
    from app.converters.vector_tracer import decompose_raster_to_editable_svg, restore_ocr_spaces

    assert restore_ocr_spaces("[FULLNAMEOFAPPLICANT]") == "[FULL NAME OF APPLICANT]"
    assert restore_ocr_spaces("LAGOSSTATEGOVERNMENT") == "LAGOS STATE GOVERNMENT"
    assert restore_ocr_spaces("ORIGIN/CITIZENSHIP") == "ORIGIN / CITIZENSHIP"
    assert restore_ocr_spaces("TRADITIONALRULER/") == "TRADITIONAL RULER/"
    assert restore_ocr_spaces("STAMP/SEAL") == "STAMP / SEAL"
    assert restore_ocr_spaces("[ LGA NAME ]") == "[ LGA NAME ]"
    assert restore_ocr_spaces("KWara State.") == "Kwara State."

    img = Image.new("RGB", (900, 420), (252, 250, 240))
    draw = ImageDraw.Draw(img)
    font_serif = None
    for cand in (r"C:\Windows\Fonts\georgiab.ttf", r"C:\Windows\Fonts\timesbd.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        if Path(cand).exists():
            font_serif = ImageFont.truetype(cand, 54)
            font_sub = ImageFont.truetype(cand, 26)
            break
    if font_serif is None:
        font_serif = ImageFont.load_default()
        font_sub = font_serif

    # Simulate outlined + drop-shadowed title: "CERTIFICATE OF ORIGIN"
    title = "CERTIFICATE OF ORIGIN"
    # Drop shadow (+3, +3)
    draw.text((63, 73), title, fill=(140, 130, 110), font=font_serif)
    # Gold outline stroke
    for dx in (-2, -1, 0, 1, 2):
        for dy in (-2, -1, 0, 1, 2):
            if dx or dy:
                draw.text((60 + dx, 70 + dy), title, fill=(217, 155, 38), font=font_serif)
    # Crimson fill
    draw.text((60, 70), title, fill=(175, 28, 28), font=font_serif)
    draw.text((220, 170), "This is to certify that", fill=(25, 25, 25), font=font_sub)

    svg = decompose_raster_to_editable_svg(img, page_w=595.0, page_h=280.0, mode="flow")
    assert 'id="Layer_4_Editable_Text"' in svg
    assert "Georgia" in svg or "Times New Roman" in svg or "serif" in svg
    # Should emit outline stroke text and/or shadow text underneath fill text
    assert 'stroke="#' in svg
    assert 'fill-opacity="0.22"' in svg or 'stroke-linejoin="round"' in svg


def test_certificate_benchmark_fidelity_above_98_5_percent(tmp_path: Path):
    """
    Regression benchmark matching the Kwara State certificate:
    - Multi-font detection (>1 font) and accurate green/brick-red palette in /api/inspect
    - Standardized 4 CorelDRAW layers (Layer_1..Layer_4)
    - Preserved slashes/brackets/casing, dashed box & circle shapes, background watermarks
    - Visual Fidelity >= 98.5% end-to-end (single & batch API)
    """
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1020, 1360
    img = Image.new("RGB", (W, H), (252, 251, 243))
    draw = ImageDraw.Draw(img)

    # Subtle security guilloche waves + diagonal SAMPLE ONLY watermarks
    for y in range(70, H - 70, 22):
        draw.line([(70, y), (W - 70, y + 6)], fill=(238, 241, 226), width=1)
    for wx, wy in ((180, 360), (620, 360), (240, 1020)):
        draw.text((wx, wy), "SAMPLE ONLY", fill=(224, 218, 200))

    # Ornate outer certificate frame
    draw.rectangle([(24, 24), (W - 24, H - 24)], outline=(144, 158, 128), width=16)
    draw.rectangle([(46, 46), (W - 46, H - 46)], outline=(112, 130, 96), width=3)

    # Top coat-of-arms circular seal graphic
    draw.ellipse([(W // 2 - 58, 74), (W // 2 + 58, 190)], fill=(236, 244, 232), outline=(24, 92, 50), width=4)
    draw.ellipse([(W // 2 - 28, 104), (W // 2 + 28, 160)], fill=(22, 101, 52))

    # Load crisp system fonts
    f_cond_lg = ImageFont.truetype(r"C:\Windows\Fonts\impact.ttf", 52) if Path(r"C:\Windows\Fonts\impact.ttf").exists() else ImageFont.load_default()
    f_cond_md = ImageFont.truetype(r"C:\Windows\Fonts\ARIALNB.TTF", 36) if Path(r"C:\Windows\Fonts\ARIALNB.TTF").exists() else ImageFont.load_default()
    f_sans_sm = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 22) if Path(r"C:\Windows\Fonts\arialbd.ttf").exists() else ImageFont.load_default()
    f_serif_bd = ImageFont.truetype(r"C:\Windows\Fonts\timesbd.ttf", 24) if Path(r"C:\Windows\Fonts\timesbd.ttf").exists() else ImageFont.load_default()
    f_serif_reg = ImageFont.truetype(r"C:\Windows\Fonts\times.ttf", 24) if Path(r"C:\Windows\Fonts\times.ttf").exists() else ImageFont.load_default()

    # Primary green header + dark subheader + terracotta title
    draw.text((220, 215), "KWARA STATE GOVERNMENT", fill=(17, 85, 43), font=f_cond_lg)
    draw.text((420, 282), "OF NIGERIA", fill=(20, 24, 22), font=f_sans_sm)
    draw.text((135, 345), "FORM NO: KW/(LGA)/2026/[NUMBER]", fill=(25, 25, 25), font=f_sans_sm)
    draw.text((135, 385), "DATE: [DD/MM/YYYY]", fill=(25, 25, 25), font=f_sans_sm)

    # Dashed passport photograph rectangle
    for x in range(745, 905, 10):
        draw.line([(x, 310), (min(905, x + 6), 310)], fill=(70, 75, 70), width=2)
        draw.line([(x, 455), (min(905, x + 6), 455)], fill=(70, 75, 70), width=2)
    for y in range(310, 455, 10):
        draw.line([(745, y), (745, min(455, y + 6))], fill=(70, 75, 70), width=2)
        draw.line([(905, y), (905, min(455, y + 6))], fill=(70, 75, 70), width=2)
    draw.text((772, 365), "PASSPORT", fill=(30, 30, 30), font=f_sans_sm)

    draw.text((135, 495), "CERTIFICATE OF STATE OF ORIGIN / CITIZENSHIP", fill=(158, 42, 0), font=f_cond_md)
    draw.text((125, 575), "This is to certify that [ FULL NAME OF APPLICANT ] is an indigene of", fill=(24, 24, 24), font=f_serif_reg)
    draw.text((165, 618), "Kwara State of Nigeria and is natively traced to [ LGA NAME ]", fill=(24, 24, 24), font=f_serif_bd)
    draw.text((155, 705), "His/Her father's name is [ FATHER'S FULL NAME ]", fill=(24, 24, 24), font=f_serif_reg)
    draw.text((135, 1185), "TRADITIONAL RULER/", fill=(24, 24, 24), font=f_sans_sm)
    draw.line([(125, 1170), (355, 1170)], fill=(80, 80, 80), width=2)

    bench_jpg = tmp_path / "kwara_certificate_benchmark.jpg"
    img.save(str(bench_jpg), format="JPEG", quality=95)

    client = TestClient(app)
    with open(bench_jpg, "rb") as f:
        r_insp = client.post("/api/inspect", files={"file": ("kwara_certificate_benchmark.jpg", f, "image/jpeg")})
    assert r_insp.status_code == 200
    insp = r_insp.json()
    file_id = insp["file_id"]
    fp = insp["fingerprint"]

    # Studio Inspector must detect multiple font families & primary dark green / rust-red typography colors
    assert len(fp["fonts"]) >= 2, f"Expected multi-font detection, got {fp['fonts']}"
    has_green_or_red = any(
        (int(hx[3:5], 16) > int(hx[1:3], 16) + 15) or (int(hx[1:3], 16) > int(hx[5:7], 16) + 30)
        for hx in fp["text_colors"]
        if hx.startswith("#") and len(hx) == 7
    )
    assert has_green_or_red, f"Expected accent colors in palette, got {fp['text_colors']}"

    r_conv = client.post("/api/convert", json={
        "file_id": file_id,
        "target_format": "svg",
        "mode": "exact",
        "options": {"preserve_background": True, "auto_ocr": True},
    })
    assert r_conv.status_code == 200
    job_id = r_conv.json()["job_id"]

    try:
        rj = {}
        for _ in range(80):
            rj = client.get(f"/api/jobs/{job_id}").json()
            if rj["status"] in ("done", "error"):
                break
            time.sleep(0.15)
        assert rj["status"] == "done", f"Conversion failed: {rj}"
        assert (rj.get("fidelity_score") or 0.0) >= 98.5, f"Fidelity {rj.get('fidelity_score')}% < 98.5%"

        svg_bytes = client.get(f"/api/jobs/{job_id}/download").content.decode("utf-8")
        for layer_id in (
            "Layer_1_Background_And_Watermarks",
            "Layer_2_Borders_And_Artwork",
            "Layer_3_Shapes_And_Lines",
            "Layer_4_Editable_Text",
        ):
            assert f'id="{layer_id}"' in svg_bytes
        assert "Kwara State" in svg_bytes
        assert "ORIGIN / CITIZENSHIP" in svg_bytes
        assert "<rect" in svg_bytes and "<line" in svg_bytes
    finally:
        client.delete(f"/api/history/{job_id}")


def test_open_targets_and_open_in_endpoints(tmp_path: Path, monkeypatch):
    """Test GET /api/jobs/{id}/open-targets and POST /api/jobs/{id}/open-in (online & offline)."""
    client = TestClient(app)

    # Create & convert a simple SVG/HTML/TXT job via API
    src_md = tmp_path / "vector_brief.md"
    src_md.write_text("# Open Targets Test\n\nTesting multi-platform open menu.", encoding="utf-8")
    with open(src_md, "rb") as f:
        r_insp = client.post("/api/inspect", files={"file": ("vector_brief.md", f, "text/markdown")})
    assert r_insp.status_code == 200
    file_id = r_insp.json()["file_id"]

    r_conv = client.post("/api/convert", json={
        "file_id": file_id,
        "target_format": "html",
        "mode": "flow",
        "options": {"preserve_background": True},
    })
    assert r_conv.status_code == 200
    job_id = r_conv.json()["job_id"]

    for _ in range(40):
        rj = client.get(f"/api/jobs/{job_id}")
        if rj.json()["status"] in ("done", "error"):
            break
        time.sleep(0.15)
    assert rj.json()["status"] == "done"

    try:
        r_targets = client.get(f"/api/jobs/{job_id}/open-targets")
        assert r_targets.status_code == 200
        payload = r_targets.json()
        assert payload["ext"] == "html"
        ids = {t["id"] for t in payload["targets"]}
        for expected_id in (
            "coreldraw", "photoshop", "word", "powerpoint", "libreoffice",
            "inkscape", "gimp", "system_default",
            "vectorpea", "photopea", "boxy_svg", "canva", "figma",
            "google_docs", "google_slides", "office_online",
        ):
            assert expected_id in ids

        # Test online target (redirect Path.home() to tmp_path so real Downloads stays clean)
        fake_home = tmp_path / "fake_home"
        fake_home.mkdir()
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

        r_online = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "google_docs"})
        assert r_online.status_code == 200
        on_data = r_online.json()
        assert on_data["launched"] is True
        assert on_data["mode"] == "online"
        assert on_data["url"] == "https://docs.google.com/document/"
        assert Path(on_data["saved_path"]).exists()

        # Invalid app_id -> 400 (tested against real launch_offline_app)
        r_bad = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "nonexistent_app"})
        assert r_bad.status_code == 400

        # Test offline target (mock launch_offline_app so no GUI window pops up)
        launched_calls = []
        monkeypatch.setattr(
            "app.api.routes.launch_offline_app",
            lambda fp, app_id: launched_calls.append((fp, app_id)) or "Mock Word",
        )
        r_offline = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "word"})
        assert r_offline.status_code == 200
        off_data = r_offline.json()
        assert off_data["launched"] is True
        assert off_data["mode"] == "offline"
        assert Path(off_data["saved_path"]).exists()
        assert launched_calls and launched_calls[0][1] == "word"
    finally:
        client.delete(f"/api/history/{job_id}")


def test_multipage_3page_mixed_orientation_open_in_corel_word_pptx_photoshop(tmp_path: Path, monkeypatch):
    """
    Verify 1:1 multi-page preservation across all target editing platforms using a 3-page document
    containing text, vector shapes, embedded images, and mixed Portrait/Landscape orientations.
    """
    import io
    import zipfile
    import fitz
    from PIL import Image, ImageDraw
    from pptx import Presentation
    from app.utils.office import word_convert

    # Create crisp embedded PNG graphic
    emb_img = Image.new("RGB", (180, 90), (16, 128, 92))
    draw = ImageDraw.Draw(emb_img)
    draw.ellipse([(20, 15), (160, 75)], fill=(250, 204, 21))
    emb_buf = io.BytesIO()
    emb_img.save(emb_buf, format="PNG")
    emb_bytes = emb_buf.getvalue()

    src_pdf = tmp_path / "three_page_mixed.pdf"
    pdf_doc = fitz.open()
    specs = [
        (595.0, 842.0, "Page One Portrait Header", "First page vector body content.", (0.11, 0.31, 0.85)),
        (842.0, 595.0, "Page Two Landscape Header", "Wide landscape diagram page content.", (0.05, 0.58, 0.53)),
        (595.0, 842.0, "Page Three Closing Header", "Final portrait closing page content.", (0.72, 0.16, 0.16)),
    ]
    for pw, ph, title, body, col in specs:
        p = pdf_doc.new_page(width=pw, height=ph)
        p.draw_rect(fitz.Rect(36, 36, pw - 36, 86), color=col, fill=col)
        p.insert_text(fitz.Point(52, 68), title, fontsize=20, fontname="helv", color=(1, 1, 1))
        p.insert_text(fitz.Point(52, 130), body, fontsize=12, fontname="helv", color=(0.1, 0.1, 0.1))
        p.draw_rect(fitz.Rect(52, 160, 240, 230), color=col, fill=(0.94, 0.96, 1.0), width=1.5)
        p.insert_image(fitz.Rect(270, 160, 450, 250), stream=emb_bytes)
    pdf_doc.save(str(src_pdf))
    pdf_doc.close()

    client = TestClient(app)
    with open(src_pdf, "rb") as f:
        r_insp = client.post("/api/inspect", files={"file": ("three_page_mixed.pdf", f, "application/pdf")})
    assert r_insp.status_code == 200
    insp = r_insp.json()
    assert insp["page_count"] == 3
    file_id = insp["file_id"]

    # Default ConvertRequest mode must be "flow" (Editable Flow)
    r_conv = client.post("/api/convert", json={
        "file_id": file_id,
        "target_format": "svg",
        "options": {"preserve_background": True},
    })
    assert r_conv.status_code == 200
    job_id = r_conv.json()["job_id"]

    rj = {}
    for _ in range(80):
        rj = client.get(f"/api/jobs/{job_id}").json()
        if rj["status"] in ("done", "error"):
            break
        time.sleep(0.15)
    assert rj["status"] == "done"
    assert rj["mode"] == "flow"

    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    launched = []
    monkeypatch.setattr(
        "app.api.routes.get_offline_app_info",
        lambda aid: (aid.title(), f"C:\\Mock\\{aid}.exe") if aid != "illustrator" else ("Adobe Illustrator", None),
    )
    monkeypatch.setattr(
        "app.api.routes.launch_offline_app",
        lambda fp, aid: launched.append((fp, aid)) or aid.title(),
    )

    try:
        # 1. CorelDRAW -> 3-page Vector PDF with exact MediaBox/CropBox & mixed orientations
        r_corel = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "coreldraw"})
        assert r_corel.status_code == 200
        d_corel = r_corel.json()
        assert d_corel["launched"] is True
        assert d_corel["export_ext"] == "pdf"
        assert d_corel["page_count"] == 3
        corel_pdf = Path(d_corel["saved_path"])
        assert corel_pdf.name.endswith("_edit.pdf")
        cdoc = fitz.open(str(corel_pdf))
        try:
            assert len(cdoc) == 3
            assert cdoc[0].rect.width < cdoc[0].rect.height  # Portrait
            assert cdoc[1].rect.width > cdoc[1].rect.height  # Landscape
            assert cdoc[2].rect.width < cdoc[2].rect.height  # Portrait
            for idx, expected_hdr in enumerate(["Page One Portrait Header", "Page Two Landscape Header", "Page Three Closing Header"]):
                assert cdoc[idx].mediabox == cdoc[idx].cropbox
                assert expected_hdr in cdoc[idx].get_text("text")
        finally:
            cdoc.close()

        # 2. Uninstalled App Fallback (Illustrator not installed) -> graceful fallback + working download_url
        r_ill = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "illustrator"})
        assert r_ill.status_code == 200
        d_ill = r_ill.json()
        assert d_ill["launched"] is False
        assert d_ill["not_installed"] is True
        assert d_ill["page_count"] == 3
        r_dl = client.get(d_ill["download_url"])
        assert r_dl.status_code == 200
        dl_doc = fitz.open(stream=r_dl.content, filetype="pdf")
        assert len(dl_doc) == 3
        dl_doc.close()

        # 3. Microsoft Word -> 3-page DOCX with explicit boundaries, mixed section geometry & NO blank 4th page
        r_word = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "word"})
        assert r_word.status_code == 200
        d_word = r_word.json()
        assert d_word["launched"] is True
        assert d_word["export_ext"] == "docx"
        assert d_word["page_count"] == 3
        word_docx = Path(d_word["saved_path"])
        word_rendered_pdf = tmp_path / "word_3page_rendered.pdf"
        word_convert(word_docx, word_rendered_pdf, "pdf")
        wdoc = fitz.open(str(word_rendered_pdf))
        try:
            assert len(wdoc) == 3, f"Expected strictly 3 pages (no trailing blank 4th page), got {len(wdoc)}"
            assert "Page One" in wdoc[0].get_text("text")
            assert "Page Two" in wdoc[1].get_text("text")
            assert "Page Three" in wdoc[2].get_text("text")
            assert wdoc[1].rect.width > wdoc[1].rect.height
        finally:
            wdoc.close()

        # 4. PowerPoint & Google Slides -> 3-slide PPTX
        r_ppt = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "powerpoint"})
        assert r_ppt.status_code == 200
        d_ppt = r_ppt.json()
        assert d_ppt["export_ext"] == "pptx"
        assert d_ppt["page_count"] == 3
        prs = Presentation(str(d_ppt["saved_path"]))
        assert len(prs.slides) == 3

        # 5. Photoshop (multi-page PDF) & Paint.NET (300 DPI PNG bundle)
        r_ps = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "photoshop"})
        assert r_ps.status_code == 200
        assert r_ps.json()["export_ext"] == "pdf"
        assert r_ps.json()["page_count"] == 3

        r_pnet = client.post(f"/api/jobs/{job_id}/open-in", json={"app_id": "paintnet"})
        assert r_pnet.status_code == 200
        d_pnet = r_pnet.json()
        assert d_pnet["page_count"] == 3
        assert d_pnet["export_ext"] == "zip"
        r_zip = client.get(d_pnet["download_url"])
        assert r_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
            names = sorted(zf.namelist())
            assert len(names) == 3 and all(n.endswith(".png") for n in names)

        # 6. Live Page Extractor endpoint (/api/files/{id}/extract-pages)
        r_ext = client.post(f"/api/files/{file_id}/extract-pages", json={"page_range": "2-3"})
        assert r_ext.status_code == 200
        ext_doc = fitz.open(stream=r_ext.content, filetype="pdf")
        assert len(ext_doc) == 2
        ext_doc.close()
    finally:
        client.delete(f"/api/history/{job_id}")


def test_single_page_all_platforms_and_live_pro_features(tmp_path: Path, monkeypatch):
    """Verify strictly 1-page preservation across offline/online platforms plus live color & find/replace overrides."""
    import fitz
    import openpyxl
    from pptx import Presentation
    from app.utils.office import word_convert

    # A. 1-page PDF with placeholder & custom color -> test CorelDRAW, Word, PPTX, Photoshop, Paint.NET, Google Docs, Google Slides
    one_pdf = tmp_path / "single_offer.pdf"
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    p.insert_text(fitz.Point(60, 100), "OFFER LETTER FOR [CANDIDATE]", fontsize=18, fontname="helv", color=(0.75, 0.0, 0.0))
    d.save(str(one_pdf))
    d.close()

    client = TestClient(app)
    with open(one_pdf, "rb") as f:
        r_i = client.post("/api/inspect", files={"file": ("single_offer.pdf", f, "application/pdf")})
    assert r_i.status_code == 200
    fid = r_i.json()["file_id"]

    r_c = client.post("/api/convert", json={
        "file_id": fid,
        "target_format": "docx",
        "options": {
            "preserve_background": True,
            "color_overrides": {"#BF0000": "#1D4ED8"},
            "text_replacements": [{"find": "[CANDIDATE]", "replace": "Amina Bello"}],
        },
    })
    assert r_c.status_code == 200
    jid = r_c.json()["job_id"]

    rj = {}
    for _ in range(60):
        rj = client.get(f"/api/jobs/{jid}").json()
        if rj["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert rj["status"] == "done"

    fake_home = tmp_path / "home1"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr("app.api.routes.get_offline_app_info", lambda aid: (aid.title(), f"C:\\Mock\\{aid}.exe"))
    monkeypatch.setattr("app.api.routes.launch_offline_app", lambda fp, aid: aid.title())

    try:
        # Verify live text replacement + color override applied inside DOCX
        from docx import Document
        docx_bytes = client.get(f"/api/jobs/{jid}/download").content
        docx_chk = tmp_path / "chk.docx"
        docx_chk.write_bytes(docx_bytes)
        dobj = Document(str(docx_chk))
        all_txt = "\n".join(para.text for para in dobj.paragraphs)
        assert "Amina Bello" in all_txt and "[CANDIDATE]" not in all_txt
        assert any(r.font.color and r.font.color.rgb and str(r.font.color.rgb) == "1D4ED8" for para in dobj.paragraphs for r in para.runs)

        # Strictly 1 page across CorelDRAW PDF, Word (rendered), PowerPoint PPTX, Paint.NET PNG, Google Docs/Slides
        rc_corel = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "coreldraw"}).json()
        assert rc_corel["page_count"] == 1
        cdoc = fitz.open(str(rc_corel["saved_path"]))
        assert len(cdoc) == 1
        cdoc.close()

        rc_word = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "word"}).json()
        assert rc_word["page_count"] == 1
        wpdf = tmp_path / "one_word.pdf"
        word_convert(Path(rc_word["saved_path"]), wpdf, "pdf")
        wp = fitz.open(str(wpdf))
        assert len(wp) == 1
        wp.close()

        rc_ppt = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "powerpoint"}).json()
        assert rc_ppt["page_count"] == 1
        assert len(Presentation(str(rc_ppt["saved_path"])).slides) == 1

        rc_pnet = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "paintnet"}).json()
        assert rc_pnet["page_count"] == 1
        assert rc_pnet["export_ext"] == "png"

        for online_id in ("vectorpea", "photopea", "google_docs", "google_slides", "canva"):
            ron = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": online_id}).json()
            assert ron["launched"] is True and ron["page_count"] == 1
    finally:
        client.delete(f"/api/history/{jid}")

    # B. Spreadsheet (.xlsx) 1-page verification -> Google Sheets / Office Online / CorelDRAW PDF
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Cost"])
    ws.append(["Design Suite", 199])
    xlsx_path = tmp_path / "budget.xlsx"
    wb.save(str(xlsx_path))

    with open(xlsx_path, "rb") as f:
        r_x = client.post("/api/inspect", files={"file": ("budget.xlsx", f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r_x.status_code == 200
    xfid = r_x.json()["file_id"]
    rc_x = client.post("/api/convert", json={"file_id": xfid, "target_format": "pdf"})
    assert rc_x.status_code == 200
    xjid = rc_x.json()["job_id"]
    for _ in range(60):
        rxj = client.get(f"/api/jobs/{xjid}").json()
        if rxj["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert rxj["status"] == "done"
    try:
        r_gs = client.post(f"/api/jobs/{xjid}/open-in", json={"app_id": "google_sheets"}).json()
        assert r_gs["launched"] is True and r_gs["page_count"] == 1
        r_xc = client.post(f"/api/jobs/{xjid}/open-in", json={"app_id": "coreldraw"}).json()
        assert r_xc["page_count"] == 1
    finally:
        client.delete(f"/api/history/{xjid}")


def test_large_65page_svg_previews_no_stacking_lazy_and_fast_open_in(tmp_path: Path, monkeypatch):
    """Verify >50-page docs show all pages, never stack SVG pages onto Page 1, and lazy-render & slice fast."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.converters.open_in_export import _split_svg_page_fragments

    # Build a 65-page PDF with distinct text on every page
    src_pdf = tmp_path / "workbook_65.pdf"
    doc = fitz.open()
    for i in range(65):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 120), f"WORKBOOK_PAGE_{i + 1}_UNIQUE_MARKER", fontsize=22, color=(0.05, 0.05, 0.4))
        p.draw_rect(fitz.Rect(72, 160, 260, 240), color=(0.1, 0.5, 0.2), width=1.5)
    doc.save(str(src_pdf))
    doc.close()

    # Do not spawn visible desktop GUI windows during pytest
    monkeypatch.setattr("app.api.routes.launch_offline_app", lambda paths, app_id: "CorelDRAW")

    client = TestClient(app)
    with open(src_pdf, "rb") as f:
        r_insp = client.post("/api/inspect", files={"file": ("workbook_65.pdf", f, "application/pdf")})
    assert r_insp.status_code == 200
    insp = r_insp.json()
    assert insp["page_count"] == 65
    # No 50-page truncation in preview URLs!
    assert len(insp["preview_pages"]) == 65

    fid = insp["file_id"]
    # Lazy preview beyond initial eager batch (page 60) must render cleanly on-demand
    r_orig60 = client.get(f"/api/files/{fid}/preview/original/60")
    assert r_orig60.status_code == 200 and r_orig60.headers["content-type"] == "image/png"

    rc = client.post("/api/convert", json={"file_id": fid, "target_format": "svg", "mode": "flow"})
    assert rc.status_code == 200
    jid = rc.json()["job_id"]
    try:
        for _ in range(120):
            job = client.get(f"/api/jobs/{jid}").json()
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert job["status"] == "done", job.get("error")
        assert len(job["original_previews"]) == 65
        assert len(job["converted_previews"]) == 65

        # Download SVG and confirm 65 non-overlapping <g id="Page_N"> fragments & standalone PDF split
        svg_path = tmp_path / "workbook_65.svg"
        svg_path.write_bytes(client.get(f"/api/jobs/{jid}/download").content)
        svg_txt = svg_path.read_text(encoding="utf-8")
        assert '<g id="Page_1"' in svg_txt and '<g id="Page_65"' in svg_txt
        assert len(_split_svg_page_fragments(svg_path)) == 65

        # Confirm Converted Page 1 and Lazy Page 60 PNGs both render cleanly and differ (NOT stacked!)
        r_conv1 = client.get(f"/api/files/{jid}/preview/converted/1")
        r_conv60 = client.get(f"/api/files/{jid}/preview/converted/60")
        assert r_conv1.status_code == 200 and r_conv60.status_code == 200
        assert r_conv1.content != r_conv60.content

        # Fast 10-page slice for CorelDRAW Open / Edit In
        r_slice = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "coreldraw", "page_range": "10-19"})
        assert r_slice.status_code == 200
        d_slice = r_slice.json()
        assert d_slice["page_count"] == 10
        p_slice = fitz.open(str(d_slice["saved_path"]))
        assert len(p_slice) == 10
        assert "WORKBOOK_PAGE_10_UNIQUE_MARKER" in p_slice[0].get_text()
        assert "WORKBOOK_PAGE_19_UNIQUE_MARKER" in p_slice[9].get_text()
        p_slice.close()

        # Full 65-page export for CorelDRAW Open / Edit In
        r_full = client.post(f"/api/jobs/{jid}/open-in", json={"app_id": "coreldraw"})
        assert r_full.status_code == 200
        d_full = r_full.json()
        assert d_full["page_count"] == 65
        p_full = fitz.open(str(d_full["saved_path"]))
        assert len(p_full) == 65
        assert "WORKBOOK_PAGE_65_UNIQUE_MARKER" in p_full[64].get_text()
        p_full.close()
    finally:
        client.delete(f"/api/history/{jid}")


def test_svg_layer_normalization_preserves_nested_group_properties():
    """SVG organization must not flatten groups or discard transforms/clipping/styles."""
    import xml.etree.ElementTree as ET
    from app.converters.vector_tracer import normalize_svg_to_coreldraw_layers

    source = """<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"
        viewBox="0 0 100 100">
      <defs><clipPath id="clip"><rect width="50" height="50"/></clipPath></defs>
      <g id="source" transform="translate(10 20)" opacity="0.5" clip-path="url(#clip)">
        <g id="nested" transform="scale(2)">
          <path id="shape" d="M0 0 L10 0 L10 10 Z" fill="red"/>
        </g>
        <text x="2" y="12">Hello</text>
      </g>
    </svg>"""
    result = normalize_svg_to_coreldraw_layers(source)
    root = ET.fromstring(result)
    ns = "{http://www.w3.org/2000/svg}"
    artwork = root.find(f".//{ns}g[@id='Layer_2_Borders_And_Artwork']")
    source_group = artwork.find(f"{ns}g")
    assert source_group is not None
    assert source_group.get("transform") == "translate(10 20)"
    assert source_group.get("opacity") == "0.5"
    assert source_group.get("clip-path") == "url(#clip)"
    nested = source_group.find(f"{ns}g")
    assert nested is not None and nested.get("transform") == "scale(2)"
    assert root.find(f".//{ns}defs") is not None
    assert root.find(f".//{ns}text") is not None
    assert root.find(f".//{ns}path[@id='shape']") is not None


def test_svg_layer_normalization_is_idempotent():
    from app.converters.vector_tracer import normalize_svg_to_coreldraw_layers

    source = '<svg xmlns="http://www.w3.org/2000/svg"><text x="1" y="2">Editable</text></svg>'
    once = normalize_svg_to_coreldraw_layers(source)
    twice = normalize_svg_to_coreldraw_layers(once)
    assert twice == once


def test_svg_raster_tracer_keeps_monochrome_artwork_single_color_and_repeatable():
    import numpy as np
    from PIL import Image, ImageDraw
    from app.converters.vector_tracer import _trace_crop_to_paths

    image = Image.new("RGBA", (96, 96), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((12, 12, 84, 84), fill=(20, 20, 20, 255))
    draw.ellipse((34, 34, 62, 62), fill=(255, 255, 255, 0))
    rgba = np.asarray(image)
    first = _trace_crop_to_paths(rgba, 0, 0, 96, 96)
    second = _trace_crop_to_paths(rgba, 0, 0, 96, 96)
    assert first
    assert first == second
    assert len(first) == 1
    assert 'fill="#141414"' in first[0]
    assert 'fill-rule="evenodd"' in first[0]


def test_svg_raster_tracer_preserves_separate_flat_colors():
    import numpy as np
    from PIL import Image, ImageDraw
    from app.converters.vector_tracer import _trace_crop_to_paths

    image = Image.new("RGBA", (100, 60), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((5, 5, 44, 54), fill=(220, 20, 30, 255))
    draw.rectangle((55, 5, 94, 54), fill=(20, 60, 220, 255))
    paths = _trace_crop_to_paths(np.asarray(image), 0, 0, 100, 60)
    fills = {part.split('fill="', 1)[1].split('"', 1)[0] for part in paths}
    assert "#DC141E" in fills
    assert "#143CDC" in fills


def test_svg_raster_tracer_retains_curved_contour_detail():
    import numpy as np
    from PIL import Image, ImageDraw
    from app.converters.vector_tracer import _trace_crop_to_paths

    image = Image.new("RGBA", (180, 140), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((18, 12, 162, 132), fill=(30, 90, 180, 255))
    paths = _trace_crop_to_paths(np.asarray(image), 0, 0, 180, 140)
    assert paths
    # A rounded contour should retain many points, not collapse into a rough polygon.
    line_points = sum(path.count(" L ") for path in paths)
    assert line_points >= 12, f"curve was oversimplified to {line_points} line segments"


def test_svg_raster_tracer_preserves_uniform_semitransparency():
    import numpy as np
    from PIL import Image, ImageDraw
    from app.converters.vector_tracer import _trace_crop_to_paths

    image = Image.new("RGBA", (100, 80), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((10, 10, 90, 70), fill=(30, 120, 210, 128))
    paths = _trace_crop_to_paths(np.asarray(image), 0, 0, 100, 80)
    assert paths
    assert any('fill-opacity="0.5020"' in path for path in paths), paths
    assert all('fill-opacity=' not in path for path in _trace_crop_to_paths(
        np.asarray(Image.new("RGBA", (100, 80), (30, 120, 210, 255))), 0, 0, 100, 80
    ) if path)



def test_raster_svg_preserves_smooth_linear_gradient_as_editable_fill():
    import numpy as np
    from app.converters.vector_tracer import decompose_raster_to_editable_svg

    height, width = 420, 520
    pixels = np.full((height, width, 3), 255, dtype=np.uint8)
    for x in range(100, 420):
        t = (x - 100) / 319
        pixels[110:310, x, :] = [
            int(230 * (1 - t) + 20 * t),
            int(40 + 150 * t),
            int(60 + 80 * t),
        ]

    svg = decompose_raster_to_editable_svg(
        Image.fromarray(pixels),
        520,
        420,
        mode="ocr",
        options=ConversionOptions(auto_ocr=False, preserve_background=False),
    )
    assert "<linearGradient" in svg
    assert 'fill="url(#Artwork_Gradient_' in svg
    assert svg.count("<stop ") >= 5


def test_raster_svg_keeps_flat_colour_artwork_as_solid_fill():
    import numpy as np
    from app.converters.vector_tracer import decompose_raster_to_editable_svg

    pixels = np.full((420, 520, 3), 255, dtype=np.uint8)
    pixels[110:310, 100:420, :] = [20, 80, 180]
    svg = decompose_raster_to_editable_svg(
        Image.fromarray(pixels),
        520,
        420,
        mode="ocr",
        options=ConversionOptions(auto_ocr=False, preserve_background=False),
    )
    assert "<linearGradient" not in svg
    assert "fill=\"#1450B4\"" in svg or "fill=\"#1450B4\"".lower() in svg.lower()


def test_uploaded_gradient_jpeg_exports_gradient_defs_in_complete_svg(tmp_path: Path):
    """Exercise the upload-to-SVG route, not only the isolated colour-tracing helper."""
    import numpy as np
    from app.converters.reverse import convert_doc_to_doc

    height, width = 480, 720
    pixels = np.full((height, width, 3), 248, dtype=np.uint8)
    for x in range(120, 600):
        t = (x - 120) / 479
        pixels[130:350, x, :] = [
            int(235 * (1 - t) + 18 * t),
            int(35 + 155 * t),
            int(55 + 90 * t),
        ]

    source = tmp_path / "gradient_flyer.jpg"
    Image.fromarray(pixels).save(source, quality=98)
    output = tmp_path / "gradient_flyer.svg"
    convert_doc_to_doc(
        source,
        output,
        "svg",
        mode="ocr",
        options=ConversionOptions(auto_ocr=False, preserve_background=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert "<svg" in svg
    assert "<defs>" in svg and "<linearGradient" in svg
    assert 'fill="url(#Artwork_Gradient_' in svg
    assert 'id="Layer_2_Borders_And_Artwork"' in svg


def test_transparent_png_upload_preserves_alpha_in_layered_svg(tmp_path: Path):
    """Preserve real PNG transparency through image loading and complete SVG export."""
    from PIL import Image, ImageDraw
    from app.converters.design_formats import image_to_svg, _load_image_frames

    source = tmp_path / "semi_transparent_logo.png"
    image = Image.new("RGBA", (360, 260), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((65, 55, 295, 205), fill=(200, 24, 48, 128))
    image.save(source)

    frames = _load_image_frames(source)
    assert frames[0].mode == "RGBA"
    assert frames[0].getchannel("A").getextrema() == (0, 128)

    output = tmp_path / "semi_transparent_logo.svg"
    image_to_svg(
        source,
        output,
        mode="ocr",
        options=ConversionOptions(auto_ocr=False, preserve_background=True),
    )
    svg = output.read_text(encoding="utf-8")
    assert "<svg" in svg
    assert 'id="Page_Background"' not in svg
    assert 'id="Layer_2_Borders_And_Artwork"' in svg
    assert 'fill-opacity="0.5020"' in svg or 'fill-opacity="0.502"' in svg


def test_native_vector_pdf_exports_editable_paths_and_opacity(tmp_path: Path):
    """Native PDF artwork must stay vector instead of passing through raster tracing."""
    import fitz
    from app.converters.design_formats import pdf_to_svg

    source = tmp_path / "native_vector_artwork.pdf"
    output = tmp_path / "native_vector_artwork.svg"

    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(
        fitz.Rect(40, 40, 220, 180),
        color=(0.1, 0.2, 0.8),
        fill=(0.9, 0.1, 0.2),
        fill_opacity=0.5,
        width=2,
    )
    page.draw_circle(
        fitz.Point(300, 120),
        55,
        color=(0.1, 0.6, 0.2),
        fill=(0.1, 0.8, 0.3),
        fill_opacity=1,
    )
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert 'id="Layer_3_Shapes_And_Lines"' in svg
    assert svg.count("<path") >= 2
    assert "fill-opacity" in svg
    assert "data:image/" not in svg


def test_mixed_image_and_vector_pdf_preserves_native_overlays(tmp_path: Path):
    """A scan-like background must not force overlaid PDF vectors through raster tracing."""
    source = tmp_path / "mixed_image_vector.pdf"
    output = tmp_path / "mixed_image_vector.svg"

    background = Image.new("RGB", (800, 600), "white")
    draw = ImageDraw.Draw(background)
    for x in range(0, 800, 40):
        draw.line((x, 0, x, 600), fill=(235, 238, 242), width=1)
    for y in range(0, 600, 40):
        draw.line((0, y, 800, y), fill=(235, 238, 242), width=1)
    image_path = tmp_path / "background.png"
    background.save(image_path)

    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.insert_image(page.rect, filename=str(image_path))
    page.draw_rect(fitz.Rect(30, 30, 120, 100), color=(1, 0, 0), fill=(1, 0.8, 0.8))
    page.draw_circle(fitz.Point(200, 80), 35, color=(0, 0, 1), fill=(0.7, 0.7, 1))
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert svg.count("<path") >= 2
    assert "data:image/" in svg
    assert 'id="Layer_3_Shapes_And_Lines"' in svg


def test_native_pdf_svg_preserves_clipping_paths_and_opacity(tmp_path: Path):
    """Native PDF clipping paths and shape opacity should remain editable in SVG."""
    source = tmp_path / "clipped_vector.pdf"
    output = tmp_path / "clipped_vector.svg"

    doc = fitz.open()
    page = doc.new_page(width=300, height=200)
    page.draw_rect(
        fitz.Rect(20, 20, 180, 160),
        color=(0.1, 0.2, 0.8),
        fill=(0.9, 0.1, 0.2),
        fill_opacity=0.45,
    )

    # Append a real PDF clipping path to the page content stream.
    content_xrefs = page.get_contents()
    assert content_xrefs
    content_xref = content_xrefs[-1]
    original_stream = doc.xref_stream(content_xref) or b""
    doc.update_stream(
        content_xref,
        original_stream + b"\nq 40 40 90 90 re W n 0 0 1 rg 0 0 220 180 re f Q\n",
    )
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert "<clipPath" in svg
    assert 'clip-path="url(#clip_1)"' in svg
    assert "fill-opacity" in svg


def test_svg_layer_normalizer_preserves_effect_definitions_and_group_state():
    """Layer wrapping must not detach masks, clips, opacity, or blend styling."""
    from app.converters.vector_tracer import normalize_svg_to_coreldraw_layers

    source_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" '
        'viewBox="0 0 200 100">'
        '<defs>'
        '<clipPath id="clipA"><rect x="10" y="10" width="80" height="80"/></clipPath>'
        '<mask id="maskA"><rect width="100%" height="100%" fill="white"/>'
        '<circle cx="50" cy="50" r="15" fill="black"/></mask>'
        '</defs>'
        '<g id="outer" opacity="0.6" '
        'style="isolation:isolate;mix-blend-mode:multiply" clip-path="url(#clipA)">'
        '<g id="inner" mask="url(#maskA)">'
        '<path d="M0 0 H100 V100 H0 Z" fill="#ff0000"/>'
        '</g></g></svg>'
    )

    normalized = normalize_svg_to_coreldraw_layers(source_svg)
    assert '<clipPath id="clipA"' in normalized
    assert 'clip-path="url(#clipA)"' in normalized
    assert '<mask id="maskA"' in normalized
    assert 'mask="url(#maskA)"' in normalized
    assert 'opacity="0.6"' in normalized
    assert "mix-blend-mode:multiply" in normalized
    assert "isolation:isolate" in normalized


def test_native_pdf_transparency_group_exports_editable_children_and_alpha(tmp_path: Path):
    """An isolated PDF transparency group should retain vector children and alpha."""
    source = tmp_path / "transparency_group.pdf"
    output = tmp_path / "transparency_group.svg"

    doc = fitz.open()
    page = doc.new_page(width=300, height=200)

    # Build a small Form XObject with a genuine PDF transparency group and
    # a shared alpha graphics state, then invoke it from the page resources.
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        "<< /Type /ExtGState /ca 0.5 /CA 0.5 >>",
    )
    form = doc.get_new_xref()
    doc.update_object(
        form,
        f"<< /Type /XObject /Subtype /Form /FormType 1 /BBox [0 0 300 200] "
        f"/Resources << /ExtGState << /GS1 {graphics_state} 0 R >> >> "
        f"/Group << /S /Transparency /I true /K false >> >>",
    )
    doc.update_stream(
        form,
        b"q /GS1 gs 1 0 0 rg 20 20 130 130 re f "
        b"0 0 1 rg 80 50 130 130 re f Q",
    )
    doc.xref_set_key(
        page.xref,
        "Resources",
        f"<< /XObject << /Fm1 {form} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, b"/Fm1 Do")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert svg.count("<path") >= 2
    assert svg.count('fill-opacity=".5"') >= 2


def test_native_pdf_image_soft_mask_is_preserved_in_svg(tmp_path: Path):
    """PDF image soft masks should become SVG masks, not opaque flattened images."""
    source = tmp_path / "image_soft_mask.pdf"
    output = tmp_path / "image_soft_mask.svg"
    rgb_path = tmp_path / "soft_mask_rgb.png"
    alpha_path = tmp_path / "soft_mask_alpha.png"

    rgb_image = Image.new("RGB", (160, 120), (230, 30, 30))
    alpha_image = Image.new("L", (160, 120), 0)
    ImageDraw.Draw(alpha_image).ellipse((10, 10, 150, 110), fill=128)
    rgb_image.save(rgb_path)
    alpha_image.save(alpha_path)

    doc = fitz.open()
    page = doc.new_page(width=320, height=240)
    image_rect = fitz.Rect(40, 40, 280, 220)
    page.insert_image(image_rect, filename=str(rgb_path))
    page.insert_image(image_rect, filename=str(alpha_path))

    image_refs = page.get_images(full=True)
    assert len(image_refs) == 2
    rgb_xref, alpha_xref = image_refs[0][0], image_refs[1][0]
    doc.xref_set_key(rgb_xref, "SMask", f"{alpha_xref} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert "<mask id=" in svg
    assert 'mask="url(#' in svg
    # The soft-mask bitmap is embedded in the mask definition, while the
    # original colour image remains a separate embedded SVG image.
    assert svg.count("<image") >= 3
    assert "data:image/png;base64" in svg


def test_native_pdf_blend_mode_is_preserved_as_svg_style(tmp_path: Path):
    """PDF blend modes should remain attached to their editable SVG artwork."""
    source = tmp_path / "blend_mode.pdf"
    output = tmp_path / "blend_mode.svg"

    doc = fitz.open()
    page = doc.new_page(width=240, height=180)
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        "<< /Type /ExtGState /BM /Multiply /ca 0.8 /CA 0.8 >>",
    )
    resources = doc.get_new_xref()
    doc.update_object(
        resources,
        f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 1 0 0 rg 20 20 130 120 re f "
        b"/GS1 gs 0 0 1 rg 80 50 130 120 re f Q",
    )
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert svg.count("<path") >= 2
    assert "mix-blend-mode:multiply" in svg


def test_native_pdf_luminosity_soft_mask_is_exported_as_luminance_mask(
    tmp_path: Path,
):
    """PDF luminosity soft masks should retain their SVG luminance semantics."""
    source = tmp_path / "luminosity_soft_mask.pdf"
    output = tmp_path / "luminosity_soft_mask.svg"

    doc = fitz.open()
    page = doc.new_page(width=240, height=180)

    mask_form = doc.get_new_xref()
    doc.update_object(
        mask_form,
        "<< /Type /XObject /Subtype /Form /FormType 1 "
        "/BBox [0 0 160 140] "
        "/Group << /S /Transparency /CS /DeviceGray >> >>",
    )
    doc.update_stream(
        mask_form,
        b"q 0.65 g 0 0 160 140 re f Q",
    )
    soft_mask = doc.get_new_xref()
    doc.update_object(
        soft_mask,
        f"<< /S /Luminosity /G {mask_form} 0 R /BC [0.25] >>",
    )
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        f"<< /Type /ExtGState /SMask {soft_mask} 0 R >>",
    )
    resources = doc.get_new_xref()
    doc.update_object(
        resources,
        f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 1 0 0 rg 20 20 180 140 re f "
        b"/GS1 gs 0 0 1 rg 20 20 180 140 re f Q",
    )
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert '<mask id="mask_1" mask-type="luminance">' in svg
    assert 'mask="url(#mask_1)"' in svg
    assert 'fill="#a6a6a6"' in svg
    assert 'fill="#404040"' in svg


def test_native_pdf_luminosity_soft_mask_uses_default_black_backdrop(tmp_path: Path):
    """An omitted PDF luminosity-mask /BC defaults to black in DeviceGray."""
    source = tmp_path / "luminosity_soft_mask_default_bc.pdf"
    output = tmp_path / "luminosity_soft_mask_default_bc.svg"

    doc = fitz.open()
    page = doc.new_page(width=240, height=180)

    mask_form = doc.get_new_xref()
    doc.update_object(
        mask_form,
        "<< /Type /XObject /Subtype /Form /FormType 1 "
        "/BBox [0 0 160 140] "
        "/Group << /S /Transparency /CS /DeviceGray >> >>",
    )
    doc.update_stream(mask_form, b"q 0.65 g 0 0 160 140 re f Q")
    soft_mask = doc.get_new_xref()
    doc.update_object(
        soft_mask,
        f"<< /S /Luminosity /G {mask_form} 0 R >>",
    )
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        f"<< /Type /ExtGState /SMask {soft_mask} 0 R >>",
    )
    resources = doc.get_new_xref()
    doc.update_object(
        resources,
        f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 1 0 0 rg 20 20 180 140 re f "
        b"/GS1 gs 0 0 1 rg 20 20 180 140 re f Q",
    )
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert '<mask id="mask_1" mask-type="luminance">' in svg
    assert 'mask="url(#mask_1)"' in svg
    assert 'fill="#a6a6a6"' in svg
    assert 'fill="#000000"' in svg


def test_native_pdf_multiple_luminosity_masks_share_backdrop_safely(tmp_path: Path):
    """Multiple masks can be patched together when their backdrop is identical."""
    def export_two_masks(name: str, backdrop_values: tuple[str, str]):
        source = tmp_path / f"{name}.pdf"
        output = tmp_path / f"{name}.svg"
        doc = fitz.open()
        page = doc.new_page(width=400, height=220)
        graphics_states = []
        for index, backdrop_value in enumerate(backdrop_values, start=1):
            form = doc.get_new_xref()
            doc.update_object(
                form,
                "<< /Type /XObject /Subtype /Form /FormType 1 "
                "/BBox [0 0 120 160] "
                "/Group << /S /Transparency /CS /DeviceGray >> >>",
            )
            doc.update_stream(
                form,
                f"q {0.35 * index} g 0 0 120 160 re f Q".encode(),
            )
            soft_mask = doc.get_new_xref()
            doc.update_object(
                soft_mask,
                f"<< /S /Luminosity /G {form} 0 R /BC [{backdrop_value}] >>",
            )
            graphics_state = doc.get_new_xref()
            doc.update_object(
                graphics_state,
                f"<< /Type /ExtGState /SMask {soft_mask} 0 R >>",
            )
            graphics_states.append(graphics_state)

        resources = doc.get_new_xref()
        doc.update_object(
            resources,
            f"<< /ExtGState << /GS1 {graphics_states[0]} 0 R "
            f"/GS2 {graphics_states[1]} 0 R >> >>",
        )
        content_xref = doc.get_new_xref()
        doc.update_object(content_xref, "<<>>")
        doc.update_stream(
            content_xref,
            b"q 1 0 0 rg 10 20 150 170 re f /GS1 gs "
            b"0 0 1 rg 10 20 150 170 re f Q "
            b"q /GS2 gs 200 20 150 170 re f Q",
        )
        doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
        doc.xref_set_key(page.xref, "Contents", f"{content_xref} 0 R")
        doc.save(source)
        doc.close()

        warnings = []
        pdf_to_svg(
            source,
            output,
            mode="exact",
            options=ConversionOptions(auto_ocr=False),
            warnings=warnings,
        )
        return output.read_text(encoding="utf-8"), warnings

    same_svg, same_warnings = export_two_masks("same_backdrop_masks", ("0.2", "0.2"))
    assert same_svg.count('mask-type="luminance"') == 2
    assert same_svg.count('fill="#333333"') == 2
    assert "<rect" in same_svg
    assert not any("different backdrop colours" in warning for warning in same_warnings)

    different_svg, different_warnings = export_two_masks(
        "different_backdrop_masks", ("0.2", "0.8")
    )
    assert different_svg.count('mask-type="luminance"') == 2
    assert different_svg.count('fill="white"') == 2
    assert any("different backdrop colours" in warning for warning in different_warnings)



def test_native_pdf_luminosity_masks_are_scoped_to_their_page(tmp_path: Path):
    """Masks on another page must not affect the current page's backdrop."""
    source = tmp_path / "page_scoped_luminosity_masks.pdf"
    output = tmp_path / "page_scoped_luminosity_masks.svg"
    doc = fitz.open()

    for backdrop in (0.25, 0.75):
        page = doc.new_page(width=240, height=180)
        form = doc.get_new_xref()
        doc.update_object(
            form,
            "<< /Type /XObject /Subtype /Form /FormType 1 "
            "/BBox [0 0 160 140] "
            "/Group << /S /Transparency /CS /DeviceGray >> >>",
        )
        doc.update_stream(form, b"q 0.65 g 0 0 160 140 re f Q")
        soft_mask = doc.get_new_xref()
        doc.update_object(
            soft_mask,
            f"<< /S /Luminosity /G {form} 0 R /BC [{backdrop}] >>",
        )
        graphics_state = doc.get_new_xref()
        doc.update_object(
            graphics_state,
            f"<< /Type /ExtGState /SMask {soft_mask} 0 R >>",
        )
        resources = doc.get_new_xref()
        doc.update_object(
            resources,
            f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
        )
        content = doc.get_new_xref()
        doc.update_object(content, "<<>>")
        doc.update_stream(
            content,
            b"q 1 0 0 rg 20 20 180 140 re f "
            b"/GS1 gs 0 0 1 rg 20 20 180 140 re f Q",
        )
        doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
        doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")

    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert 'fill="#404040"' in svg
    assert 'fill="#bfbfbf"' in svg
    assert 'id="Page_1"' in svg
    assert 'id="Page_2"' in svg



def test_native_pdf_luminosity_mask_uses_inherited_page_resources(tmp_path: Path):
    """A page should resolve soft masks inherited from its page-tree parent."""
    source = tmp_path / "inherited_luminosity_resources.pdf"
    output = tmp_path / "inherited_luminosity_resources.svg"
    doc = fitz.open()
    page = doc.new_page(width=240, height=180)

    form = doc.get_new_xref()
    doc.update_object(
        form,
        "<< /Type /XObject /Subtype /Form /FormType 1 "
        "/BBox [0 0 160 140] "
        "/Group << /S /Transparency /CS /DeviceGray >> >>",
    )
    doc.update_stream(form, b"q 0.65 g 0 0 160 140 re f Q")
    soft_mask = doc.get_new_xref()
    doc.update_object(
        soft_mask,
        f"<< /S /Luminosity /G {form} 0 R /BC [0.4] >>",
    )
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        f"<< /Type /ExtGState /SMask {soft_mask} 0 R >>",
    )
    resources = doc.get_new_xref()
    doc.update_object(
        resources,
        f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 1 0 0 rg 20 20 180 140 re f "
        b"/GS1 gs 0 0 1 rg 20 20 180 140 re f Q",
    )
    doc.xref_set_key(page.xref, "Resources", "null")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    pages_kind, pages_value = doc.xref_get_key(doc.pdf_catalog(), "Pages")
    assert pages_kind == "xref"
    pages_xref = int(pages_value.split()[0])
    doc.xref_set_key(pages_xref, "Resources", f"{resources} 0 R")
    doc.save(source)
    doc.close()

    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
    )

    svg = output.read_text(encoding="utf-8")
    assert '<mask id="mask_1" mask-type="luminance">' in svg
    assert 'fill="#666666"' in svg



def test_native_pdf_inline_luminosity_soft_mask_backdrop_is_preserved(tmp_path: Path):
    """Inline ExtGState /SMask dictionaries should preserve their explicit /BC."""
    source = tmp_path / "inline_luminosity_soft_mask.pdf"
    output = tmp_path / "inline_luminosity_soft_mask.svg"

    doc = fitz.open()
    page = doc.new_page(width=240, height=180)
    mask_form = doc.get_new_xref()
    doc.update_object(
        mask_form,
        "<< /Type /XObject /Subtype /Form /FormType 1 "
        "/BBox [0 0 160 140] "
        "/Group << /S /Transparency /CS /DeviceGray >> >>",
    )
    doc.update_stream(mask_form, b"q 0.65 g 0 0 160 140 re f Q")
    graphics_state = doc.get_new_xref()
    doc.update_object(
        graphics_state,
        f"<< /Type /ExtGState /SMask << /S /Luminosity "
        f"/G {mask_form} 0 R /BC [0.4] >> >>",
    )
    resources = doc.get_new_xref()
    doc.update_object(
        resources,
        f"<< /ExtGState << /GS1 {graphics_state} 0 R >> >>",
    )
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 1 0 0 rg 20 20 180 140 re f "
        b"/GS1 gs 0 0 1 rg 20 20 180 140 re f Q",
    )
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.save(source)
    doc.close()

    warnings = []
    pdf_to_svg(
        source,
        output,
        mode="exact",
        options=ConversionOptions(auto_ocr=False),
        warnings=warnings,
    )

    svg = output.read_text(encoding="utf-8")
    assert '<mask id="mask_1" mask-type="luminance">' in svg
    assert 'mask="url(#mask_1)"' in svg
    assert 'fill="#a6a6a6"' in svg
    assert 'fill="#666666"' in svg
    assert not any("inline luminosity soft-mask" in warning for warning in warnings)
