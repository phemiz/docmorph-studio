from __future__ import annotations
import base64
import html as html_lib
import io
import os
import re
import statistics
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz
import numpy as np
from PIL import Image

from app.models import ConversionOptions
from app.utils.fonts import (
    apply_color_override,
    apply_text_replacements,
    hex_to_rgb_tuple,
    int_color_to_hex,
    is_near_white,
    normalize_font_family,
    parse_page_range,
    resolve_font_name,
    rgb_float_to_hex,
    rgb_tuple_to_hex,
)
from app.utils.office import word_convert


# ---------------------------------------------------------------------------
# Shared DOCX XML helpers
# ---------------------------------------------------------------------------

def _set_docx_page_background(doc, hex_color: Optional[str]) -> None:
    if not hex_color or is_near_white(hex_color, threshold=250):
        return
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    clean_hex = hex_color.lstrip("#").upper()
    bg = doc.element.find(qn("w:background"))
    if bg is None:
        bg = OxmlElement("w:background")
        doc.element.insert(0, bg)
    bg.set(qn("w:color"), clean_hex)

    # Enable displayBackgroundShape in settings.xml so Word renders the background
    settings_el = doc.settings.element
    if settings_el.find(qn("w:displayBackgroundShape")) is None:
        disp = OxmlElement("w:displayBackgroundShape")
        settings_el.append(disp)


def _set_run_font_and_shading(
    run,
    font_name: str,
    size_pt: float,
    color_hex: str,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    strike: bool = False,
    superscript: bool = False,
    bg_hex: Optional[str] = None,
) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = font_name
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:ascii"), font_name)
    rFonts.set(qn("w:hAnsi"), font_name)
    rFonts.set(qn("w:cs"), font_name)

    if size_pt and size_pt > 0:
        run.font.size = Pt(round(float(size_pt), 2))
    run.bold = bold
    run.italic = italic
    run.underline = underline
    run.font.strike = strike
    if superscript:
        run.font.superscript = True

    r, g, b = hex_to_rgb_tuple(color_hex)
    run.font.color.rgb = RGBColor(r, g, b)

    if bg_hex and not is_near_white(bg_hex, threshold=250):
        shd = rPr.find(qn("w:shd"))
        if shd is None:
            shd = OxmlElement("w:shd")
            rPr.append(shd)
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), bg_hex.lstrip("#").upper())


def _set_paragraph_shading(paragraph, bg_hex: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    if not bg_hex or is_near_white(bg_hex, threshold=250):
        return
    pPr = paragraph._p.get_or_add_pPr()
    shd = pPr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        pPr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), bg_hex.lstrip("#").upper())


def _set_cell_shading(cell, bg_hex: Optional[str]) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    if not bg_hex or is_near_white(bg_hex, threshold=250):
        return
    tcPr = cell._tc.get_or_add_tcPr()
    shd = tcPr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tcPr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), bg_hex.lstrip("#").upper())


def _set_table_borders(table, border_hex: str = "CBD5E1") -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tblPr = table._tbl.tblPr
    borders = tblPr.find(qn("w:tblBorders"))
    if borders is not None:
        tblPr.remove(borders)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), border_hex.lstrip("#").upper())
        borders.append(el)
    tblPr.append(borders)


# ---------------------------------------------------------------------------
# PyMuPDF page geometry & style extraction helpers
# ---------------------------------------------------------------------------

def _detect_page_styles(page: fitz.Page) -> Dict[str, Any]:
    """
    Extract page background color, filled rectangles (highlights / callouts),
    and thin horizontal lines (underlines / strikethroughs).
    """
    page_area = max(1.0, page.rect.width * page.rect.height)
    filled_rects: List[Tuple[fitz.Rect, str]] = []
    horiz_lines: List[Tuple[float, float, float]] = []
    page_bg: Optional[str] = None

    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []

    for d in drawings:
        rect = d.get("rect")
        fill = d.get("fill")
        if fill and rect:
            hex_fill = rgb_float_to_hex(tuple(fill))
            if hex_fill and not is_near_white(hex_fill, threshold=250):
                area = max(0.0, rect.width * rect.height)
                if area >= 0.80 * page_area:
                    page_bg = hex_fill
                else:
                    filled_rects.append((fitz.Rect(rect), hex_fill))
        if rect and rect.height <= 2.5 and rect.width >= 6.0:
            horiz_lines.append(((rect.y0 + rect.y1) / 2.0, rect.x0, rect.x1))

    if page_bg is None:
        from app.converters.inspector import _sample_edge_background_color
        pix = page.get_pixmap(dpi=72, alpha=False)
        page_bg = _sample_edge_background_color(pix)

    return {
        "page_bg": page_bg,
        "filled_rects": filled_rects,
        "horiz_lines": horiz_lines,
    }


def _find_fill_for_bbox(
    bbox: Tuple[float, float, float, float],
    filled_rects: List[Tuple[fitz.Rect, str]],
    max_area: Optional[float] = None,
) -> Optional[str]:
    bx0, by0, bx1, by1 = bbox
    cx = (bx0 + bx1) / 2.0
    cy = (by0 + by1) / 2.0
    best_hex = None
    best_area = float("inf")
    for r, hex_col in filled_rects:
        if r.x0 - 2 <= cx <= r.x1 + 2 and r.y0 - 2 <= cy <= r.y1 + 2:
            area = r.width * r.height
            if max_area is not None and area > max_area:
                continue
            if area < best_area:
                best_area = area
                best_hex = hex_col
    return best_hex


def _extract_span_decorations(
    span_bbox: Tuple[float, float, float, float],
    horiz_lines: List[Tuple[float, float, float]],
) -> Tuple[bool, bool]:
    underline = False
    strike = False
    if not span_bbox or not horiz_lines:
        return underline, strike
    sx0, sy0, sx1, sy1 = span_bbox
    sw = max(1.0, sx1 - sx0)
    sh = max(1.0, sy1 - sy0)
    for ly, lx0, lx1 in horiz_lines:
        overlap = min(sx1, lx1) - max(sx0, lx0)
        if overlap >= sw * 0.45:
            if sy0 + sh * 0.35 <= ly <= sy0 + sh * 0.68:
                strike = True
            elif sy0 + sh * 0.72 <= ly <= sy1 + 3.5:
                underline = True
    return underline, strike


