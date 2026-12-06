from __future__ import annotations
import base64
import csv
import html as html_lib
import io
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

import fitz
import markdown as md_lib
from bs4 import BeautifulSoup

from app.models import ConversionOptions
from app.utils.fonts import parse_page_range, resolve_font_name
from app.utils.office import (
    excel_to_pdf_com,
    find_libreoffice_exe,
    html_to_pdf_chrome,
    libreoffice_convert,
    ppt_to_pdf_com,
    word_convert,
)

THEMES = {
    "paper": {
        "bg": "#FFFFFF",
        "surface": "#F8FAFC",
        "text": "#0F172A",
        "muted": "#64748B",
        "border": "#E2E8F0",
        "accent": "#3B5BDB",
        "code_bg": "#F1F5F9",
        "table_head": "#EEF2FF",
    },
    "cream": {
        "bg": "#FDFBF7",
        "surface": "#F7F3EA",
        "text": "#292524",
        "muted": "#78716C",
        "border": "#E7E0D3",
        "accent": "#9A3412",
        "code_bg": "#F3EDE1",
        "table_head": "#EFE7D6",
    },
    "midnight": {
        "bg": "#0D1117",
        "surface": "#161B22",
        "text": "#F1F5F9",
        "muted": "#94A3B8",
        "border": "#262C36",
        "accent": "#5C7CFA",
        "code_bg": "#1E263D",
        "table_head": "#1E263D",
    },
}


def _theme_css(theme_name: str, font_family: str = "Segoe UI", mono_family: str = "Consolas", preserve_bg: bool = True) -> str:
    t = THEMES.get(theme_name, THEMES["paper"])
    bg = t["bg"] if preserve_bg else "#FFFFFF"
    text = t["text"] if preserve_bg else "#0F172A"
    return f"""
@page {{
    size: A4;
    margin: 18mm 16mm;
    background: {bg};
}}
* {{
    box-sizing: border-box;
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
}}
html, body {{
    margin: 0;
    padding: 0;
    background-color: {bg};
    color: {text};
    font-family: '{font_family}', 'Segoe UI', Arial, sans-serif;
    font-size: 10.5pt;
    line-height: 1.6;
}}
h1, h2, h3, h4, h5, h6 {{
    color: {text};
    margin-top: 1.2em;
    margin-bottom: 0.45em;
    line-height: 1.3;
    page-break-after: avoid;
}}
h1 {{ font-size: 20pt; border-bottom: 1.5px solid {t['border']}; padding-bottom: 6px; }}
h2 {{ font-size: 15pt; }}
h3 {{ font-size: 12.5pt; }}
p {{ margin: 0 0 0.75em 0; }}
a {{ color: {t['accent']}; text-decoration: none; }}
code, pre {{
    font-family: '{mono_family}', Consolas, 'Courier New', monospace;
    background: {t['code_bg']};
    border-radius: 5px;
}}
code {{ padding: 2px 5px; font-size: 9.2pt; }}
pre {{
    padding: 12px 14px;
    border: 1px solid {t['border']};
    overflow-wrap: break-word;
    white-space: pre-wrap;
    font-size: 9pt;
    line-height: 1.5;
    page-break-inside: avoid;
}}
blockquote {{
    margin: 0.8em 0;
    padding: 8px 14px;
    border-left: 3.5px solid {t['accent']};
    background: {t['surface']};
    color: {t['muted']};
}}
table {{
    width: 100%;
    border-collapse: collapse;
    margin: 1em 0;
    font-size: 9.5pt;
}}
th, td {{
    border: 1px solid {t['border']};
    padding: 7px 10px;
    text-align: left;
    vertical-align: top;
}}
th {{
    background: {t['table_head']};
    font-weight: 600;
}}
tr:nth-child(even) td {{
    background: {t['surface']};
}}
"""


