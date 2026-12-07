from __future__ import annotations
import json
import shutil
import threading
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import fitz
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.config import FORMAT_MATRIX, IMAGE_INPUT_FORMATS, PREVIEWS_DIR, TEMP_DIR
from app.models import DocumentFingerprint, FontFingerprint, InspectResponse
from app.utils.fonts import (
    int_color_to_hex,
    is_font_installed,
    is_near_white,
    normalize_font_family,
    rgb_float_to_hex,
    rgb_tuple_to_hex,
    suggest_fallback_font,
)


def _sample_edge_background_color(pix: fitz.Pixmap) -> Optional[str]:
    """Sample the 4 edges of a rendered page pixmap to detect uniform non-white page background."""
    if pix.width < 10 or pix.height < 10:
        return None
    n = pix.n
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, n)
    rgb = arr[:, :, :3]
    # Sample a thin strip along top, bottom, left, right margins (4px inset)
    margin = min(6, pix.width // 10, pix.height // 10)
    top = rgb[margin, ::4]
    bottom = rgb[-margin - 1, ::4]
    left = rgb[::4, margin]
    right = rgb[::4, -margin - 1]
    edges = np.vstack([top, bottom, left, right])
    # Quantize slightly to find dominant edge color
    quant = (edges // 4) * 4
    vals, counts = np.unique(quant.reshape(-1, 3), axis=0, return_counts=True)
    idx = int(np.argmax(counts))
    dominant = vals[idx]
    ratio = counts[idx] / len(edges)
    if ratio < 0.55:
        return None
    # Get median of matching pixels for exact color
    mask = np.all(np.abs(edges.astype(int) - dominant.astype(int)) <= 8, axis=1)
    exact = np.median(edges[mask], axis=0).astype(int)
    hex_col = rgb_tuple_to_hex((int(exact[0]), int(exact[1]), int(exact[2])))
    if is_near_white(hex_col, threshold=248):
        return None
    return hex_col


def get_cached_bridge_pdf(cache_key: str) -> Optional[Path]:
    """Return cached intermediate PDF path if it exists and is non-empty."""
    if not cache_key:
        return None
    p = TEMP_DIR / "bridge" / f"{cache_key}.pdf"
    if p.exists() and p.is_file() and p.stat().st_size > 0:
        return p
    return None


def set_cached_bridge_pdf(cache_key: str, pdf_path: Path, move: bool = False) -> Optional[Path]:
    """Persist intermediate PDF in cache for instant reuse during conversion and Open/Edit In."""
    if not cache_key or not pdf_path.exists() or pdf_path.stat().st_size == 0:
        return None
    dest = TEMP_DIR / "bridge" / f"{cache_key}.pdf"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if move:
        if dest.exists():
            try:
                dest.unlink()
            except Exception:
                pass
        shutil.move(str(pdf_path), str(dest))
    else:
        shutil.copy2(str(pdf_path), str(dest))
    return dest


_PREVIEW_RENDER_LOCK = threading.Lock()


def render_single_pdf_page_preview(
    pdf_path: Path,
    file_id: str,
    kind: str,
    page_num: int,
    dpi: int = 120,
    prefetch_next: int = 2,
) -> Optional[Path]:
    """Lazily render a 1-indexed PDF page preview (plus small prefetch window) to PNG."""
    out_dir = PREVIEWS_DIR / file_id / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    target_png = out_dir / f"page_{page_num}.png"
    if target_png.exists() and target_png.stat().st_size > 0:
        return target_png

    with _PREVIEW_RENDER_LOCK:
        if target_png.exists() and target_png.stat().st_size > 0:
            return target_png
        doc = fitz.open(str(pdf_path))
        try:
            total = len(doc)
            if page_num < 1 or page_num > total:
                return None
            end_page = min(total, page_num + max(0, prefetch_next))
            for p_one in range(page_num, end_page + 1):
                p_file = out_dir / f"page_{p_one}.png"
                if not p_file.exists() or p_file.stat().st_size == 0:
                    pix = doc[p_one - 1].get_pixmap(dpi=dpi, alpha=False)
                    pix.save(str(p_file))
            return target_png if target_png.exists() else None
        finally:
            doc.close()


def render_pdf_previews(
    pdf_path: Path,
    file_id: str,
    kind: str = "original",
    dpi: int = 120,
    max_pages: Optional[int] = None,
    eager_limit: int = 8,
) -> List[str]:
    """
    Generate preview URLs for every page (no 50-page cap) while eagerly rendering
    only the first `eager_limit` pages so multi-page documents open near-instantly.
    Remaining pages are rendered lazily on-demand by /preview/{kind}/{page}.
    """
    out_dir = PREVIEWS_DIR / file_id / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    # Clear old previews of this kind
    for old in out_dir.glob("page_*.png"):
        old.unlink()

    urls: List[str] = []
    doc = fitz.open(str(pdf_path))
    try:
        total = len(doc) if max_pages is None else min(len(doc), max_pages)
        eager = min(total, max(1, eager_limit))
        for i in range(total):
            if i < eager:
                page = doc[i]
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                out_file = out_dir / f"page_{i + 1}.png"
                pix.save(str(out_file))
            urls.append(f"/api/files/{file_id}/preview/{kind}/{i + 1}")
    finally:
        doc.close()
    return urls


def render_fallback_text_preview(text: str, file_id: str, kind: str = "original", title: str = "") -> List[str]:
    """Render a clean PNG preview when a document cannot be rendered via Office/Chrome."""
    out_dir = PREVIEWS_DIR / file_id / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (850, 1100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 48
    if title:
        draw.text((48, y), title[:80], fill=(15, 23, 42))
        y += 36
        draw.line([(48, y), (802, y)], fill=(226, 232, 240), width=1)
        y += 20
    lines = (text or "(Empty document)").splitlines()
    for line in lines[:55]:
        draw.text((48, y), line[:105], fill=(51, 65, 85))
        y += 18
        if y > 1050:
            break
    out_file = out_dir / "page_1.png"
    img.save(str(out_file))
    return [f"/api/files/{file_id}/preview/{kind}/1"]


def inspect_pdf_fingerprint(pdf_path: Path, file_id: str, generate_previews: bool = True) -> Tuple[int, bool, DocumentFingerprint, List[str]]:
    doc = fitz.open(str(pdf_path))
    try:
        page_count = len(doc)
        font_map: Dict[str, Dict[str, Any]] = {}
        text_colors: Counter = Counter()
        bg_colors: Counter = Counter()
        page_bg_candidates: Counter = Counter()
        total_chars = 0
        total_images = 0
        has_tables = False
        preview_urls: List[str] = []

        if generate_previews:
            out_dir = PREVIEWS_DIR / file_id / "original"
            out_dir.mkdir(parents=True, exist_ok=True)
            for old in out_dir.glob("page_*.png"):
                old.unlink()

        eager_previews = min(page_count, 8)
        if page_count <= 24:
            scan_indices = list(range(page_count))
        else:
            # Scan first 12 pages plus 12 evenly spaced pages across huge documents for sub-second inspection
            step = max(1, (page_count - 12) // 12)
            sampled = list(range(12, page_count, step))[:12]
            scan_indices = sorted(set(list(range(12)) + sampled))

        for p_idx in scan_indices:
            page = doc[p_idx]
            page_area = max(1.0, page.rect.width * page.rect.height)
            # Images
            imgs = page.get_images(full=True)
            total_images += len(imgs)

            # Tables (best effort)
            if not has_tables and hasattr(page, "find_tables"):
                try:
                    tf = page.find_tables()
                    if tf and len(tf.tables) > 0:
                        has_tables = True
                except Exception:
                    pass

            # Drawings for fills, highlights, and page background rects
            horiz_lines: List[Tuple[float, float, float]] = []  # (y, x0, x1)
            try:
                drawings = page.get_drawings()
            except Exception:
                drawings = []

            for d in drawings:
                fill = d.get("fill")
                rect = d.get("rect")
                if fill:
                    hex_fill = rgb_float_to_hex(tuple(fill))
                    if hex_fill and not is_near_white(hex_fill, threshold=250):
                        bg_colors[hex_fill] += 1
                        if rect:
                            rect_area = max(0.0, rect.width * rect.height)
                            if rect_area >= 0.80 * page_area:
                                page_bg_candidates[hex_fill] += 1
                # Collect thin horizontal strokes to detect underline/strikethrough lines
                if rect and rect.height <= 2.5 and rect.width >= 6.0:
                    horiz_lines.append(((rect.y0 + rect.y1) / 2.0, rect.x0, rect.x1))

            # Text spans
            text_dict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        txt = span.get("text", "")
                        if not txt.strip():
                            continue
                        total_chars += len(txt.strip())

                        raw_font = span.get("font", "Calibri")
                        family, name_styles = normalize_font_family(raw_font)
                        flags = int(span.get("flags", 0))
                        size_pt = round(float(span.get("size", 11.0)), 2)

                        styles: Set[str] = set(name_styles)
                        if flags & (1 << 4):
                            styles.add("bold")
                        if flags & (1 << 1):
                            styles.add("italic")
                        if flags & (1 << 0):
                            styles.add("superscript")

                        # Check underline / strike via thin horizontal drawings intersecting span bbox
                        sb = span.get("bbox")
                        if sb and horiz_lines:
                            sx0, sy0, sx1, sy1 = sb
                            sh = max(1.0, sy1 - sy0)
                            for ly, lx0, lx1 in horiz_lines:
                                if min(sx1, lx1) - max(sx0, lx0) >= (sx1 - sx0) * 0.5:
                                    if sy0 + sh * 0.35 <= ly <= sy0 + sh * 0.68:
                                        styles.add("strikethrough")
                                    elif sy0 + sh * 0.72 <= ly <= sy1 + 3.0:
                                        styles.add("underline")

                        if family not in font_map:
                            installed, _ = is_font_installed(family)
                            font_map[family] = {
                                "name": family,
                                "raw_names": set(),
                                "installed": installed,
                                "suggested_fallback": suggest_fallback_font(family),
                                "styles": set(),
                                "sizes_pt": set(),
                            }
                        entry = font_map[family]
                        entry["raw_names"].add(raw_font)
                        entry["styles"].update(styles)
                        entry["sizes_pt"].add(size_pt)

                        col_hex = int_color_to_hex(int(span.get("color", 0)))
                        text_colors[col_hex] += 1

            # Edge-pixel sampling & eager preview PNG generation (first 8 pages; remaining rendered on-demand)
            if (generate_previews and p_idx < eager_previews) or (not page_bg_candidates and p_idx < 3):
                pix = page.get_pixmap(dpi=120 if (generate_previews and p_idx < eager_previews) else 72, alpha=False)
                edge_bg = _sample_edge_background_color(pix)
                if edge_bg:
                    page_bg_candidates[edge_bg] += 1
                    bg_colors[edge_bg] += 1
                if generate_previews and p_idx < eager_previews:
                    out_file = PREVIEWS_DIR / file_id / "original" / f"page_{p_idx + 1}.png"
                    pix.save(str(out_file))

        if generate_previews:
            preview_urls = [f"/api/files/{file_id}/preview/original/{i + 1}" for i in range(page_count)]

        scanned_divisor = max(1, len(scan_indices))
        avg_chars_per_page = total_chars / scanned_divisor
        is_scanned = (total_images > 0 and avg_chars_per_page < 25)

        page_bg_color: Optional[str] = None
        if page_bg_candidates:
            page_bg_color = page_bg_candidates.most_common(1)[0][0]

        fonts_list: List[FontFingerprint] = []
        for fdata in font_map.values():
            fonts_list.append(
                FontFingerprint(
                    name=fdata["name"],
                    raw_names=sorted(fdata["raw_names"]),
                    installed=fdata["installed"],
                    suggested_fallback=fdata["suggested_fallback"],
                    styles=sorted(fdata["styles"]),
                    sizes_pt=sorted(fdata["sizes_pt"]),
                )
            )
        fonts_list.sort(key=lambda f: f.name.lower())

        fp = DocumentFingerprint(
            fonts=fonts_list,
            text_colors=[c for c, _ in text_colors.most_common(16)],
            background_colors=[c for c, _ in bg_colors.most_common(16)],
            has_page_background=page_bg_color is not None,
            page_background_color=page_bg_color,
            has_images=total_images > 0,
            has_tables=has_tables,
        )
        if is_scanned and (not fonts_list or len(fp.text_colors) == 0) and len(doc) > 0:
            try:
                from app.converters.vector_tracer import analyze_raster_typography
                p0 = doc[0]
                pix0 = p0.get_pixmap(dpi=150, alpha=False)
                pil0 = Image.frombytes("RGB", (pix0.width, pix0.height), pix0.samples)
                info0 = analyze_raster_typography(pil0, float(p0.rect.width), float(p0.rect.height), run_ocr=True)
                fp0: DocumentFingerprint = info0["fingerprint"]
                if not fonts_list:
                    fp.fonts = fp0.fonts
                if len(fp.text_colors) == 0:
                    fp.text_colors = fp0.text_colors
                if not fp.has_page_background and fp0.has_page_background:
                    fp.has_page_background = True
                    fp.page_background_color = fp0.page_background_color
                    fp.background_colors = fp0.background_colors
            except Exception:
                pass
        return page_count, is_scanned, fp, preview_urls
    finally:
        doc.close()


def _inspect_docx_direct(docx_path: Path) -> DocumentFingerprint:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(docx_path))
    font_map: Dict[str, Dict[str, Any]] = {}
    text_colors: Counter = Counter()
    bg_colors: Counter = Counter()
    page_bg_color: Optional[str] = None
    has_images = False
    has_tables = len(doc.tables) > 0

    # Check document background XML (<w:background w:color="..."/>)
    bg_elem = doc.element.find(qn("w:background"))
    if bg_elem is not None:
        col = bg_elem.get(qn("w:color"))
        if col and col.lower() not in ("auto", "ffffff"):
            page_bg_color = f"#{col.upper()}"
            bg_colors[page_bg_color] += 1

    # Also check header/section page-covering shapes or shading if any
    def record_run(run, para_style=None):
        nonlocal has_images
        if run._element.xpath(".//*[local-name()='drawing' or local-name()='pict']"):
            has_images = True
        font_name = run.font.name
        if not font_name and para_style and para_style.font:
            font_name = para_style.font.name
        if not font_name:
            font_name = doc.styles["Normal"].font.name or "Calibri"
        family, _ = normalize_font_family(font_name)
        if family not in font_map:
            installed, _ = is_font_installed(family)
            font_map[family] = {
                "name": family,
                "raw_names": set(),
                "installed": installed,
                "suggested_fallback": suggest_fallback_font(family),
                "styles": set(),
                "sizes_pt": set(),
            }
        entry = font_map[family]
        entry["raw_names"].add(font_name)
        if run.bold:
            entry["styles"].add("bold")
        if run.italic:
            entry["styles"].add("italic")
        if run.underline:
            entry["styles"].add("underline")
        if run.font.strike:
            entry["styles"].add("strikethrough")
        size = run.font.size or (para_style.font.size if para_style and para_style.font else None)
        if size is not None:
            entry["sizes_pt"].add(round(size.pt, 2))
        else:
            entry["sizes_pt"].add(11.0)
        if run.font.color and run.font.color.rgb:
            text_colors[f"#{str(run.font.color.rgb).upper()}"] += 1
        # Check shading / highlight on run
        rPr = run._r.find(qn("w:rPr"))
        if rPr is not None:
            shd = rPr.find(qn("w:shd"))
            if shd is not None:
                fill = shd.get(qn("w:fill"))
                if fill and fill.lower() not in ("auto", "clear", "ffffff"):
                    bg_colors[f"#{fill.upper()}"] += 1
            hl = rPr.find(qn("w:highlight"))
            if hl is not None:
                val = hl.get(qn("w:val"))
                hl_map = {
                    "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF",
                    "magenta": "#FF00FF", "blue": "#0000FF", "red": "#FF0000",
                    "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000",
                    "darkMagenta": "#800080", "darkRed": "#800000", "darkYellow": "#808000",
                    "darkGray": "#808080", "lightGray": "#C0C0C0", "black": "#000000",
                }
                if val in hl_map:
                    bg_colors[hl_map[val]] += 1

    for p in doc.paragraphs:
        pPr = p._p.find(qn("w:pPr"))
        if pPr is not None:
            shd = pPr.find(qn("w:shd"))
            if shd is not None:
                fill = shd.get(qn("w:fill"))
                if fill and fill.lower() not in ("auto", "clear", "ffffff"):
                    bg_colors[f"#{fill.upper()}"] += 1
        for r in p.runs:
            record_run(r, p.style)

    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                tcPr = cell._tc.find(qn("w:tcPr"))
                if tcPr is not None:
                    shd = tcPr.find(qn("w:shd"))
                    if shd is not None:
                        fill = shd.get(qn("w:fill"))
                        if fill and fill.lower() not in ("auto", "clear", "ffffff"):
                            bg_colors[f"#{fill.upper()}"] += 1
                for p in cell.paragraphs:
                    for r in p.runs:
                        record_run(r, p.style)

    fonts_list = [
        FontFingerprint(
            name=v["name"],
            raw_names=sorted(v["raw_names"]),
            installed=v["installed"],
            suggested_fallback=v["suggested_fallback"],
            styles=sorted(v["styles"]),
            sizes_pt=sorted(v["sizes_pt"]),
        )
        for v in sorted(font_map.values(), key=lambda x: x["name"].lower())
    ]
    return DocumentFingerprint(
        fonts=fonts_list,
        text_colors=[c for c, _ in text_colors.most_common(16)] or ["#0F172A"],
        background_colors=[c for c, _ in bg_colors.most_common(16)],
        has_page_background=page_bg_color is not None,
        page_background_color=page_bg_color,
        has_images=has_images,
        has_tables=has_tables,
    )


def inspect_document(file_path: Path, file_id: str, original_filename: str) -> InspectResponse:
    ext = file_path.suffix.lower().lstrip(".")
    size_bytes = file_path.stat().st_size
    raw_targets = FORMAT_MATRIX.get(ext, ["pdf", "docx", "html", "txt"])
    # Exclude proprietary COM-only .cdr from 'Best' badge recommendations so zero-dependency targets lead
    recommended = [t for t in raw_targets if t != "cdr"] or raw_targets

    if ext == "pdf":
        page_count, is_scanned, fp, previews = inspect_pdf_fingerprint(file_path, file_id, generate_previews=True)
        return InspectResponse(
            file_id=file_id,
            filename=original_filename,
            ext=ext,
            size_bytes=size_bytes,
            page_count=page_count,
            is_scanned=is_scanned,
            fingerprint=fp,
            recommended_targets=recommended,
            preview_pages=previews,
        )

    if ext in ("psd", "psb"):
        from app.converters.design_formats import inspect_psd
        page_count, is_scanned, fp, previews = inspect_psd(file_path, file_id)
        return InspectResponse(
            file_id=file_id,
            filename=original_filename,
            ext=ext,
            size_bytes=size_bytes,
            page_count=page_count,
            is_scanned=is_scanned,
            fingerprint=fp,
            recommended_targets=recommended,
            preview_pages=previews,
        )

    if ext in IMAGE_INPUT_FORMATS:
        from app.converters.design_formats import inspect_image
        page_count, is_scanned, fp, previews = inspect_image(file_path, file_id)
        return InspectResponse(
            file_id=file_id,
            filename=original_filename,
            ext=ext,
            size_bytes=size_bytes,
            page_count=page_count,
            is_scanned=is_scanned,
            fingerprint=fp,
            recommended_targets=recommended,
            preview_pages=previews,
        )

    # For non-PDF documents, convert to a temp PDF to generate accurate visual previews & fingerprint
    from app.converters.forward import convert_to_pdf

    temp_pdf = TEMP_DIR / f"inspect_{file_id}.pdf"
    fp: Optional[DocumentFingerprint] = None
    if ext == "docx":
        try:
            fp = _inspect_docx_direct(file_path)
        except Exception:
            fp = None

    preview_urls: List[str] = []
    page_count = 1
    try:
        convert_to_pdf(file_path, temp_pdf, options=None)
        if temp_pdf.exists() and temp_pdf.stat().st_size > 0:
            cached_bridge = set_cached_bridge_pdf(file_id, temp_pdf, move=True) or temp_pdf
            pdf_pages, _, pdf_fp, preview_urls = inspect_pdf_fingerprint(cached_bridge, file_id, generate_previews=True)
            page_count = pdf_pages
            if fp is None:
                fp = pdf_fp
            else:
                # Merge any extra colors/backgrounds detected in PDF render if docx XML missed theme colors
                if not fp.has_page_background and pdf_fp.has_page_background:
                    fp.has_page_background = True
                    fp.page_background_color = pdf_fp.page_background_color
                for bgc in pdf_fp.background_colors:
                    if bgc not in fp.background_colors:
                        fp.background_colors.append(bgc)
    except Exception:
        # Fallback preview if render fails
        try:
            raw_text = file_path.read_text(encoding="utf-8", errors="ignore")[:3000]
        except Exception:
            raw_text = f"Preview unavailable for {original_filename}"
        preview_urls = render_fallback_text_preview(raw_text, file_id, kind="original", title=original_filename)
    finally:
        if temp_pdf.exists():
            try:
                temp_pdf.unlink()
            except Exception:
                pass

    if fp is None:
        default_font = "Consolas" if ext in ("json", "xml", "log", "csv", "txt") else "Segoe UI"
        installed, _ = is_font_installed(default_font)
        fp = DocumentFingerprint(
            fonts=[
                FontFingerprint(
                    name=default_font,
                    raw_names=[default_font],
                    installed=installed,
                    suggested_fallback=default_font,
                    styles=[],
                    sizes_pt=[10.5 if ext in ("json", "xml", "log") else 11.0],
                )
            ],
            text_colors=["#0F172A"],
            background_colors=[],
            has_page_background=False,
            page_background_color=None,
            has_images=False,
            has_tables=ext in ("csv", "xlsx"),
        )

    return InspectResponse(
        file_id=file_id,
        filename=original_filename,
        ext=ext,
        size_bytes=size_bytes,
        page_count=page_count,
        is_scanned=False,
        fingerprint=fp,
        recommended_targets=recommended,
        preview_pages=preview_urls,
    )