def _extract_structured_pages(pdf_path: Path, options: ConversionOptions) -> List[Dict[str, Any]]:
    """Extract structured blocks, tables, images, and rich span styles per page."""
    doc = fitz.open(str(pdf_path))
    pages_data: List[Dict[str, Any]] = []
    try:
        indices = parse_page_range(options.page_range, len(doc))
        for p_idx in indices:
            page = doc[p_idx]
            styles_info = _detect_page_styles(page)
            page_bg = styles_info["page_bg"] if options.preserve_background else None
            filled_rects = styles_info["filled_rects"]
            horiz_lines = styles_info["horiz_lines"]
            page_area = max(1.0, page.rect.width * page.rect.height)

            # Detect tables
            table_bboxes: List[fitz.Rect] = []
            extracted_tables: List[Dict[str, Any]] = []
            if hasattr(page, "find_tables"):
                try:
                    tf = page.find_tables()
                    for tbl in tf.tables:
                        t_rect = fitz.Rect(tbl.bbox)
                        rows_data = tbl.extract()
                        if not rows_data:
                            continue
                        table_bboxes.append(t_rect)
                        cell_grid: List[List[Dict[str, Any]]] = []
                        # Extract styled spans per cell if available
                        row_cells = tbl.rows if hasattr(tbl, "rows") else None
                        for r_i, row_texts in enumerate(rows_data):
                            row_out = []
                            for c_i, cell_txt in enumerate(row_texts):
                                cell_bg = None
                                cell_spans: List[Dict[str, Any]] = []
                                cell_bbox = None
                                if row_cells and r_i < len(row_cells) and c_i < len(row_cells[r_i].cells):
                                    cb = row_cells[r_i].cells[c_i]
                                    if cb:
                                        cell_bbox = fitz.Rect(cb)
                                        cell_bg = _find_fill_for_bbox(cb, filled_rects, max_area=page_area * 0.5)
                                        cdict = page.get_text("dict", clip=cell_bbox, flags=fitz.TEXTFLAGS_TEXT)
                                        for b in cdict.get("blocks", []):
                                            if b.get("type") != 0:
                                                continue
                                            for ln in b.get("lines", []):
                                                for sp in ln.get("spans", []):
                                                    stxt = sp.get("text", "")
                                                    if not stxt:
                                                        continue
                                                    raw_f = sp.get("font", "Calibri")
                                                    fam, nstyles = normalize_font_family(raw_f)
                                                    fl = int(sp.get("flags", 0))
                                                    ul, sk = _extract_span_decorations(sp.get("bbox"), horiz_lines)
                                                    cell_spans.append({
                                                        "text": stxt,
                                                        "font": resolve_font_name(raw_f, options.font_overrides),
                                                        "size": round(float(sp.get("size", 10.5)), 2),
                                                        "color": int_color_to_hex(int(sp.get("color", 0))),
                                                        "bold": bool(fl & (1 << 4)) or ("bold" in nstyles),
                                                        "italic": bool(fl & (1 << 1)) or ("italic" in nstyles),
                                                        "underline": ul,
                                                        "strike": sk,
                                                        "super": bool(fl & (1 << 0)),
                                                        "bg": None,
                                                    })
                                if not cell_spans and cell_txt:
                                    cell_spans = [{
                                        "text": str(cell_txt),
                                        "font": resolve_font_name("Calibri", options.font_overrides),
                                        "size": 10.0,
                                        "color": "#0F172A",
                                        "bold": r_i == 0,
                                        "italic": False,
                                        "underline": False,
                                        "strike": False,
                                        "super": False,
                                        "bg": None,
                                    }]
                                row_out.append({"bg": cell_bg, "spans": cell_spans, "text": cell_txt or ""})
                            cell_grid.append(row_out)
                        extracted_tables.append({
                            "type": "table",
                            "y0": t_rect.y0,
                            "bbox": tuple(t_rect),
                            "rows": cell_grid,
                        })
                except Exception:
                    pass

            # Extract text blocks outside tables, splitting blocks cleanly by style/bullet/gap changes
            elements: List[Dict[str, Any]] = list(extracted_tables)
            span_sizes: List[float] = []
            tdict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            bullet_re = re.compile(r"^[•\-\*\u2022\uf0b7\u25cf\u25aa]\s*|^\d+[\.\)]\s+")

            for block in tdict.get("blocks", []):
                btype = block.get("type")
                bbox = fitz.Rect(block.get("bbox", (0, 0, 0, 0)))
                if btype == 0:
                    # Skip if center falls inside a detected table
                    bcx, bcy = (bbox.x0 + bbox.x1) / 2.0, (bbox.y0 + bbox.y1) / 2.0
                    if any(tr.x0 - 2 <= bcx <= tr.x1 + 2 and tr.y0 - 2 <= bcy <= tr.y1 + 2 for tr in table_bboxes):
                        continue

                    block_bg = _find_fill_for_bbox(tuple(bbox), filled_rects, max_area=page_area * 0.45)

                    # Build per-line records first so we can split sub-paragraphs accurately
                    raw_lines: List[Dict[str, Any]] = []
                    for line in block.get("lines", []):
                        lb = fitz.Rect(line.get("bbox", (0, 0, 0, 0)))
                        line_spans: List[Dict[str, Any]] = []
                        for sp in line.get("spans", []):
                            txt = sp.get("text", "")
                            if not txt:
                                continue
                            # Normalize Symbol/Wingdings private-use bullet char \uf0b7 -> •
                            if "\uf0b7" in txt:
                                txt = txt.replace("\uf0b7", "•")
                            raw_f = sp.get("font", "Calibri")
                            _, nstyles = normalize_font_family(raw_f)
                            fl = int(sp.get("flags", 0))
                            sz = round(float(sp.get("size", 11.0)), 2)
                            span_sizes.append(sz)
                            ul, sk = _extract_span_decorations(sp.get("bbox"), horiz_lines)
                            sp_bg = _find_fill_for_bbox(
                                sp.get("bbox", (0, 0, 0, 0)),
                                filled_rects,
                                max_area=max(200.0, (bbox.width * bbox.height) * 0.85),
                            )
                            if sp_bg == block_bg:
                                sp_bg = None
                            font_resolved = resolve_font_name(raw_f, options.font_overrides)
                            if txt.strip() == "•" and "symbol" in raw_f.lower():
                                font_resolved = resolve_font_name("Calibri", options.font_overrides)
                            txt_sub = apply_text_replacements(txt, options.text_replacements)
                            raw_col = int_color_to_hex(int(sp.get("color", 0)))
                            out_col = apply_color_override(raw_col, options.color_overrides) or raw_col
                            sp_bg_out = apply_color_override(sp_bg, options.color_overrides) if sp_bg else None
                            line_spans.append({
                                "text": txt_sub,
                                "font": font_resolved,
                                "size": sz,
                                "color": out_col,
                                "bold": bool(fl & (1 << 4)) or ("bold" in nstyles),
                                "italic": bool(fl & (1 << 1)) or ("italic" in nstyles),
                                "underline": ul,
                                "strike": sk,
                                "super": bool(fl & (1 << 0)),
                                "bg": sp_bg_out,
                            })
                        if line_spans:
                            ltxt = "".join(s["text"] for s in line_spans).strip()
                            raw_lines.append({
                                "spans": line_spans,
                                "bbox": lb,
                                "text": ltxt,
                                "max_sz": max(s["size"] for s in line_spans),
                                "main_font": line_spans[0]["font"],
                            })

                    # Group raw_lines into clean paragraphs
                    groups: List[List[Dict[str, Any]]] = []
                    for cur in raw_lines:
                        if not groups:
                            groups.append([cur])
                            continue
                        prev = groups[-1][-1]
                        v_gap = cur["bbox"].y0 - prev["bbox"].y1
                        prev_h = max(8.0, prev["bbox"].height)
                        # Check if cur and prev lie on the same visual horizontal line (e.g. bullet glyph + text)
                        v_overlap = min(prev["bbox"].y1, cur["bbox"].y1) - max(prev["bbox"].y0, cur["bbox"].y0)
                        min_line_h = max(6.0, min(prev["bbox"].height, cur["bbox"].height))
                        no_horiz_overlap = (
                            cur["bbox"].x0 >= prev["bbox"].x1 - 4.0
                            or prev["bbox"].x0 >= cur["bbox"].x1 - 4.0
                        )
                        same_visual_line = (v_overlap >= min_line_h * 0.45) and no_horiz_overlap
                        prev_is_bare_bullet = (
                            prev["text"].strip() in ("•", "-", "*", "\u2022", "\uf0b7", "\u25cf", "\u25aa")
                            and cur["bbox"].x0 > prev["bbox"].x0
                            and v_gap < max(4.0, prev_h * 0.4)
                        )
                        if same_visual_line or prev_is_bare_bullet:
                            # Merge onto same visual line in prev
                            if not prev["spans"][-1]["text"].endswith(" ") and not cur["spans"][0]["text"].startswith(" "):
                                prev["spans"][-1]["text"] += " "
                            prev["spans"].extend(cur["spans"])
                            prev["bbox"] = fitz.Rect(
                                min(prev["bbox"].x0, cur["bbox"].x0),
                                min(prev["bbox"].y0, cur["bbox"].y0),
                                max(prev["bbox"].x1, cur["bbox"].x1),
                                max(prev["bbox"].y1, cur["bbox"].y1),
                            )
                            prev["text"] = "".join(s["text"] for s in prev["spans"]).strip()
                            prev["max_sz"] = max(prev["max_sz"], cur["max_sz"])
                            continue

                        sz_diff = abs(cur["max_sz"] - prev["max_sz"])
                        x_diff = abs(cur["bbox"].x0 - prev["bbox"].x0)
                        starts_bullet = bool(bullet_re.match(cur["text"]))
                        prev_is_heading_like = (
                            len(prev["text"]) < 80
                            and prev["max_sz"] != cur["max_sz"]
                        )
                        prev_all_bold = bool(prev["spans"]) and all(
                            s["bold"] for s in prev["spans"] if s["text"].strip()
                        )
                        cur_starts_bold = bool(cur["spans"]) and cur["spans"][0]["bold"]
                        bold_to_regular_label = (
                            prev_all_bold
                            and not cur_starts_bold
                            and len(prev["text"]) < 70
                        )
                        # Short standalone line that did not wrap (prev ended well before page right edge)
                        prev_w = prev["bbox"].width
                        short_standalone = (
                            prev_w < 220.0
                            and len(prev["text"]) < 60
                            and not prev["text"].endswith("-")
                            and (cur["bbox"].y0 - prev["bbox"].y0) > max(14.0, prev["max_sz"] * 1.18)
                            and prev["text"].rstrip().endswith((".", "!", "?", ":", "days", "Exchange"))
                        )
                        should_split = (
                            sz_diff >= 1.8
                            or starts_bullet
                            or x_diff > 10.0
                            or v_gap > max(2.5, prev["max_sz"] * 0.22)
                            or prev_is_heading_like
                            or bold_to_regular_label
                            or short_standalone
                        )
                        if should_split:
                            groups.append([cur])
                        else:
                            groups[-1].append(cur)

                    for grp in groups:
                        gx0 = min(g["bbox"].x0 for g in grp)
                        gy0 = min(g["bbox"].y0 for g in grp)
                        gx1 = max(g["bbox"].x1 for g in grp)
                        gy1 = max(g["bbox"].y1 for g in grp)
                        elements.append({
                            "type": "paragraph",
                            "y0": gy0,
                            "y1": gy1,
                            "x0": gx0,
                            "bbox": (gx0, gy0, gx1, gy1),
                            "bg": block_bg,
                            "lines": [g["spans"] for g in grp],
                        })

            # Extract embedded raster images (skip full-page background images if not desired)
            for img_info in page.get_image_info(xrefs=True):
                ibbox = fitz.Rect(img_info.get("bbox", (0, 0, 0, 0)))
                xref = img_info.get("xref", 0)
                if xref <= 0 or ibbox.width < 12 or ibbox.height < 12:
                    continue
                if ibbox.width * ibbox.height >= page_area * 0.85 and not options.preserve_background:
                    continue
                try:
                    base_img = doc.extract_image(xref)
                    img_bytes = base_img.get("image")
                    if img_bytes:
                        elements.append({
                            "type": "image",
                            "y0": ibbox.y0,
                            "bbox": tuple(ibbox),
                            "width_pt": ibbox.width,
                            "height_pt": ibbox.height,
                            "bytes": img_bytes,
                            "ext": base_img.get("ext", "png"),
                        })
                except Exception:
                    continue

            elements.sort(key=lambda e: (round(e["y0"], 1), e.get("x0", 0.0)))
            body_size = statistics.median(span_sizes) if span_sizes else 11.0

            # Measure actual page content margins for faithful pagination in flow mode
            bboxes = [e["bbox"] for e in elements if "bbox" in e]
            if bboxes:
                min_x0 = min(b[0] for b in bboxes)
                min_y0 = min(b[1] for b in bboxes)
                max_x1 = max(b[2] for b in bboxes)
                max_y1 = max(b[3] for b in bboxes)
                margins = {
                    "top": max(24.0, min(64.0, min_y0 - 2.0)),
                    "bottom": max(24.0, min(64.0, (float(page.rect.height) - max_y1) - 2.0)),
                    "left": max(32.0, min(72.0, min_x0)),
                    "right": max(32.0, min(72.0, float(page.rect.width) - max_x1)),
                }
                content_span = max_y1 - min_y0
            else:
                margins = {"top": 44.0, "bottom": 44.0, "left": 50.0, "right": 50.0}
                content_span = 0.0

            pages_data.append({
                "page_num": p_idx + 1,
                "width": float(page.rect.width),
                "height": float(page.rect.height),
                "margins": margins,
                "content_span": content_span,
                "page_bg": page_bg,
                "body_size": body_size,
                "filled_rects": filled_rects,
                "elements": elements,
            })
        return pages_data
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Builders from structured pages -> DOCX / HTML / ODT / RTF / PPTX / MD / TXT
# ---------------------------------------------------------------------------