def _wrap_html(body_html: str, title: str, css: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html_lib.escape(title)}</title>
<style>
{css}
</style>
</head>
<body>
{body_html}
</body>
</html>"""


def _apply_docx_font_overrides(src_docx: Path, dst_docx: Path, font_overrides: Dict[str, str]) -> None:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(src_docx))
    norm_overrides = {k.lower(): v for k, v in font_overrides.items() if v}

    def map_name(name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        low = name.lower()
        if low in norm_overrides:
            return norm_overrides[low]
        return None

    for style in doc.styles:
        try:
            if style.font and style.font.name:
                rep = map_name(style.font.name)
                if rep:
                    style.font.name = rep
        except Exception:
            pass

    def patch_runs(runs):
        for r in runs:
            if r.font.name:
                rep = map_name(r.font.name)
                if rep:
                    r.font.name = rep

    for p in doc.paragraphs:
        patch_runs(p.runs)
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    patch_runs(p.runs)

    # Also patch w:rFonts XML directly
    for rFonts in doc.element.xpath(".//*[local-name()='rFonts']"):
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            val = rFonts.get(qn(attr))
            if val:
                rep = map_name(val)
                if rep:
                    rFonts.set(qn(attr), rep)

    doc.save(str(dst_docx))


def _docx_to_html_fallback(docx_path: Path, options: ConversionOptions) -> str:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(docx_path))
    bg_hex = "#FFFFFF"
    bg_elem = doc.element.find(qn("w:background"))
    if bg_elem is not None and options.preserve_background:
        col = bg_elem.get(qn("w:color"))
        if col and col.lower() not in ("auto", "ffffff"):
            bg_hex = f"#{col.upper()}"

    def run_to_html(r, p_style=None) -> str:
        txt = html_lib.escape(r.text or "").replace("\n", "<br/>")
        if not txt:
            return ""
        styles = []
        fname = r.font.name or (p_style.font.name if p_style and p_style.font else None)
        if fname:
            fname = resolve_font_name(fname, options.font_overrides)
            styles.append(f"font-family: '{html_lib.escape(fname)}', sans-serif")
        sz = r.font.size or (p_style.font.size if p_style and p_style.font else None)
        if sz:
            styles.append(f"font-size: {sz.pt:.2f}pt")
        if r.bold:
            styles.append("font-weight: bold")
        if r.italic:
            styles.append("font-style: italic")
        decs = []
        if r.underline:
            decs.append("underline")
        if r.font.strike:
            decs.append("line-through")
        if decs:
            styles.append(f"text-decoration: {' '.join(decs)}")
        if r.font.color and r.font.color.rgb:
            styles.append(f"color: #{str(r.font.color.rgb)}")
        rPr = r._r.find(qn("w:rPr"))
        if rPr is not None:
            shd = rPr.find(qn("w:shd"))
            if shd is not None:
                fill = shd.get(qn("w:fill"))
                if fill and fill.lower() not in ("auto", "clear"):
                    styles.append(f"background-color: #{fill}")
            hl = rPr.find(qn("w:highlight"))
            if hl is not None:
                val = hl.get(qn("w:val"))
                if val:
                    styles.append(f"background-color: {val}")
        style_attr = f' style="{"; ".join(styles)}"' if styles else ""
        return f"<span{style_attr}>{txt}</span>"

    parts: List[str] = []
    # Iterate body children in order (paragraphs and tables)
    for child in doc.element.body:
        tag = child.tag.split("}")[-1]
        if tag == "p":
            from docx.text.paragraph import Paragraph
            p = Paragraph(child, doc)
            p_styles = []
            pPr = child.find(qn("w:pPr"))
            if pPr is not None:
                shd = pPr.find(qn("w:shd"))
                if shd is not None:
                    fill = shd.get(qn("w:fill"))
                    if fill and fill.lower() not in ("auto", "clear"):
                        p_styles.append(f"background-color: #{fill}; padding: 4px 8px; border-radius: 4px;")
            inner = "".join(run_to_html(r, p.style) for r in p.runs) or "&nbsp;"
            sname = (p.style.name or "").lower() if p.style else ""
            el = "p"
            if sname.startswith("heading 1"):
                el = "h1"
            elif sname.startswith("heading 2"):
                el = "h2"
            elif sname.startswith("heading 3"):
                el = "h3"
            st = f' style="{"".join(p_styles)}"' if p_styles else ""
            parts.append(f"<{el}{st}>{inner}</{el}>")
        elif tag == "tbl":
            from docx.table import Table
            tbl = Table(child, doc)
            rows_html = []
            for row in tbl.rows:
                cells_html = []
                for cell in row.cells:
                    cell_bg = ""
                    tcPr = cell._tc.find(qn("w:tcPr"))
                    if tcPr is not None:
                        shd = tcPr.find(qn("w:shd"))
                        if shd is not None:
                            fill = shd.get(qn("w:fill"))
                            if fill and fill.lower() not in ("auto", "clear"):
                                cell_bg = f"background-color: #{fill};"
                    cell_inner = "<br/>".join(
                        "".join(run_to_html(r, p.style) for r in p.runs) for p in cell.paragraphs
                    )
                    cells_html.append(f'<td style="{cell_bg} border: 1px solid #CBD5E1; padding: 6px 8px;">{cell_inner}</td>')
                rows_html.append(f"<tr>{''.join(cells_html)}</tr>")
            parts.append(f'<table style="width:100%; border-collapse:collapse; margin:10px 0;">{"".join(rows_html)}</table>')

    css = f"""
    @page {{ size: A4; margin: 18mm 16mm; background: {bg_hex}; }}
    * {{ -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
    html, body {{ background-color: {bg_hex}; font-family: 'Calibri', 'Segoe UI', Arial, sans-serif; margin: 0; padding: 0; }}
    """
    return _wrap_html("\n".join(parts), docx_path.stem, css)


def _rtf_to_html(rtf_path: Path, options: ConversionOptions) -> str:
    from striprtf.striprtf import rtf_to_text
    raw = rtf_path.read_text(encoding="utf-8", errors="ignore")
    text = rtf_to_text(raw)
    paras = "".join(f"<p>{html_lib.escape(line) or '&nbsp;'}</p>" for line in text.splitlines())
    return _wrap_html(paras, rtf_path.stem, _theme_css(options.effective_theme, preserve_bg=options.preserve_background))


def _odt_to_html(odt_path: Path, options: ConversionOptions) -> str:
    from odf.opendocument import load
    from odf.text import P, H
    from odf import teletype

    doc = load(str(odt_path))
    parts: List[str] = []
    for elem in doc.text.childNodes:
        tag = elem.qname[1] if hasattr(elem, "qname") else ""
        txt = html_lib.escape(teletype.extractText(elem))
        if not txt.strip():
            continue
        if tag == "h":
            parts.append(f"<h2>{txt}</h2>")
        else:
            parts.append(f"<p>{txt}</p>")
    return _wrap_html("\n".join(parts), odt_path.stem, _theme_css(options.effective_theme, preserve_bg=options.preserve_background))


def _pptx_to_html(pptx_path: Path, options: ConversionOptions) -> str:
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    slides_html: List[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        items: List[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    txt = html_lib.escape(p.text or "").strip()
                    if txt:
                        items.append(f"<p>{txt}</p>")
            if shape.has_table:
                rows = []
                for row in shape.table.rows:
                    tds = "".join(f"<td>{html_lib.escape(c.text)}</td>" for c in row.cells)
                    rows.append(f"<tr>{tds}</tr>")
                items.append(f"<table>{''.join(rows)}</table>")
        slides_html.append(
            f'<div style="border:1px solid #CBD5E1; border-radius:8px; padding:18px; margin-bottom:20px; page-break-after:always;">'
            f'<div style="font-size:9pt; color:#64748B; margin-bottom:8px;">Slide {idx}</div>'
            f'{"".join(items) or "<p><em>(Empty slide)</em></p>"}</div>'
        )
    return _wrap_html("\n".join(slides_html), pptx_path.stem, _theme_css(options.effective_theme, preserve_bg=options.preserve_background))


def _xlsx_to_html(xlsx_path: Path, options: ConversionOptions) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True)
    parts: List[str] = []
    for name in wb.sheetnames:
        ws = wb[name]
        parts.append(f"<h2>{html_lib.escape(name)}</h2>")
        rows_html: List[str] = []
        for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
            if all(v is None for v in row):
                continue
            tag = "th" if r_idx == 0 else "td"
            cells = "".join(f"<{tag}>{html_lib.escape('' if v is None else str(v))}</{tag}>" for v in row)
            rows_html.append(f"<tr>{cells}</tr>")
        parts.append(f"<table>{''.join(rows_html)}</table>")
    return _wrap_html("\n".join(parts), xlsx_path.stem, _theme_css(options.effective_theme, preserve_bg=options.preserve_background))


def _highlight_json_html(raw_text: str, theme_name: str) -> str:
    try:
        parsed = json.loads(raw_text)
        pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
    except Exception:
        pretty = raw_text

    is_dark = theme_name == "midnight"
    key_col = "#79C0FF" if is_dark else "#1D4ED8"
    str_col = "#A5D6FF" if is_dark else "#047857"
    num_col = "#FFA657" if is_dark else "#B45309"
    bool_col = "#FF7B72" if is_dark else "#BE185D"

    escaped = html_lib.escape(pretty)
    token_re = re.compile(
        r'(&quot;(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\&]|&(?!quot;))*&quot;(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)'
    )

    def repl(m):
        s = m.group(0)
        if s.startswith("&quot;"):
            if s.endswith(":"):
                return f'<span style="color:{key_col};font-weight:600;">{s}</span>'
            return f'<span style="color:{str_col};">{s}</span>'
        if s in ("true", "false", "null"):
            return f'<span style="color:{bool_col};font-weight:600;">{s}</span>'
        return f'<span style="color:{num_col};">{s}</span>'

    highlighted = token_re.sub(repl, escaped)
    return f"<pre><code>{highlighted}</code></pre>"


def _highlight_xml_html(raw_text: str, theme_name: str) -> str:
    try:
        from lxml import etree
        parser = etree.XMLParser(remove_blank_text=True)
        root = etree.fromstring(raw_text.encode("utf-8"), parser=parser)
        pretty = etree.tostring(root, pretty_print=True, encoding="unicode")
    except Exception:
        pretty = raw_text
    is_dark = theme_name == "midnight"
    tag_col = "#7EE787" if is_dark else "#1D4ED8"
    escaped = html_lib.escape(pretty)
    escaped = re.sub(r"(&lt;/?[\w:\-]+)", rf'<span style="color:{tag_col};font-weight:600;">\1</span>', escaped)
    return f"<pre><code>{escaped}</code></pre>"


def _epub_to_html(epub_path: Path, options: ConversionOptions) -> str:
    import ebooklib
    from ebooklib import epub

    book = epub.read_epub(str(epub_path))
    image_map: Dict[str, str] = {}
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        b64 = base64.b64encode(item.get_content()).decode("ascii")
        mime = item.media_type or "image/png"
        image_map[item.get_name()] = f"data:{mime};base64,{b64}"
        image_map[Path(item.get_name()).name] = f"data:{mime};base64,{b64}"

    chapters: List[str] = []
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        soup = BeautifulSoup(item.get_content(), "lxml")
        for img in soup.find_all("img"):
            src = img.get("src", "")
            key = Path(src).name
            if src in image_map:
                img["src"] = image_map[src]
            elif key in image_map:
                img["src"] = image_map[key]
        body = soup.body
        if body:
            inner = "".join(str(c) for c in body.contents)
            if inner.strip():
                chapters.append(f'<section style="page-break-after: always;">{inner}</section>')

    return _wrap_html("\n".join(chapters) or "<p>(Empty EPUB)</p>", epub_path.stem, _theme_css(options.effective_theme, preserve_bg=options.preserve_background))


def _build_rich_html_for_text_formats(input_path: Path, ext: str, options: ConversionOptions) -> str:
    raw = input_path.read_text(encoding="utf-8", errors="ignore")
    font_family = resolve_font_name("Segoe UI", options.font_overrides)
    mono_family = resolve_font_name("Consolas", options.font_overrides)
    css = _theme_css(options.effective_theme, font_family=font_family, mono_family=mono_family, preserve_bg=options.preserve_background)

    if ext in ("html", "htm"):
        soup = BeautifulSoup(raw, "lxml")
        style_tag = soup.new_tag("style")
        bg_rule = "" if options.preserve_background else "html, body { background: #FFFFFF !important; background-image: none !important; }"
        style_tag.string = (
            "@page { size: A4; margin: 14mm; }\n"
            "* { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }\n"
            + bg_rule
        )
        if soup.head:
            soup.head.append(style_tag)
        else:
            head = soup.new_tag("head")
            head.append(style_tag)
            if soup.html:
                soup.html.insert(0, head)
            else:
                return _wrap_html(raw, input_path.stem, css)
        return str(soup)

    if ext == "md":
        body = md_lib.markdown(
            raw,
            extensions=["tables", "fenced_code", "toc", "nl2br", "sane_lists"],
        )
        return _wrap_html(body, input_path.stem, css)

    if ext == "csv":
        reader = csv.reader(io.StringIO(raw))
        rows_html: List[str] = []
        for idx, row in enumerate(reader):
            tag = "th" if idx == 0 else "td"
            tds = "".join(f"<{tag}>{html_lib.escape(c)}</{tag}>" for c in row)
            rows_html.append(f"<tr>{tds}</tr>")
        body = f"<h1>{html_lib.escape(input_path.name)}</h1><table>{''.join(rows_html)}</table>"
        return _wrap_html(body, input_path.stem, css)

    if ext == "json":
        body = f"<h1>{html_lib.escape(input_path.name)}</h1>{_highlight_json_html(raw, options.effective_theme)}"
        return _wrap_html(body, input_path.stem, css)

    if ext == "xml":
        body = f"<h1>{html_lib.escape(input_path.name)}</h1>{_highlight_xml_html(raw, options.effective_theme)}"
        return _wrap_html(body, input_path.stem, css)

    if ext == "log":
        lines = raw.splitlines()
        numbered = []
        for idx, ln in enumerate(lines, start=1):
            esc = html_lib.escape(ln)
            color = ""
            if re.search(r"\b(ERROR|FATAL|CRITICAL|EXCEPTION)\b", ln, re.I):
                color = "color: #EF4444; font-weight: 600;"
            elif re.search(r"\bWARN(ING)?\b", ln, re.I):
                color = "color: #F59E0B;"
            numbered.append(
                f'<div><span style="color:#94A3B8; user-select:none; margin-right:12px;">{idx:4d}</span>'
                f'<span style="{color}">{esc}</span></div>'
            )
        body = f"<h2>{html_lib.escape(input_path.name)}</h2><pre><code>{''.join(numbered)}</code></pre>"
        return _wrap_html(body, input_path.stem, css)

    # .txt or generic text
    paras = []
    for block in raw.split("\n\n"):
        escaped_lines = "<br/>".join(html_lib.escape(line) for line in block.splitlines())
        paras.append(f"<p>{escaped_lines or '&nbsp;'}</p>")
    return _wrap_html("\n".join(paras), input_path.stem, css)


def _slice_pdf_pages(pdf_path: Path, page_range: str) -> None:
    if not page_range or not page_range.strip():
        return
    doc = fitz.open(str(pdf_path))
    try:
        indices = parse_page_range(page_range, len(doc))
        if len(indices) < len(doc):
            doc.select(indices)
            tmp = pdf_path.with_suffix(".slice.pdf")
            doc.save(str(tmp))
            doc.close()
            shutil.move(str(tmp), str(pdf_path))
    finally:
        if not doc.is_closed:
            doc.close()


def convert_to_pdf(
    input_path: Path,
    output_pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    ext = input_path.suffix.lower().lstrip(".")
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if ext == "pdf":
        shutil.copy2(str(input_path), str(output_pdf_path))
        _slice_pdf_pages(output_pdf_path, options.page_range)
        return output_pdf_path

    if ext in ("docx", "doc", "rtf", "odt"):
        with tempfile.TemporaryDirectory(prefix="docmorph_fwd_") as tmpdir:
            tmp_dir = Path(tmpdir)
            src_for_word = input_path
            if ext == "docx" and options.font_overrides:
                patched_docx = tmp_dir / f"patched_{input_path.name}"
                try:
                    _apply_docx_font_overrides(input_path, patched_docx, options.font_overrides)
                    src_for_word = patched_docx
                except Exception as exc:
                    warnings.append(f"Font override pre-patch skipped: {exc}")

            try:
                word_convert(src_for_word, output_pdf_path, "pdf")
                if output_pdf_path.exists() and output_pdf_path.stat().st_size > 0:
                    _slice_pdf_pages(output_pdf_path, options.page_range)
                    return output_pdf_path
            except Exception as exc:
                warnings.append(f"Word COM fallback to Chrome HTML ({exc})")

            # Fallback to HTML -> Chrome headless
            if ext == "docx":
                html_str = _docx_to_html_fallback(src_for_word, options)
            elif ext == "rtf":
                html_str = _rtf_to_html(input_path, options)
            elif ext == "odt":
                html_str = _odt_to_html(input_path, options)
            else:
                raise RuntimeError(f"Word COM failed for legacy .doc and no pure-Python parser is available.")
            html_file = tmp_dir / f"{input_path.stem}.html"
            html_file.write_text(html_str, encoding="utf-8")
            html_to_pdf_chrome(html_file, output_pdf_path)
            _slice_pdf_pages(output_pdf_path, options.page_range)
            return output_pdf_path

    if ext in ("psd", "psb"):
        from app.converters.design_formats import psd_to_pdf
        psd_to_pdf(input_path, output_pdf_path, options=options, warnings=warnings)
        _slice_pdf_pages(output_pdf_path, options.page_range)
        return output_pdf_path

    if ext in ("cdr", "cdt", "cmx"):
        from app.converters.design_formats import cdr_to_pdf
        cdr_to_pdf(input_path, output_pdf_path, options=options, warnings=warnings)
        _slice_pdf_pages(output_pdf_path, options.page_range)
        return output_pdf_path

    if ext == "svg":
        from app.converters.design_formats import svg_to_pdf
        svg_to_pdf(input_path, output_pdf_path, options=options, warnings=warnings)
        _slice_pdf_pages(output_pdf_path, options.page_range)
        return output_pdf_path

    from app.config import IMAGE_INPUT_FORMATS
    if ext in IMAGE_INPUT_FORMATS:
        from app.converters.design_formats import image_to_pdf
        image_to_pdf(input_path, output_pdf_path, options=options, warnings=warnings)
        _slice_pdf_pages(output_pdf_path, options.page_range)
        return output_pdf_path

    if ext in ("pptx", "ppt", "ppsx", "pps", "potx", "pptm", "odp"):
        try:
            ppt_to_pdf_com(input_path, output_pdf_path)
            if output_pdf_path.exists() and output_pdf_path.stat().st_size > 0:
                _slice_pdf_pages(output_pdf_path, options.page_range)
                return output_pdf_path
        except Exception as exc:
            warnings.append(f"PowerPoint COM unavailable ({exc})")

        if find_libreoffice_exe():
            try:
                libreoffice_convert(input_path, output_pdf_path, "pdf")
                if output_pdf_path.exists() and output_pdf_path.stat().st_size > 0:
                    _slice_pdf_pages(output_pdf_path, options.page_range)
                    return output_pdf_path
            except Exception as exc:
                warnings.append(f"LibreOffice Impress fallback failed ({exc})")

        if ext in ("pptx", "ppsx", "potx", "pptm"):
            with tempfile.TemporaryDirectory(prefix="docmorph_pptx_") as tmpdir:
                html_file = Path(tmpdir) / f"{input_path.stem}.html"
                html_file.write_text(_pptx_to_html(input_path, options), encoding="utf-8")
                html_to_pdf_chrome(html_file, output_pdf_path)
                _slice_pdf_pages(output_pdf_path, options.page_range)
                return output_pdf_path
        raise RuntimeError(f"Could not convert .{ext} presentation to PDF (PowerPoint or LibreOffice required).")

    if ext == "xlsx":
        try:
            excel_to_pdf_com(input_path, output_pdf_path)
            if output_pdf_path.exists() and output_pdf_path.stat().st_size > 0:
                _slice_pdf_pages(output_pdf_path, options.page_range)
                return output_pdf_path
        except Exception as exc:
            warnings.append(f"Excel COM unavailable, using Chrome HTML renderer ({exc})")
        with tempfile.TemporaryDirectory(prefix="docmorph_xlsx_") as tmpdir:
            html_file = Path(tmpdir) / f"{input_path.stem}.html"
            html_file.write_text(_xlsx_to_html(input_path, options), encoding="utf-8")
            html_to_pdf_chrome(html_file, output_pdf_path)
            _slice_pdf_pages(output_pdf_path, options.page_range)
            return output_pdf_path

    if ext == "epub":
        with tempfile.TemporaryDirectory(prefix="docmorph_epub_") as tmpdir:
            html_file = Path(tmpdir) / f"{input_path.stem}.html"
            html_file.write_text(_epub_to_html(input_path, options), encoding="utf-8")
            html_to_pdf_chrome(html_file, output_pdf_path)
            _slice_pdf_pages(output_pdf_path, options.page_range)
            return output_pdf_path

    if ext in ("html", "htm", "md", "txt", "csv", "json", "xml", "log"):
        with tempfile.TemporaryDirectory(prefix="docmorph_html_") as tmpdir:
            html_file = Path(tmpdir) / f"{input_path.stem}.html"
            html_str = _build_rich_html_for_text_formats(input_path, ext, options)
            html_file.write_text(html_str, encoding="utf-8")
            html_to_pdf_chrome(html_file, output_pdf_path)
            _slice_pdf_pages(output_pdf_path, options.page_range)
            return output_pdf_path

    raise ValueError(f"Unsupported input format for PDF conversion: .{ext}")