def _cleanup_trailing_blank_docx_pages(doc) -> None:
    """Remove trailing empty paragraphs (with or without stray page breaks) before final <w:sectPr>."""
    from docx.oxml.ns import qn

    body = doc.element.body
    children = list(body)
    # Iterate backwards right before the final w:sectPr so no blank trailing page is ever emitted
    for child in reversed(children):
        if child.tag.endswith("}sectPr"):
            continue
        if child.tag.endswith("}p"):
            txt = "".join(child.itertext()).strip()
            has_media = bool(child.xpath(".//*[local-name()='drawing' or local-name()='pict' or local-name()='object']"))
            pPr = child.find(qn("w:pPr"))
            has_sect = pPr is not None and pPr.find(qn("w:sectPr")) is not None
            if not txt and not has_media and not has_sect:
                try:
                    body.remove(child)
                except ValueError:
                    pass
                continue
        break


def _build_docx_from_structured(pages_data: List[Dict[str, Any]], output_path: Path, options: ConversionOptions) -> None:
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.shared import Inches, Pt

    doc = Document()
    # Configure Section 0 page dimensions, orientation & margins from first source page
    if pages_data:
        w0 = float(pages_data[0]["width"])
        h0 = float(pages_data[0]["height"])
        sec = doc.sections[0]
        sec.orientation = WD_ORIENT.LANDSCAPE if w0 > h0 else WD_ORIENT.PORTRAIT
        sec.page_width = Pt(w0)
        sec.page_height = Pt(h0)
        m = pages_data[0].get("margins") or {}
        sec.top_margin = Pt(m.get("top", 36.0))
        sec.bottom_margin = Pt(m.get("bottom", 36.0))
        sec.left_margin = Pt(m.get("left", 48.0))
        sec.right_margin = Pt(m.get("right", 48.0))

        if options.preserve_background:
            for pdata in pages_data:
                if pdata["page_bg"]:
                    bg_c = apply_color_override(pdata["page_bg"], options.color_overrides) or pdata["page_bg"]
                    _set_docx_page_background(doc, bg_c)
                    break

    prev_w = float(pages_data[0]["width"]) if pages_data else 595.0
    prev_h = float(pages_data[0]["height"]) if pages_data else 842.0

    for p_idx, pdata in enumerate(pages_data):
        w_cur = float(pdata["width"])
        h_cur = float(pdata["height"])
        need_page_break = False

        if p_idx > 0:
            # Explicit Section Break when page size or orientation changes (e.g. Portrait <-> Landscape)
            if abs(w_cur - prev_w) > 4.0 or abs(h_cur - prev_h) > 4.0:
                new_sec = doc.add_section(WD_SECTION.NEW_PAGE)
                new_sec.orientation = WD_ORIENT.LANDSCAPE if w_cur > h_cur else WD_ORIENT.PORTRAIT
                new_sec.page_width = Pt(w_cur)
                new_sec.page_height = Pt(h_cur)
                m_cur = pdata.get("margins") or {}
                new_sec.top_margin = Pt(m_cur.get("top", 36.0))
                new_sec.bottom_margin = Pt(m_cur.get("bottom", 36.0))
                new_sec.left_margin = Pt(m_cur.get("left", 48.0))
                new_sec.right_margin = Pt(m_cur.get("right", 48.0))
                prev_w, prev_h = w_cur, h_cur
            else:
                need_page_break = True

        body_sz = pdata["body_size"]
        elems = pdata["elements"]
        m_page = pdata.get("margins") or {}
        usable_h = max(200.0, h_cur - m_page.get("top", 36.0) - m_page.get("bottom", 36.0))
        fill_ratio = pdata.get("content_span", 0.0) / usable_h
        is_dense_full_page = fill_ratio >= 0.88 and len(elems) > 18

        emitted_on_page = False
        for el_idx, el in enumerate(elems):
            etype = el["type"]
            if etype == "paragraph":
                lines = el["lines"]
                full_text = " ".join("".join(s["text"] for s in ln) for ln in lines).strip()
                if not full_text:
                    continue

                max_sz = max(s["size"] for ln in lines for s in ln)
                is_heading = max_sz >= body_sz * 1.25 and len(full_text) < 160
                is_bullet = bool(re.match(r"^[•\-\*\u2022\uf0b7]\s+", full_text))

                if is_heading and max_sz >= body_sz * 1.6:
                    para = doc.add_heading(level=1)
                elif is_heading and max_sz >= body_sz * 1.35:
                    para = doc.add_heading(level=2)
                elif is_heading:
                    para = doc.add_heading(level=3)
                elif is_bullet:
                    para = doc.add_paragraph(style="List Bullet")
                else:
                    para = doc.add_paragraph()

                if need_page_break:
                    para.paragraph_format.page_break_before = True
                    need_page_break = False

                gap_after = 4.5
                if el_idx + 1 < len(elems) and "bbox" in el and "bbox" in elems[el_idx + 1]:
                    raw_gap = elems[el_idx + 1]["bbox"][1] - el["bbox"][3]
                    scale_factor = 0.50 if is_dense_full_page else 0.85
                    cap = 7.5 if is_dense_full_page else 14.0
                    gap_after = max(1.5, min(cap, raw_gap * scale_factor))

                para.paragraph_format.space_before = Pt(0)
                para.paragraph_format.space_after = Pt(round(gap_after, 1))
                para.paragraph_format.line_spacing = 1.02 if is_dense_full_page else 1.08
                if is_heading:
                    para.paragraph_format.keep_with_next = True

                if el.get("bg"):
                    el_bg = apply_color_override(el["bg"], options.color_overrides) or el["bg"]
                    _set_paragraph_shading(para, el_bg)

                for l_idx, ln in enumerate(lines):
                    for s_idx, sp in enumerate(ln):
                        txt = sp["text"]
                        if is_bullet and not para.runs:
                            txt = re.sub(r"^[•\-\*\u2022\uf0b7\s]+", "", txt)
                        if not txt:
                            continue
                        run = para.add_run(txt)
                        _set_run_font_and_shading(
                            run,
                            font_name=sp["font"],
                            size_pt=sp["size"],
                            color_hex=sp["color"],
                            bold=sp["bold"],
                            italic=sp["italic"],
                            underline=sp["underline"],
                            strike=sp["strike"],
                            superscript=sp["super"],
                            bg_hex=sp["bg"],
                        )
                    if l_idx < len(lines) - 1:
                        if not ln[-1]["text"].endswith((" ", "-")):
                            para.add_run(" ")
                emitted_on_page = True

            elif etype == "table":
                if need_page_break:
                    doc.add_page_break()
                    need_page_break = False
                rows_data = el["rows"]
                if not rows_data:
                    continue
                ncols = max(len(r) for r in rows_data)
                if ncols == 0:
                    continue
                tbl = doc.add_table(rows=len(rows_data), cols=ncols)
                _set_table_borders(tbl)
                for r_i, row_cells in enumerate(rows_data):
                    for c_i, cell_info in enumerate(row_cells):
                        cell = tbl.cell(r_i, c_i)
                        if cell_info.get("bg"):
                            c_bg = apply_color_override(cell_info["bg"], options.color_overrides) or cell_info["bg"]
                            _set_cell_shading(cell, c_bg)
                        p = cell.paragraphs[0]
                        p.paragraph_format.space_before = Pt(1.5)
                        p.paragraph_format.space_after = Pt(1.5)
                        for sp in cell_info["spans"]:
                            txt_t = apply_text_replacements(sp["text"], options.text_replacements)
                            col_t = apply_color_override(sp["color"], options.color_overrides) or sp["color"]
                            run = p.add_run(txt_t)
                            _set_run_font_and_shading(
                                run,
                                font_name=sp["font"],
                                size_pt=sp["size"],
                                color_hex=col_t,
                                bold=sp["bold"],
                                italic=sp["italic"],
                                underline=sp["underline"],
                                strike=sp["strike"],
                                superscript=sp["super"],
                                bg_hex=apply_color_override(sp["bg"], options.color_overrides) if sp.get("bg") else None,
                            )
                emitted_on_page = True

            elif etype == "image":
                if need_page_break:
                    doc.add_page_break()
                    need_page_break = False
                try:
                    bio = io.BytesIO(el["bytes"])
                    max_w_in = max(2.0, (w_cur - m_page.get("left", 48.0) - m_page.get("right", 48.0)) / 72.0)
                    w_in = min(max_w_in, max(0.4, el["width_pt"] / 72.0))
                    doc.add_picture(bio, width=Inches(w_in))
                    emitted_on_page = True
                except Exception:
                    pass

        if not emitted_on_page and need_page_break and p_idx < len(pages_data) - 1:
            empty_p = doc.add_paragraph()
            empty_p.paragraph_format.page_break_before = True

    _cleanup_trailing_blank_docx_pages(doc)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))


def _restore_missing_spaces_in_paragraph(para, line_lookup: Dict[str, str]) -> None:
    """Restore word spaces dropped by pdf2docx (common on SimSun/CJK fonts) using PyMuPDF line text."""
    txt = para.text or ""
    if not txt.strip():
        return
    compact = re.sub(r"\s+", "", txt)
    if len(compact) < 6:
        return
    orig = line_lookup.get(compact)
    if not orig:
        return
    # Only replace if pdf2docx actually dropped spaces
    if txt.count(" ") >= orig.count(" "):
        return
    if not para.runs:
        return
    # Preserve the styling of the primary run while restoring spaced text cleanly
    para.runs[0].text = orig
    for r in para.runs[1:]:
        r.text = ""


def _postprocess_pdf2docx(docx_path: Path, pdf_path: Path, options: ConversionOptions) -> None:
    """
    Post-process pdf2docx output:
    1. Inject detected page background color (<w:background> + <w:displayBackgroundShape>).
    2. Restore missing spaces dropped by pdf2docx on SimSun/subset fonts using PyMuPDF ground truth.
    3. Strip 6-char subset prefixes from all run fonts and apply font_overrides / Windows fallbacks.
    4. Remove redundant empty paragraphs right before section/page breaks to prevent orphan spillover pages.
    """
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(docx_path))

    # Build PyMuPDF line lookup & detect page background from original PDF
    line_lookup: Dict[str, str] = {}
    pdf_doc = fitz.open(str(pdf_path))
    try:
        indices = parse_page_range(options.page_range, len(pdf_doc))
        bg_set = False
        for idx in indices:
            page = pdf_doc[idx]
            if options.preserve_background and not bg_set:
                st = _detect_page_styles(page)
                if st["page_bg"]:
                    _set_docx_page_background(doc, st["page_bg"])
                    bg_set = True
            tdict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            for blk in tdict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    raw_line = " ".join(
                        sp.get("text", "").strip()
                        for sp in ln.get("spans", [])
                        if sp.get("text", "").strip()
                    )
                    # Also join spans directly in case spaces live inside span text
                    direct_line = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    chosen = direct_line if direct_line.count(" ") >= raw_line.count(" ") else raw_line
                    if " " in chosen:
                        key = re.sub(r"\s+", "", chosen)
                        line_lookup.setdefault(key, chosen)
    finally:
        pdf_doc.close()

    def fix_run_font(run):
        raw = run.font.name
        if raw:
            resolved = resolve_font_name(raw, options.font_overrides)
            run.font.name = resolved
        rPr = run._r.find(qn("w:rPr"))
        if rPr is not None:
            rFonts = rPr.find(qn("w:rFonts"))
            if rFonts is not None:
                for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
                    v = rFonts.get(qn(attr))
                    if v:
                        rFonts.set(qn(attr), resolve_font_name(v, options.font_overrides))

    def apply_run_edits(run):
        if options.text_replacements and run.text:
            run.text = apply_text_replacements(run.text, options.text_replacements)
        if options.color_overrides and run.font.color and run.font.color.rgb:
            cur_hx = f"#{str(run.font.color.rgb).upper()}"
            new_hx = apply_color_override(cur_hx, options.color_overrides)
            if new_hx and new_hx != cur_hx:
                from docx.shared import RGBColor
                r_c, g_c, b_c = hex_to_rgb_tuple(new_hx)
                run.font.color.rgb = RGBColor(r_c, g_c, b_c)

    for p in doc.paragraphs:
        _restore_missing_spaces_in_paragraph(p, line_lookup)
        for r in p.runs:
            fix_run_font(r)
            apply_run_edits(r)
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    _restore_missing_spaces_in_paragraph(p, line_lookup)
                    for r in p.runs:
                        fix_run_font(r)
                        apply_run_edits(r)

    # Also restore missing spaces & fix fonts inside floating frames/textboxes (<w:txbxContent>)
    for txbx_p in doc.element.xpath(".//*[local-name()='txbxContent']/*[local-name()='p']"):
        from docx.text.paragraph import Paragraph
        wp = Paragraph(txbx_p, doc)
        _restore_missing_spaces_in_paragraph(wp, line_lookup)
        for r in wp.runs:
            fix_run_font(r)
            apply_run_edits(r)

    _cleanup_trailing_blank_docx_pages(doc)
    doc.save(str(docx_path))


def _build_exact_html_from_pdf(pdf_path: Path, output_path: Path, options: ConversionOptions) -> None:
    """Generate pixel-exact positioned HTML with embedded images, exact fonts, colors, highlights, and backgrounds."""
    doc = fitz.open(str(pdf_path))
    pages_html: List[str] = []
    try:
        indices = parse_page_range(options.page_range, len(doc))
        for p_idx in indices:
            page = doc[p_idx]
            w_pt, h_pt = float(page.rect.width), float(page.rect.height)
            st = _detect_page_styles(page)
            page_bg = (st["page_bg"] or "#FFFFFF") if options.preserve_background else "#FFFFFF"
            filled_rects = st["filled_rects"]
            horiz_lines = st["horiz_lines"]
            page_area = max(1.0, w_pt * h_pt)

            layers: List[str] = []

            # 1. Background / drawing rectangles
            for rect, hex_col in filled_rects:
                if not options.preserve_background and rect.width * rect.height > page_area * 0.4:
                    continue
                layers.append(
                    f'<div style="position:absolute; left:{rect.x0:.2f}pt; top:{rect.y0:.2f}pt; '
                    f'width:{rect.width:.2f}pt; height:{rect.height:.2f}pt; background-color:{hex_col};"></div>'
                )

            # 2. Images
            for img_info in page.get_image_info(xrefs=True):
                ib = fitz.Rect(img_info.get("bbox", (0, 0, 0, 0)))
                xref = img_info.get("xref", 0)
                if xref <= 0 or ib.width < 2 or ib.height < 2:
                    continue
                if ib.width * ib.height >= page_area * 0.85 and not options.preserve_background:
                    continue
                try:
                    base_img = doc.extract_image(xref)
                    b64 = base64.b64encode(base_img["image"]).decode("ascii")
                    mime = f"image/{base_img.get('ext', 'png')}"
                    layers.append(
                        f'<img src="data:{mime};base64,{b64}" style="position:absolute; left:{ib.x0:.2f}pt; '
                        f'top:{ib.y0:.2f}pt; width:{ib.width:.2f}pt; height:{ib.height:.2f}pt; object-fit:fill;" />'
                    )
                except Exception:
                    continue

            # 3. Text spans positioned accurately
            tdict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            for block in tdict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = sp.get("text", "")
                        if not txt:
                            continue
                        sb = sp.get("bbox", (0, 0, 0, 0))
                        raw_f = sp.get("font", "Calibri")
                        fam = resolve_font_name(raw_f, options.font_overrides)
                        _, nstyles = normalize_font_family(raw_f)
                        fl = int(sp.get("flags", 0))
                        sz = round(float(sp.get("size", 11.0)), 2)
                        col = int_color_to_hex(int(sp.get("color", 0)))
                        bold = bool(fl & (1 << 4)) or ("bold" in nstyles)
                        italic = bool(fl & (1 << 1)) or ("italic" in nstyles)
                        ul, sk = _extract_span_decorations(sb, horiz_lines)
                        decs = []
                        if ul:
                            decs.append("underline")
                        if sk:
                            decs.append("line-through")
                        dec_css = f"text-decoration:{' '.join(decs)};" if decs else ""
                        weight_css = "font-weight:bold;" if bold else ""
                        style_css = "font-style:italic;" if italic else ""

                        layers.append(
                            f'<span style="position:absolute; left:{sb[0]:.2f}pt; top:{sb[1]:.2f}pt; '
                            f'font-family:\'{html_lib.escape(fam)}\', sans-serif; font-size:{sz:.2f}pt; '
                            f'color:{col}; line-height:1.05; white-space:pre; {weight_css}{style_css}{dec_css}">'
                            f'{html_lib.escape(txt)}</span>'
                        )

            pages_html.append(
                f'<div class="pdf-page" style="position:relative; width:{w_pt:.2f}pt; height:{h_pt:.2f}pt; '
                f'background-color:{page_bg}; overflow:hidden; margin:16px auto; box-shadow:0 4px 20px rgba(0,0,0,0.12); '
                f'page-break-after:always;">{"".join(layers)}</div>'
            )
    finally:
        doc.close()

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html_lib.escape(pdf_path.stem)}</title>
<style>
* {{ box-sizing: border-box; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
body {{ margin: 0; padding: 12px; background: #E2E8F0; }}
@media print {{
  body {{ padding: 0; background: transparent; }}
  .pdf-page {{ margin: 0 !important; box-shadow: none !important; }}
}}
</style>
</head>
<body>
{"".join(pages_html)}
</body>
</html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")


def _build_flow_html_from_structured(pages_data: List[Dict[str, Any]], output_path: Path, title: str, options: ConversionOptions) -> None:
    bg = "#FFFFFF"
    if options.preserve_background:
        for p in pages_data:
            if p["page_bg"]:
                bg = p["page_bg"]
                break

    parts: List[str] = []
    for p_idx, pdata in enumerate(pages_data):
        if p_idx > 0:
            parts.append('<hr style="border:none; border-top:1px dashed #CBD5E1; margin:24px 0; page-break-before:always;" />')
        body_sz = pdata["body_size"]
        for el in pdata["elements"]:
            if el["type"] == "paragraph":
                spans_html: List[str] = []
                max_sz = 0.0
                for l_idx, ln in enumerate(el["lines"]):
                    for sp in ln:
                        max_sz = max(max_sz, sp["size"])
                        css = [
                            f"font-family:'{html_lib.escape(sp['font'])}', sans-serif",
                            f"font-size:{sp['size']:.2f}pt",
                            f"color:{sp['color']}",
                        ]
                        if sp["bold"]:
                            css.append("font-weight:bold")
                        if sp["italic"]:
                            css.append("font-style:italic")
                        decs = []
                        if sp["underline"]:
                            decs.append("underline")
                        if sp["strike"]:
                            decs.append("line-through")
                        if decs:
                            css.append(f"text-decoration:{' '.join(decs)}")
                        if sp["bg"]:
                            css.append(f"background-color:{sp['bg']}; padding:0 2px; border-radius:2px")
                        spans_html.append(f'<span style="{"; ".join(css)}">{html_lib.escape(sp["text"])}</span>')
                    if l_idx < len(el["lines"]) - 1:
                        spans_html.append(" ")
                p_bg = f"background-color:{el['bg']}; padding:8px 12px; border-radius:6px;" if el.get("bg") else ""
                tag = "h1" if max_sz >= body_sz * 1.6 else ("h2" if max_sz >= body_sz * 1.3 else "p")
                parts.append(f'<{tag} style="margin:0 0 10px 0; {p_bg}">{"".join(spans_html)}</{tag}>')

            elif el["type"] == "table":
                rows_html = []
                for row in el["rows"]:
                    tds = []
                    for cell in row:
                        cbg = f"background-color:{cell['bg']};" if cell.get("bg") else ""
                        inner = "".join(
                            f'<span style="font-family:\'{html_lib.escape(sp["font"])}\', sans-serif; '
                            f'font-size:{sp["size"]:.2f}pt; color:{sp["color"]}; '
                            f'{"font-weight:bold;" if sp["bold"] else ""}{"font-style:italic;" if sp["italic"] else ""}">'
                            f'{html_lib.escape(sp["text"])}</span>'
                            for sp in cell["spans"]
                        )
                        tds.append(f'<td style="border:1px solid #CBD5E1; padding:6px 10px; {cbg}">{inner}</td>')
                    rows_html.append(f"<tr>{''.join(tds)}</tr>")
                parts.append(f'<table style="width:100%; border-collapse:collapse; margin:12px 0;">{"".join(rows_html)}</table>')

            elif el["type"] == "image":
                b64 = base64.b64encode(el["bytes"]).decode("ascii")
                mime = f"image/{el.get('ext', 'png')}"
                parts.append(f'<div><img src="data:{mime};base64,{b64}" style="max-width:100%; width:{el["width_pt"]:.1f}pt;" /></div>')

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html_lib.escape(title)}</title>
<style>
@page {{ size: A4; margin: 18mm; background: {bg}; }}
* {{ box-sizing: border-box; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
html, body {{ background-color: {bg}; margin: 0; padding: 24px 36px; font-family: 'Calibri', 'Segoe UI', sans-serif; line-height: 1.5; }}
</style>
</head>
<body>
<div style="max-width:820px; margin:0 auto;">
{"".join(parts)}
</div>
</body>
</html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")


def _build_odt_from_structured(pages_data: List[Dict[str, Any]], output_path: Path, options: ConversionOptions) -> None:
    """Pure-Python ODT writer using odfpy preserving fonts, sizes, colors, highlights, tables, and page background."""
    from odf.opendocument import OpenDocumentText
    from odf.style import PageLayoutProperties, Style, TextProperties, ParagraphProperties, TableCellProperties
    from odf.text import P, Span, H
    from odf.table import Table, TableColumn, TableRow, TableCell

    doc = OpenDocumentText()
    bg = None
    if options.preserve_background:
        for p in pages_data:
            if p["page_bg"]:
                bg = p["page_bg"]
                break
    if bg and not is_near_white(bg):
        for pl in doc.automaticstyles.childNodes:
            pass
        from odf.style import PageLayout
        pl = PageLayout(name="Mpm1")
        pl.addElement(PageLayoutProperties(backgroundcolor=bg, margintop="18mm", marginbottom="18mm", marginleft="18mm", marginright="18mm"))
        doc.automaticstyles.addElement(pl)

    style_counter = 0

    def get_span_style(sp: Dict[str, Any]) -> Style:
        nonlocal style_counter
        style_counter += 1
        sname = f"T{style_counter}"
        st = Style(name=sname, family="text")
        kw: Dict[str, Any] = {
            "fontfamily": sp["font"],
            "fontsize": f"{sp['size']:.1f}pt",
            "color": sp["color"],
        }
        if sp["bold"]:
            kw["fontweight"] = "bold"
        if sp["italic"]:
            kw["fontstyle"] = "italic"
        if sp["underline"]:
            kw["textunderlinestyle"] = "solid"
        if sp["strike"]:
            kw["textlinethroughstyle"] = "solid"
        if sp.get("bg"):
            kw["backgroundcolor"] = sp["bg"]
        st.addElement(TextProperties(**kw))
        doc.automaticstyles.addElement(st)
        return st

    for pdata in pages_data:
        for el in pdata["elements"]:
            if el["type"] == "paragraph":
                p = P()
                if el.get("bg"):
                    style_counter += 1
                    pst = Style(name=f"P{style_counter}", family="paragraph")
                    pst.addElement(ParagraphProperties(backgroundcolor=el["bg"]))
                    doc.automaticstyles.addElement(pst)
                    p = P(stylename=pst)
                for l_idx, ln in enumerate(el["lines"]):
                    for sp in ln:
                        st = get_span_style(sp)
                        p.addElement(Span(stylename=st, text=sp["text"]))
                    if l_idx < len(el["lines"]) - 1:
                        p.addText(" ")
                doc.text.addElement(p)
            elif el["type"] == "table":
                rows_data = el["rows"]
                if not rows_data:
                    continue
                ncols = max(len(r) for r in rows_data)
                tbl = Table()
                for _ in range(ncols):
                    tbl.addElement(TableColumn())
                for row_cells in rows_data:
                    tr = TableRow()
                    for c_info in row_cells:
                        tc = TableCell()
                        if c_info.get("bg"):
                            style_counter += 1
                            cst = Style(name=f"C{style_counter}", family="table-cell")
                            cst.addElement(TableCellProperties(backgroundcolor=c_info["bg"], border="0.5pt solid #CBD5E1", padding="4pt"))
                            doc.automaticstyles.addElement(cst)
                            tc = TableCell(stylename=cst)
                        cp = P()
                        for sp in c_info["spans"]:
                            cp.addElement(Span(stylename=get_span_style(sp), text=sp["text"]))
                        tc.addElement(cp)
                        tr.addElement(tc)
                    tbl.addElement(tr)
                doc.text.addElement(tbl)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))


def _rtf_escape(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if ch in ("\\", "{", "}"):
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\line ")
        elif 32 <= code < 127:
            out.append(ch)
        elif code < 65536:
            signed = code if code < 32768 else code - 65536
            out.append(f"\\u{signed}?")
        else:
            out.append("?")
    return "".join(out)


def _build_rtf_from_structured(pages_data: List[Dict[str, Any]], output_path: Path) -> None:
    """Pure-Python RTF writer preserving fonts, sizes (half-pts), colors, bold/italic/underline/strike."""
    fonts: List[str] = ["Calibri"]
    colors: List[str] = ["#000000"]

    def font_idx(fname: str) -> int:
        if fname not in fonts:
            fonts.append(fname)
        return fonts.index(fname)

    def color_idx(chex: str) -> int:
        c = chex.upper()
        if c not in colors:
            colors.append(c)
        return colors.index(c)

    body_cmds: List[str] = []
    for p_idx, pdata in enumerate(pages_data):
        if p_idx > 0:
            body_cmds.append("\\page ")
        for el in pdata["elements"]:
            if el["type"] == "paragraph":
                body_cmds.append("\\pard\\sa120 ")
                for l_idx, ln in enumerate(el["lines"]):
                    for sp in ln:
                        fi = font_idx(sp["font"])
                        ci = color_idx(sp["color"])
                        fs = max(12, int(round(sp["size"] * 2)))
                        tags = f"\\f{fi}\\fs{fs}\\cf{ci}"
                        if sp["bold"]:
                            tags += "\\b"
                        if sp["italic"]:
                            tags += "\\i"
                        if sp["underline"]:
                            tags += "\\ul"
                        if sp["strike"]:
                            tags += "\\strike"
                        body_cmds.append(f"{{{tags} {_rtf_escape(sp['text'])}}}")
                    if l_idx < len(el["lines"]) - 1:
                        body_cmds.append(" ")
                body_cmds.append("\\par\n")
            elif el["type"] == "table":
                for row in el["rows"]:
                    row_txt = " | ".join("".join(sp["text"] for sp in c["spans"]) for c in row)
                    body_cmds.append(f"\\pard\\sa80 {_rtf_escape(row_txt)}\\par\n")

    fonttbl = "{\\fonttbl" + "".join(f"{{\\f{i}\\fnil {_rtf_escape(fn)};}}" for i, fn in enumerate(fonts)) + "}"
    colortbl = "{\\colortbl;" + "".join(
        f"\\red{r}\\green{g}\\blue{b};"
        for c in colors
        for r, g, b in [hex_to_rgb_tuple(c)]
    ) + "}"
    # Note: index 0 in colortbl is auto (;), so our colors start at index 1!
    # Re-shift \cf indices by +1 cleanly:
    shifted_body = re.sub(r"\\cf(\d+)", lambda m: f"\\cf{int(m.group(1)) + 1}", "".join(body_cmds))

    rtf = f"{{\\rtf1\\ansi\\deff0\n{fonttbl}\n{colortbl}\n{shifted_body}\n}}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rtf, encoding="ascii", errors="ignore")


def _build_pptx_from_structured(pages_data: List[Dict[str, Any]], output_path: Path, options: ConversionOptions) -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt

    prs = Presentation()
    if pages_data:
        prs.slide_width = Pt(pages_data[0]["width"])
        prs.slide_height = Pt(pages_data[0]["height"])
    blank_layout = prs.slide_layouts[6]

    for pdata in pages_data:
        slide = prs.slides.add_slide(blank_layout)
        pw = float(pdata["width"])
        ph = float(pdata["height"])
        sw_ratio = float(prs.slide_width) / max(1.0, float(Pt(pw)))
        sh_ratio = float(prs.slide_height) / max(1.0, float(Pt(ph)))
        sx_scale = min(sw_ratio, sh_ratio)

        if options.preserve_background and pdata.get("page_bg"):
            bg = slide.background
            fill = bg.fill
            fill.solid()
            bg_c = apply_color_override(pdata["page_bg"], options.color_overrides) or pdata["page_bg"]
            r, g, b = hex_to_rgb_tuple(bg_c)
            fill.fore_color.rgb = RGBColor(r, g, b)

        # Render vector background/accent shapes faithfully as editable PowerPoint shapes
        page_area = max(1.0, pw * ph)
        for rect, hex_col in (pdata.get("filled_rects") or [])[:40]:
            try:
                if rect.width * rect.height >= page_area * 0.85:
                    continue
                if rect.width < 4 or rect.height < 4:
                    continue
                shp = slide.shapes.add_shape(
                    MSO_SHAPE.RECTANGLE,
                    Pt(rect.x0 * sx_scale),
                    Pt(rect.y0 * sx_scale),
                    Pt(rect.width * sx_scale),
                    Pt(rect.height * sx_scale),
                )
                shp.line.fill.background()
                shp.fill.solid()
                c_rect = apply_color_override(hex_col, options.color_overrides) or hex_col
                rc, gc, bc = hex_to_rgb_tuple(c_rect)
                shp.fill.fore_color.rgb = RGBColor(rc, gc, bc)
            except Exception:
                continue

        for el in pdata["elements"]:
            if el["type"] == "paragraph":
                x0, y0, x1, y1 = el["bbox"]
                w = max(40.0, (x1 - x0) * sx_scale + 8)
                h = max(20.0, (y1 - y0) * sx_scale + 6)
                tb = slide.shapes.add_textbox(Pt(x0 * sx_scale), Pt(y0 * sx_scale), Pt(w), Pt(h))
                tf = tb.text_frame
                tf.word_wrap = True
                if el.get("bg"):
                    tb.fill.solid()
                    el_bg = apply_color_override(el["bg"], options.color_overrides) or el["bg"]
                    r, g, b = hex_to_rgb_tuple(el_bg)
                    tb.fill.fore_color.rgb = RGBColor(r, g, b)
                for l_idx, ln in enumerate(el["lines"]):
                    p = tf.paragraphs[0] if l_idx == 0 else tf.add_paragraph()
                    for sp in ln:
                        run = p.add_run()
                        run.text = apply_text_replacements(sp["text"], options.text_replacements)
                        run.font.name = sp["font"]
                        run.font.size = Pt(max(6.0, sp["size"] * sx_scale))
                        run.font.bold = sp["bold"]
                        run.font.italic = sp["italic"]
                        sp_col = apply_color_override(sp["color"], options.color_overrides) or sp["color"]
                        r, g, b = hex_to_rgb_tuple(sp_col)
                        run.font.color.rgb = RGBColor(r, g, b)
            elif el["type"] == "image":
                x0, y0, x1, y1 = el["bbox"]
                try:
                    slide.shapes.add_picture(
                        io.BytesIO(el["bytes"]),
                        Pt(x0 * sx_scale),
                        Pt(y0 * sx_scale),
                        Pt(max(8.0, (x1 - x0) * sx_scale)),
                        Pt(max(8.0, (y1 - y0) * sx_scale)),
                    )
                except Exception:
                    pass
            elif el["type"] == "table":
                rows_data = el["rows"]
                if not rows_data:
                    continue
                ncols = max(len(r) for r in rows_data)
                if ncols == 0:
                    continue
                x0, y0, x1, y1 = el["bbox"]
                shape = slide.shapes.add_table(
                    len(rows_data),
                    ncols,
                    Pt(x0 * sx_scale),
                    Pt(y0 * sx_scale),
                    Pt(max(80, (x1 - x0) * sx_scale)),
                    Pt(max(30, (y1 - y0) * sx_scale)),
                )
                tbl = shape.table
                for r_i, row_cells in enumerate(rows_data):
                    for c_i, c_info in enumerate(row_cells):
                        cell = tbl.cell(r_i, c_i)
                        if c_info.get("bg"):
                            cell.fill.solid()
                            cbg = apply_color_override(c_info["bg"], options.color_overrides) or c_info["bg"]
                            r, g, b = hex_to_rgb_tuple(cbg)
                            cell.fill.fore_color.rgb = RGBColor(r, g, b)
                        cell.text = apply_text_replacements(
                            "".join(sp["text"] for sp in c_info["spans"]),
                            options.text_replacements,
                        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))


def _build_md_or_txt_from_structured(pages_data: List[Dict[str, Any]], output_path: Path, is_md: bool) -> None:
    lines_out: List[str] = []
    for p_idx, pdata in enumerate(pages_data):
        if p_idx > 0 and is_md:
            lines_out.append("\n---\n")
        body_sz = pdata["body_size"]
        for el in pdata["elements"]:
            if el["type"] == "paragraph":
                text = " ".join("".join(sp["text"] for sp in ln).strip() for ln in el["lines"]).strip()
                if not text:
                    continue
                max_sz = max(sp["size"] for ln in el["lines"] for sp in ln)
                if is_md:
                    if max_sz >= body_sz * 1.6 and len(text) < 160:
                        lines_out.append(f"# {text}\n")
                    elif max_sz >= body_sz * 1.3 and len(text) < 160:
                        lines_out.append(f"## {text}\n")
                    else:
                        lines_out.append(f"{text}\n")
                else:
                    lines_out.append(f"{text}\n")
            elif el["type"] == "table":
                rows = el["rows"]
                if not rows:
                    continue
                if is_md:
                    for r_i, row in enumerate(rows):
                        cells = ["".join(sp["text"] for sp in c["spans"]).replace("\n", " ").strip() for c in row]
                        lines_out.append("| " + " | ".join(cells) + " |")
                        if r_i == 0:
                            lines_out.append("| " + " | ".join("---" for _ in cells) + " |")
                    lines_out.append("")
                else:
                    for row in rows:
                        cells = ["".join(sp["text"] for sp in c["spans"]).replace("\n", " ").strip() for c in row]
                        lines_out.append("\t".join(cells))
                    lines_out.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines_out), encoding="utf-8")


# ---------------------------------------------------------------------------
# OCR mode via rapidocr-onnxruntime
# ---------------------------------------------------------------------------

_OCR_ENGINE = None


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _sample_ocr_box_colors(img_arr: np.ndarray, box: List[List[float]]) -> Tuple[str, Optional[str]]:
    """
    Sample foreground text color and local background fill color from the rendered page image
    for an OCR bounding box [[x0,y0], [x1,y1], [x2,y2], [x3,y3]].
    """
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    h_img, w_img = img_arr.shape[:2]
    x0 = max(0, int(min(xs)))
    y0 = max(0, int(min(ys)))
    x1 = min(w_img, int(max(xs)))
    y1 = min(h_img, int(max(ys)))
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return "#0F172A", None

    patch = img_arr[y0:y1, x0:x1, :3]
    # Border pixels of patch give background color
    border = np.vstack([patch[0, :], patch[-1, :], patch[:, 0], patch[:, -1]])
    bg_rgb = np.median(border, axis=0)
    bg_hex = rgb_tuple_to_hex((int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2])))

    # Pixels farthest from background color represent ink
    flat = patch.reshape(-1, 3).astype(float)
    dists = np.linalg.norm(flat - bg_rgb.astype(float), axis=1)
    if np.max(dists) < 18.0:
        fg_hex = "#0F172A"
    else:
        thresh = np.percentile(dists, 82)
        ink_pixels = flat[dists >= thresh]
        fg_rgb = np.median(ink_pixels, axis=0)
        fg_hex = rgb_tuple_to_hex((int(fg_rgb[0]), int(fg_rgb[1]), int(fg_rgb[2])))

    box_bg = None if is_near_white(bg_hex, threshold=245) else bg_hex
    return fg_hex, box_bg


def _extract_ocr_structured_pages(pdf_path: Path, options: ConversionOptions) -> List[Dict[str, Any]]:
    from PIL import Image
    from app.converters.vector_tracer import analyze_raster_typography

    dpi = max(200, int(options.dpi or 200))
    doc = fitz.open(str(pdf_path))
    pages_data: List[Dict[str, Any]] = []

    try:
        indices = parse_page_range(options.page_range, len(doc))
        for p_idx in indices:
            page = doc[p_idx]
            pw, ph = float(page.rect.width), float(page.rect.height)
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

            info = analyze_raster_typography(pil_img, pw, ph, options=options, run_ocr=True)
            page_bg = info["edge_bg"] if (options.preserve_background and info["edge_bg"] != "#FFFFFF") else None
            text_blocks = info["text_blocks"]
            sizes: List[float] = [float(tb["font_size_pt"]) for tb in text_blocks]

            # Group analyzed text blocks into lines by vertical center proximity
            items = []
            for tb in text_blocks:
                items.append({
                    "x0": tb["x0_pt"],
                    "y0": tb["y0_pt"],
                    "x1": tb["x1_pt"],
                    "y1": tb["y1_pt"],
                    "text": tb["text"],
                    "size": round(tb["font_size_pt"], 1),
                    "color": tb["color"],
                    "bg": tb["local_bg_hex"] if (tb["local_bg_hex"] and tb["local_bg_hex"] != "#FFFFFF" and tb["local_bg_hex"] != page_bg) else None,
                    "font": tb["font_family"],
                    "bold": bool(tb["bold"]),
                    "italic": bool(tb["italic"]),
                })

            items.sort(key=lambda it: (it["y0"], it["x0"]))
            lines_grouped: List[List[Dict[str, Any]]] = []
            for it in items:
                cy = (it["y0"] + it["y1"]) / 2.0
                placed = False
                for grp in lines_grouped:
                    gcy = statistics.mean((g["y0"] + g["y1"]) / 2.0 for g in grp)
                    gh = max(8.0, statistics.mean(g["y1"] - g["y0"] for g in grp))
                    if abs(cy - gcy) <= gh * 0.55:
                        grp.append(it)
                        placed = True
                        break
                if not placed:
                    lines_grouped.append([it])

            elements: List[Dict[str, Any]] = []
            for grp in lines_grouped:
                grp.sort(key=lambda g: g["x0"])
                line_spans = []
                for idx, g in enumerate(grp):
                    txt = g["text"] if idx == len(grp) - 1 else g["text"] + " "
                    line_spans.append({
                        "text": txt,
                        "font": g["font"],
                        "size": g["size"],
                        "color": g["color"],
                        "bold": g["bold"],
                        "italic": g["italic"],
                        "underline": False,
                        "strike": False,
                        "super": False,
                        "bg": g["bg"],
                    })
                elements.append({
                    "type": "paragraph",
                    "y0": min(g["y0"] for g in grp),
                    "x0": min(g["x0"] for g in grp),
                    "bbox": (
                        min(g["x0"] for g in grp),
                        min(g["y0"] for g in grp),
                        max(g["x1"] for g in grp),
                        max(g["y1"] for g in grp),
                    ),
                    "bg": None,
                    "lines": [line_spans],
                })

            pages_data.append({
                "page_num": p_idx + 1,
                "width": pw,
                "height": ph,
                "page_bg": page_bg,
                "body_size": statistics.median(sizes) if sizes else 11.0,
                "filled_rects": [],
                "elements": elements,
            })
        return pages_data
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Public conversion entrypoints
# ---------------------------------------------------------------------------

def convert_pdf_to_doc(
    pdf_path: Path,
    output_path: Path,
    target_format: str,
    mode: str = "exact",
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    target = target_format.lower().lstrip(".")
    mode = (mode or "exact").lower()

    if target == "psd":
        from app.converters.design_formats import pdf_to_psd
        return pdf_to_psd(pdf_path, output_path, options=options, warnings=warnings)

    if target == "svg":
        from app.converters.design_formats import pdf_to_svg
        return pdf_to_svg(pdf_path, output_path, mode=mode, options=options, warnings=warnings)

    if target == "cdr":
        from app.converters.design_formats import pdf_to_cdr
        return pdf_to_cdr(pdf_path, output_path, mode=mode, options=options, warnings=warnings)

    # Auto-detect scanned PDF -> trigger OCR if auto_ocr=True
    use_ocr = (mode == "ocr")
    if not use_ocr and options.auto_ocr:
        doc = fitz.open(str(pdf_path))
        try:
            total_chars = sum(len(p.get_text("text").strip()) for p in doc)
            total_imgs = sum(len(p.get_images(full=True)) for p in doc)
            if total_imgs > 0 and (total_chars / max(1, len(doc))) < 25:
                use_ocr = True
                warnings.append("Scanned PDF detected — automatically switched to RapidOCR engine.")
        finally:
            doc.close()

    if use_ocr:
        pages_data = _extract_ocr_structured_pages(pdf_path, options)
        if target == "docx":
            _build_docx_from_structured(pages_data, output_path, options)
        elif target == "html":
            _build_flow_html_from_structured(pages_data, output_path, pdf_path.stem, options)
        elif target == "odt":
            _build_odt_from_structured(pages_data, output_path, options)
        elif target == "rtf":
            _build_rtf_from_structured(pages_data, output_path)
        elif target == "pptx":
            _build_pptx_from_structured(pages_data, output_path, options)
        elif target == "ppt":
            from app.utils.office import ppt_convert
            with tempfile.TemporaryDirectory(prefix="docmorph_ppt_") as tmpdir:
                tmp_pptx = Path(tmpdir) / f"{pdf_path.stem}.pptx"
                _build_pptx_from_structured(pages_data, tmp_pptx, options)
                ppt_convert(tmp_pptx, output_path, "ppt")
        elif target in ("md", "txt"):
            _build_md_or_txt_from_structured(pages_data, output_path, is_md=(target == "md"))
        else:
            raise ValueError(f"Unsupported OCR target format: .{target}")
        return output_path

    # EXACT MODE
    if mode == "exact":
        if target == "html":
            _build_exact_html_from_pdf(pdf_path, output_path, options)
            return output_path

        if target in ("docx", "odt", "rtf"):
            with tempfile.TemporaryDirectory(prefix="docmorph_exact_") as tmpdir:
                tmp_docx = output_path if target == "docx" else Path(tmpdir) / f"{pdf_path.stem}.docx"
                pdf2docx_ok = False
                try:
                    from pdf2docx import Converter
                    doc_tmp = fitz.open(str(pdf_path))
                    total_p = len(doc_tmp)
                    doc_tmp.close()
                    pages_idx = parse_page_range(options.page_range, total_p)
                    cv = Converter(str(pdf_path))
                    try:
                        cv.convert(str(tmp_docx), pages=pages_idx)
                    finally:
                        cv.close()
                    if tmp_docx.exists() and tmp_docx.stat().st_size > 0:
                        _postprocess_pdf2docx(tmp_docx, pdf_path, options)
                        pdf2docx_ok = True
                except Exception as exc:
                    warnings.append(f"pdf2docx exact layout fallback to structured builder ({exc})")

                if not pdf2docx_ok:
                    pages_data = _extract_structured_pages(pdf_path, options)
                    _build_docx_from_structured(pages_data, tmp_docx, options)

                if target == "docx":
                    return output_path

                # Convert rich exact DOCX -> ODT or RTF via Word COM, else structured fallback
                try:
                    word_convert(tmp_docx, output_path, target)
                    if output_path.exists() and output_path.stat().st_size > 0:
                        return output_path
                except Exception as exc:
                    warnings.append(f"Word COM {target.upper()} conversion fallback ({exc})")
                    pages_data = _extract_structured_pages(pdf_path, options)
                    if target == "odt":
                        _build_odt_from_structured(pages_data, output_path, options)
                    else:
                        _build_rtf_from_structured(pages_data, output_path)
                    return output_path

    # FLOW MODE (and exact mode for pptx / md / txt)
    pages_data = _extract_structured_pages(pdf_path, options)
    if target == "docx":
        _build_docx_from_structured(pages_data, output_path, options)
    elif target == "html":
        _build_flow_html_from_structured(pages_data, output_path, pdf_path.stem, options)
    elif target == "odt":
        _build_odt_from_structured(pages_data, output_path, options)
    elif target == "rtf":
        _build_rtf_from_structured(pages_data, output_path)
    elif target == "pptx":
        _build_pptx_from_structured(pages_data, output_path, options)
    elif target == "ppt":
        from app.utils.office import ppt_convert
        with tempfile.TemporaryDirectory(prefix="docmorph_ppt_") as tmpdir:
            tmp_pptx = Path(tmpdir) / f"{pdf_path.stem}.pptx"
            _build_pptx_from_structured(pages_data, tmp_pptx, options)
            ppt_convert(tmp_pptx, output_path, "ppt")
    elif target in ("md", "txt"):
        _build_md_or_txt_from_structured(pages_data, output_path, is_md=(target == "md"))
    else:
        raise ValueError(f"Unsupported target format: .{target}")
    return output_path


def convert_doc_to_doc(
    input_path: Path,
    output_path: Path,
    target_format: str,
    mode: str = "exact",
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Convert between non-PDF document formats (Doc -> Doc)."""
    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    src_ext = input_path.suffix.lower().lstrip(".")
    tgt_ext = target_format.lower().lstrip(".")

    from app.config import IMAGE_INPUT_FORMATS
    if src_ext in IMAGE_INPUT_FORMATS and tgt_ext == "svg":
        from app.converters.design_formats import image_to_svg
        return image_to_svg(input_path, output_path, mode=mode, options=options, warnings=warnings)

    # Fast native PowerPoint / CorelDRAW / Word COM paths
    ppt_src = {"ppt", "pptx", "ppsx", "pps", "potx", "pptm", "odp"}
    ppt_tgt = {"pptx", "ppt", "ppsx", "potx", "odp"}
    if src_ext in ppt_src and tgt_ext in ppt_tgt:
        try:
            from app.utils.office import ppt_convert
            ppt_convert(input_path, output_path, tgt_ext)
            if output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as exc:
            warnings.append(f"Direct PowerPoint conversion fallback via PDF pipeline ({exc})")

    cdr_src = {"cdr", "cdt", "cmx"}
    if src_ext in cdr_src and tgt_ext in ("cdr", "cdt", "cmx"):
        try:
            from app.utils.office import coreldraw_convert
            coreldraw_convert(input_path, output_path, tgt_ext)
            if output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as exc:
            warnings.append(f"Direct CorelDRAW conversion fallback ({exc})")

    # Fast native Word COM path for Word-compatible document formats
    word_src = {"docx", "doc", "rtf", "odt", "html", "htm"}
    word_tgt = {"docx", "doc", "rtf", "odt", "html", "txt"}
    if src_ext in word_src and tgt_ext in word_tgt and not options.font_overrides:
        try:
            word_convert(input_path, output_path, tgt_ext)
            if output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as exc:
            warnings.append(f"Direct Word COM Doc->Doc fallback via PDF pipeline ({exc})")

    # Universal high-fidelity bridge: Source Doc -> PDF -> Target Doc
    from app.converters.forward import convert_to_pdf

    with tempfile.TemporaryDirectory(prefix="docmorph_bridge_") as tmpdir:
        bridge_pdf = Path(tmpdir) / f"{input_path.stem}.pdf"
        convert_to_pdf(input_path, bridge_pdf, options=options, warnings=warnings)
        return convert_pdf_to_doc(
            bridge_pdf,
            output_path,
            target_format=tgt_ext,
            mode=mode,
            options=options,
            warnings=warnings,
        )
