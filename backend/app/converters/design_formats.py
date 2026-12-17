from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Counter as CounterType, Dict, List, Optional, Set, Tuple
from collections import Counter

import fitz
import numpy as np
from PIL import Image

from app.config import PREVIEWS_DIR, TEMP_DIR
from app.models import ConversionOptions, DocumentFingerprint, FontFingerprint
from app.utils.fonts import (
    is_font_installed,
    is_near_white,
    normalize_font_family,
    resolve_font_name,
    rgb_tuple_to_hex,
    suggest_fallback_font,
)
from app.utils.office import (
    _is_com_progid_installed,
    coreldraw_convert,
    find_libreoffice_exe,
    libreoffice_convert,
)


def _psd_color_to_hex(fill_color: Any) -> Optional[str]:
    try:
        vals = fill_color.get("Values") if hasattr(fill_color, "get") else None
        if not vals and hasattr(fill_color, "values"):
            vals = fill_color.values
        if vals and len(vals) >= 4:
            # Photoshop TypeLayer FillColor values are usually [A, R, G, B] in 0..1
            r = int(round(max(0.0, min(1.0, float(vals[1]))) * 255))
            g = int(round(max(0.0, min(1.0, float(vals[2]))) * 255))
            b = int(round(max(0.0, min(1.0, float(vals[3]))) * 255))
            return rgb_tuple_to_hex((r, g, b))
    except Exception:
        pass
    return None


def _extract_psd_type_layers(psd) -> Tuple[List[Dict[str, Any]], Counter, Counter, Dict[str, Dict[str, Any]]]:
    """Walk PSD layers recursively to extract TypeLayer text, font families, sizes, and colors."""
    text_items: List[Dict[str, Any]] = []
    text_colors: Counter = Counter()
    bg_colors: Counter = Counter()
    font_map: Dict[str, Dict[str, Any]] = {}

    def walk(layers):
        for layer in layers:
            if not getattr(layer, "visible", True):
                continue
            if hasattr(layer, "is_group") and layer.is_group():
                walk(layer)
                continue

            kind = getattr(layer, "kind", "")
            # Check solid color fill layers for background/accent colors
            if kind == "solidcolor":
                try:
                    sc = getattr(layer, "data", None)
                    if sc and hasattr(sc, "value"):
                        r = int(round(float(sc.value.get(b"Rd  ", 255))))
                        g = int(round(float(sc.value.get(b"Grn ", 255))))
                        b = int(round(float(sc.value.get(b"Bl  ", 255))))
                        hx = rgb_tuple_to_hex((r, g, b))
                        if not is_near_white(hx, threshold=250):
                            bg_colors[hx] += 1
                except Exception:
                    pass

            if kind == "type":
                raw_text = (getattr(layer, "text", "") or "").replace("\r", "\n").strip()
                if not raw_text:
                    continue

                bbox = getattr(layer, "bbox", (0, 0, psd.width, psd.height))
                x0, y0, x1, y1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])

                # Parse engine_dict / resource_dict for font family, size, color
                fonts_in_layer: List[str] = []
                font_size_pt = 14.0
                color_hex = "#0F172A"
                styles: Set[str] = set()

                try:
                    res = getattr(layer, "resource_dict", None) or {}
                    font_set = res.get("FontSet", []) if hasattr(res, "get") else []
                    for fitem in font_set:
                        fname = str(fitem.get("Name", "") if hasattr(fitem, "get") else fitem)
                        if fname:
                            fonts_in_layer.append(fname)
                except Exception:
                    pass

                try:
                    eng = getattr(layer, "engine_dict", None) or {}
                    style_runs = eng.get("StyleRun", {}).get("RunArray", []) if hasattr(eng, "get") else []
                    if style_runs:
                        sdata = style_runs[0].get("StyleSheet", {}).get("StyleSheetData", {})
                        if "FontSize" in sdata:
                            font_size_pt = round(float(sdata["FontSize"]), 2)
                        if "FillColor" in sdata:
                            c_hx = _psd_color_to_hex(sdata["FillColor"])
                            if c_hx:
                                color_hex = c_hx
                        if sdata.get("FauxBold"):
                            styles.add("bold")
                        if sdata.get("FauxItalic"):
                            styles.add("italic")
                        if sdata.get("Underline"):
                            styles.add("underline")
                        if sdata.get("Strikethrough"):
                            styles.add("strikethrough")
                        font_idx = int(sdata.get("Font", 0))
                        if 0 <= font_idx < len(fonts_in_layer):
                            raw_font = fonts_in_layer[font_idx]
                        elif fonts_in_layer:
                            raw_font = fonts_in_layer[0]
                        else:
                            raw_font = "Arial"
                    else:
                        raw_font = fonts_in_layer[0] if fonts_in_layer else "Arial"
                except Exception:
                    raw_font = fonts_in_layer[0] if fonts_in_layer else "Arial"

                # Factor in PSD layer transform scale if present
                try:
                    tr = getattr(layer, "transform", None)
                    if tr and len(tr) >= 4:
                        scale_y = abs(float(tr[3]))
                        if 0.05 < scale_y < 50.0 and abs(scale_y - 1.0) > 0.02:
                            font_size_pt = round(font_size_pt * scale_y, 2)
                except Exception:
                    pass

                fam, nstyles = normalize_font_family(raw_font)
                styles.update(nstyles)
                if fam not in font_map:
                    installed, _ = is_font_installed(fam)
                    font_map[fam] = {
                        "name": fam,
                        "raw_names": set(),
                        "installed": installed,
                        "suggested_fallback": suggest_fallback_font(fam),
                        "styles": set(),
                        "sizes_pt": set(),
                    }
                font_map[fam]["raw_names"].add(raw_font)
                font_map[fam]["styles"].update(styles)
                font_map[fam]["sizes_pt"].add(font_size_pt)
                text_colors[color_hex] += 1

                text_items.append({
                    "text": raw_text,
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "font": fam,
                    "size_pt": font_size_pt,
                    "color": color_hex,
                    "bold": "bold" in styles,
                    "italic": "italic" in styles,
                })

    walk(psd)
    return text_items, text_colors, bg_colors, font_map


def _sample_image_edge_bg(img: Image.Image) -> Optional[str]:
    if img.width < 10 or img.height < 10:
        return None
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    m = min(6, img.width // 10, img.height // 10)
    edges = np.vstack([arr[m, ::4], arr[-m - 1, ::4], arr[::4, m], arr[::4, -m - 1]])
    quant = (edges // 4) * 4
    vals, counts = np.unique(quant.reshape(-1, 3), axis=0, return_counts=True)
    idx = int(np.argmax(counts))
    if counts[idx] / len(edges) < 0.55:
        return None
    dom = vals[idx]
    mask = np.all(np.abs(edges.astype(int) - dom.astype(int)) <= 8, axis=1)
    exact = np.median(edges[mask], axis=0).astype(int)
    hx = rgb_tuple_to_hex((int(exact[0]), int(exact[1]), int(exact[2])))
    return None if is_near_white(hx, threshold=248) else hx


def inspect_psd(psd_path: Path, file_id: str) -> Tuple[int, bool, DocumentFingerprint, List[str]]:
    from psd_tools import PSDImage

    psd = PSDImage.open(str(psd_path))
    comp = psd.composite()
    if comp is None:
        comp = Image.new("RGBA", (max(1, psd.width), max(1, psd.height)), (255, 255, 255, 255))
    rgb_img = comp.convert("RGB")

    out_dir = PREVIEWS_DIR / file_id / "original"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("page_*.png"):
        old.unlink()

    preview_img = rgb_img.copy()
    if max(preview_img.size) > 1800:
        preview_img.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    preview_img.save(str(out_dir / "page_1.png"))
    previews = [f"/api/files/{file_id}/preview/original/1"]

    text_items, text_colors, bg_colors, font_map = _extract_psd_type_layers(psd)
    edge_bg = _sample_image_edge_bg(rgb_img)
    if edge_bg:
        bg_colors[edge_bg] += 1

    if not font_map:
        from app.converters.vector_tracer import analyze_raster_typography
        px_w, px_h = max(1, rgb_img.width), max(1, rgb_img.height)
        sc = min(1.0, 842.0 / max(px_w, px_h))
        if max(px_w, px_h) < 400:
            sc = 595.0 / max(px_w, px_h)
        info = analyze_raster_typography(rgb_img, px_w * sc, px_h * sc, run_ocr=True)
        fp_img: DocumentFingerprint = info["fingerprint"]
        is_scanned = len(text_items) == 0
        return 1, is_scanned, fp_img, previews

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

    fp = DocumentFingerprint(
        fonts=fonts_list,
        text_colors=[c for c, _ in text_colors.most_common(16)] or ["#0F172A"],
        background_colors=[c for c, _ in bg_colors.most_common(16)],
        has_page_background=edge_bg is not None or len(bg_colors) > 0,
        page_background_color=edge_bg or (bg_colors.most_common(1)[0][0] if bg_colors else None),
        has_images=True,
        has_tables=False,
    )
    is_scanned = len(text_items) == 0
    return 1, is_scanned, fp, previews


def psd_to_pdf(
    psd_path: Path,
    pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    from psd_tools import PSDImage

    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []

    psd = PSDImage.open(str(psd_path))
    comp = psd.composite()
    if comp is None:
        comp = Image.new("RGBA", (max(1, psd.width), max(1, psd.height)), (255, 255, 255, 255))

    # Flatten onto white if transparent and preserve_background is False, else preserve RGB composite
    if comp.mode == "RGBA":
        bg = Image.new("RGB", comp.size, (255, 255, 255))
        bg.paste(comp, mask=comp.split()[3])
        rgb_img = bg
    else:
        rgb_img = comp.convert("RGB")

    text_items, _, _, _ = _extract_psd_type_layers(psd)

    # Map PSD pixels to PDF points (cap largest dimension around 842pt for standard printability)
    px_w, px_h = max(1, rgb_img.width), max(1, rgb_img.height)
    scale = min(1.0, 842.0 / max(px_w, px_h))
    # Keep at least ~595pt width if image was tiny
    if max(px_w, px_h) < 400:
        scale = 595.0 / max(px_w, px_h)
    page_w = px_w * scale
    page_h = px_h * scale

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    try:
        page = doc.new_page(width=page_w, height=page_h)
        buf = io.BytesIO()
        rgb_img.save(buf, format="PNG")
        page.insert_image(page.rect, stream=buf.getvalue())

        # Embed searchable/selectable invisible text from PSD TypeLayers
        if text_items:
            for item in text_items:
                tx = item["x0"] * scale
                ty = min(page_h - 4.0, (item["y0"] + item["size_pt"] * 0.85) * scale)
                fs = max(4.0, item["size_pt"] * scale)
                try:
                    page.insert_text(
                        fitz.Point(tx, ty),
                        item["text"],
                        fontname="helv",
                        fontsize=fs,
                        render_mode=3,  # invisible selectable overlay
                    )
                except Exception:
                    pass
        elif options.auto_ocr:
            try:
                from rapidocr_onnxruntime import RapidOCR
                ocr = RapidOCR()
                res, _ = ocr(np.asarray(rgb_img))
                if res:
                    for item in res:
                        box, txt, _ = item
                        if not txt:
                            continue
                        xs = [float(pt[0]) * scale for pt in box]
                        ys = [float(pt[1]) * scale for pt in box]
                        bh = max(6.0, max(ys) - min(ys))
                        page.insert_text(
                            fitz.Point(min(xs), max(ys) - bh * 0.15),
                            str(txt),
                            fontname="helv",
                            fontsize=max(5.0, bh * 0.85),
                            render_mode=3,
                        )
            except Exception as exc:
                warnings.append(f"PSD OCR text layer skipped: {exc}")

        doc.save(str(pdf_path), deflate=True)
    finally:
        doc.close()
    return pdf_path


def pdf_to_psd(
    pdf_path: Path,
    psd_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    import pytoshop
    from pytoshop.user import nested_layers

    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    render_dpi = max(96, min(200, int(options.dpi or 150)))

    doc = fitz.open(str(pdf_path))
    layers = []
    max_w, max_h = 1, 1
    page_images: List[Tuple[str, Image.Image]] = []
    try:
        for idx, page in enumerate(doc):
            if idx >= 15:
                warnings.append("PSD layer export capped at first 15 pages for file size.")
                break
            pix = page.get_pixmap(dpi=render_dpi, alpha=True)
            img = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
            if not options.preserve_background:
                white = Image.new("RGBA", img.size, (255, 255, 255, 255))
                white.paste(img, mask=img.split()[3])
                img = white
            max_w = max(max_w, img.width)
            max_h = max(max_h, img.height)
            page_images.append((f"Page {idx + 1}", img))
    finally:
        doc.close()

    if not page_images:
        raise RuntimeError("No pages available to export to PSD.")

    for name, img in reversed(page_images):
        canvas = Image.new("RGBA", (max_w, max_h), (255, 255, 255, 0))
        canvas.paste(img, (0, 0))
        arr = np.asarray(canvas, dtype=np.uint8)
        layer = nested_layers.Image(
            name=name,
            color_mode=pytoshop.enums.ColorMode.rgb,
            channels={
                0: arr[:, :, 0],
                1: arr[:, :, 1],
                2: arr[:, :, 2],
                -1: arr[:, :, 3],
            },
        )
        layers.append(layer)

    psd = nested_layers.nested_layers_to_psd(
        layers,
        color_mode=pytoshop.enums.ColorMode.rgb,
        size=(max_w, max_h),
        compression=pytoshop.enums.Compression.raw,
    )
    psd_path.parent.mkdir(parents=True, exist_ok=True)
    with open(psd_path, "wb") as fh:
        psd.write(fh)
    return psd_path


def _cdr_zip_thumbnail_to_pdf(cdr_path: Path, pdf_path: Path) -> bool:
    """Fallback for CorelDRAW X4+ ZIP-packaged .cdr/.cdt files when CorelDRAW & LibreOffice are absent."""
    if not zipfile.is_zipfile(cdr_path):
        return False
    with zipfile.ZipFile(cdr_path, "r") as zf:
        candidates = [
            n for n in zf.namelist()
            if n.lower().endswith((".png", ".jpg", ".jpeg", ".bmp"))
            and ("preview" in n.lower() or "thumbnail" in n.lower())
        ]
        if not candidates:
            return False
        # Pick largest preview image
        best = max(candidates, key=lambda n: zf.getinfo(n).file_size)
        raw = zf.read(best)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        doc = fitz.open()
        try:
            page = doc.new_page(width=max(595.0, float(img.width)), height=max(420.0, float(img.height)))
            page.insert_image(page.rect, stream=buf.getvalue())
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            doc.save(str(pdf_path), deflate=True)
        finally:
            doc.close()
        return pdf_path.exists() and pdf_path.stat().st_size > 0


def _is_real_coreldraw_binary(cdr_path: Path) -> bool:
    """Return True if cdr_path looks like a real RIFF CDR or X4+ ZIP containing content/riffData.cdr."""
    try:
        if zipfile.is_zipfile(cdr_path):
            with zipfile.ZipFile(cdr_path, "r") as zf:
                names = {n.lower() for n in zf.namelist()}
                return any("riffdata.cdr" in n or n.endswith(".cdr") or n.endswith(".cmx") for n in names)
        with open(cdr_path, "rb") as fh:
            hdr = fh.read(12)
        return hdr[:4] == b"RIFF"
    except Exception:
        return False


def cdr_to_pdf(
    cdr_path: Path,
    pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    warnings = warnings if warnings is not None else []
    ext = cdr_path.suffix.lower().lstrip(".")
    errors: List[str] = []

    # 1. Try silent headless LibreOffice libcdr first (never pops up splash/modal dialogs)
    if find_libreoffice_exe():
        try:
            libreoffice_convert(cdr_path, pdf_path, "pdf")
            if pdf_path.exists() and pdf_path.stat().st_size > 0:
                return pdf_path
        except Exception as exc:
            errors.append(f"LibreOffice libcdr: {exc}")

    # 2. Try CorelDRAW COM for modern CDRs (only if it has actual CDR/RIFF binary data)
    if _is_real_coreldraw_binary(cdr_path) and _is_com_progid_installed("CorelDRAW.Application"):
        try:
            coreldraw_convert(cdr_path, pdf_path, "pdf")
            if pdf_path.exists() and pdf_path.stat().st_size > 0:
                return pdf_path
        except Exception as exc:
            errors.append(f"CorelDRAW COM: {exc}")

    # 3. Embedded preview PNG fallback for X4+ ZIP-packaged .cdr/.cdt containers
    if _cdr_zip_thumbnail_to_pdf(cdr_path, pdf_path):
        warnings.append(
            f"Converted .{ext} using embedded preview fallback; install CorelDRAW or LibreOffice for full vector fidelity."
        )
        return pdf_path

    detail = "; ".join(errors) if errors else "No CorelDRAW or LibreOffice engine found."
    raise RuntimeError(f"Could not convert .{ext} file to PDF ({detail}).")


def _load_image_frames(img_path: Path) -> List[Image.Image]:
    """Load one or more RGB frames from any Pillow-supported image (JPG, PNG, WEBP, BMP, TIFF, GIF)."""
    from PIL import ImageOps, ImageSequence

    frames: List[Image.Image] = []
    with Image.open(str(img_path)) as im:
        n_frames = getattr(im, "n_frames", 1)
        limit = min(n_frames, 30)
        for idx, frame in enumerate(ImageSequence.Iterator(im)):
            if idx >= limit:
                break
            fixed = ImageOps.exif_transpose(frame.copy())
            if fixed.mode in ("RGBA", "LA") or ("transparency" in fixed.info):
                # Keep the source alpha channel: SVG tracing can now preserve genuinely
                # transparent pixels instead of permanently compositing them onto white.
                frames.append(fixed.convert("RGBA"))
            else:
                frames.append(fixed.convert("RGB"))
    if not frames:
        raise RuntimeError(f"Could not decode image frames from {img_path.name}")
    return frames


def inspect_image(img_path: Path, file_id: str) -> Tuple[int, bool, DocumentFingerprint, List[str]]:
    """Inspect JPEG/PNG/WEBP/BMP/TIFF/GIF image, run multi-font & eroded core palette analysis, and render previews."""
    from app.converters.vector_tracer import analyze_raster_typography

    frames = _load_image_frames(img_path)
    out_dir = PREVIEWS_DIR / file_id / "original"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("page_*.png"):
        old.unlink()

    previews: List[str] = []
    for idx, frame in enumerate(frames):
        prev = frame.copy()
        if max(prev.size) > 1800:
            prev.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        prev.save(str(out_dir / f"page_{idx + 1}.png"))
        previews.append(f"/api/files/{file_id}/preview/original/{idx + 1}")

    first = frames[0]
    px_w, px_h = max(1, first.width), max(1, first.height)
    scale = min(1.0, 842.0 / max(px_w, px_h))
    if max(px_w, px_h) < 400:
        scale = 595.0 / max(px_w, px_h)
    analysis = analyze_raster_typography(first, px_w * scale, px_h * scale, run_ocr=True)
    fp: DocumentFingerprint = analysis["fingerprint"]
    return len(frames), True, fp, previews


def image_to_pdf(
    img_path: Path,
    pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Convert any image (JPG, JPEG, PNG, WEBP, BMP, TIFF, GIF) to crisp searchable PDF."""
    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    frames = _load_image_frames(img_path)

    ocr_engine = None
    if options.auto_ocr:
        try:
            from app.converters.vector_tracer import get_rapidocr_engine
            ocr_engine = get_rapidocr_engine()
        except Exception as exc:
            warnings.append(f"Auto-OCR text layer skipped: {exc}")

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    try:
        for frame in frames:
            px_w, px_h = max(1, frame.width), max(1, frame.height)
            scale = min(1.0, 842.0 / max(px_w, px_h))
            if max(px_w, px_h) < 400:
                scale = 595.0 / max(px_w, px_h)
            page_w, page_h = px_w * scale, px_h * scale
            page = doc.new_page(width=page_w, height=page_h)

            buf = io.BytesIO()
            frame.save(buf, format="PNG")
            page.insert_image(page.rect, stream=buf.getvalue())

            if ocr_engine is not None:
                try:
                    res, _ = ocr_engine(np.asarray(frame))
                    if res:
                        for item in res:
                            box, txt, _ = item
                            if not txt:
                                continue
                            from app.converters.vector_tracer import restore_ocr_spaces
                            txt_clean = restore_ocr_spaces(str(txt))
                            xs = [float(pt[0]) * scale for pt in box]
                            ys = [float(pt[1]) * scale for pt in box]
                            bh = max(6.0, max(ys) - min(ys))
                            page.insert_text(
                                fitz.Point(min(xs), max(ys) - bh * 0.15),
                                txt_clean,
                                fontname="helv",
                                fontsize=max(5.0, bh * 0.85),
                                render_mode=3,
                            )
                except Exception:
                    pass
        doc.save(str(pdf_path), deflate=True)
    finally:
        doc.close()
    return pdf_path


def _raster_page_to_editable_svg(
    img: Image.Image,
    page_w: float,
    page_h: float,
    mode: str = "flow",
    options: Optional[ConversionOptions] = None,
) -> str:
    from app.converters.vector_tracer import decompose_raster_to_editable_svg
    return decompose_raster_to_editable_svg(img, page_w, page_h, mode=mode, options=options)


def _is_image_dominated_page(page: fitz.Page) -> bool:
    """Return True if page is a scan/raster image page (even if invisible OCR text was embedded)."""
    imgs = page.get_image_info(xrefs=True)
    if not imgs:
        return False
    page_area = max(1.0, page.rect.width * page.rect.height)
    max_img_area = max(
        (fitz.Rect(im["bbox"]).width * fitz.Rect(im["bbox"]).height for im in imgs if im.get("bbox")),
        default=0.0,
    )
    try:
        drawings_count = len(page.get_drawings())
    except Exception:
        drawings_count = 0

    # Text can be absent on mixed pages, so use native vector content as the
    # deciding signal: preserve any page that combines a raster image with PDF
    # drawing commands instead of flattening those drawings through tracing.
    if drawings_count > 0:
        return False
    return (max_img_area / page_area) >= 0.70


def _apply_pdf_luminosity_mask_backdrop(
    doc: fitz.Document,
    svg_text: str,
    warnings: List[str],
    page_number: int,
    page_xref: int,
) -> str:
    """Restore an explicit PDF /BC backdrop on a single unambiguous SVG luminosity mask.

    PyMuPDF currently initializes exported luminosity-mask content with white,
    irrespective of the PDF soft-mask dictionary's /BC value. Only patch when
    the document and page expose exactly one candidate mask; otherwise avoid
    guessing which SVG mask belongs to which PDF object.
    """
    import re

    # Walk only indirect objects reachable from this page's resource dictionary.
    # Scanning the whole document incorrectly mixes masks from unrelated pages.
    resource_kind, resource_value = doc.xref_get_key(page_xref, "Resources")
    ancestor_xref = page_xref
    visited_ancestors: Set[int] = set()
    while resource_kind == "null" and ancestor_xref not in visited_ancestors:
        visited_ancestors.add(ancestor_xref)
        parent_kind, parent_value = doc.xref_get_key(ancestor_xref, "Parent")
        if parent_kind != "xref":
            break
        ancestor_xref = int(parent_value.split()[0])
        resource_kind, resource_value = doc.xref_get_key(
            ancestor_xref, "Resources"
        )
    if resource_kind == "null":
        return svg_text

    pending = [
        int(ref)
        for ref in re.findall(r"(\d+)\s+\d+\s+R", resource_value)
    ]
    reachable: Set[int] = set()
    while pending:
        current = pending.pop()
        if current <= 0 or current in reachable or current >= doc.xref_length():
            continue
        reachable.add(current)
        try:
            object_text = doc.xref_object(current)
        except Exception:
            continue
        pending.extend(
            int(ref)
            for ref in re.findall(r"(\d+)\s+\d+\s+R", object_text)
            if int(ref) not in reachable
        )

    luminosity_masks: List[Tuple[int, List[float], Optional[str]]] = []
    for xref in sorted(reachable):
        kind, value = doc.xref_get_key(xref, "S")
        if kind != "name" or value != "/Luminosity":
            continue

        group_kind, group_value = doc.xref_get_key(xref, "G")
        color_space = None
        if group_kind == "xref":
            group_xref = int(group_value.split()[0])
            group_dict_kind, group_dict = doc.xref_get_key(group_xref, "Group")
            if group_dict_kind == "dict":
                cs_match = re.search(
                    r"/CS\s*/(DeviceGray|DeviceRGB)\b",
                    group_dict,
                )
                if cs_match:
                    color_space = cs_match.group(1)

        bc_kind, bc_value = doc.xref_get_key(xref, "BC")
        if bc_kind == "null":
            component_count = {"DeviceGray": 1, "DeviceRGB": 3}.get(color_space)
            if component_count is None:
                warnings.append(
                    f"PDF page {page_number}: luminosity soft mask omits /BC and "
                    "uses an unsupported or unresolved colour space; its SVG "
                    "backdrop was left unchanged."
                )
                continue
            # PDF default backdrop colour is zero for each component.
            components = [0.0] * component_count
        elif bc_kind == "array":
            try:
                components = [
                    float(item)
                    for item in re.findall(
                        r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?",
                        bc_value,
                    )
                ]
            except (TypeError, ValueError):
                continue
            if not components or not all(0.0 <= item <= 1.0 for item in components):
                continue
        else:
            continue

        luminosity_masks.append((xref, components, color_space))

    # ExtGState objects commonly contain /SMask as an inline dictionary.
    # Ask MuPDF for that top-level value, then resolve its indirect /G Form
    # XObject and direct /BC array without scanning nested dictionaries.
    for xref in sorted(reachable):
        smask_kind, smask_value = doc.xref_get_key(xref, "SMask")
        if smask_kind != "dict" or not re.search(
            r"/S\s*/Luminosity\b", smask_value
        ):
            continue

        group_match = re.search(r"/G\s+(\d+)\s+\d+\s+R", smask_value)
        if not group_match:
            warnings.append(
                f"PDF page {page_number}: an inline luminosity soft mask has no "
                "resolvable /G Form XObject; SVG backdrops were left unchanged."
            )
            return svg_text
        group_xref = int(group_match.group(1))
        group_dict_kind, group_dict = doc.xref_get_key(group_xref, "Group")
        color_space = None
        if group_dict_kind == "dict":
            cs_match = re.search(
                r"/CS\s*/(DeviceGray|DeviceRGB)\b", group_dict
            )
            if cs_match:
                color_space = cs_match.group(1)

        bc_match = re.search(r"/BC\s*\[([^\]]*)\]", smask_value)
        if bc_match:
            try:
                components = [
                    float(item)
                    for item in re.findall(
                        r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?",
                        bc_match.group(1),
                    )
                ]
            except ValueError:
                components = []
        else:
            component_count = {"DeviceGray": 1, "DeviceRGB": 3}.get(color_space)
            components = [0.0] * component_count if component_count else []

        expected_components = {"DeviceGray": 1, "DeviceRGB": 3}.get(color_space)
        if (
            expected_components is None
            or len(components) != expected_components
            or not all(0.0 <= item <= 1.0 for item in components)
        ):
            warnings.append(
                f"PDF page {page_number}: an inline luminosity soft mask uses an "
                "unsupported or unresolved colour space or /BC value; SVG "
                "backdrops were left unchanged."
            )
            return svg_text
        luminosity_masks.append((xref, components, color_space))

    svg_masks = []
    for match in re.finditer(r"<mask\b[^>]*>", svg_text, flags=re.IGNORECASE):
        tag = match.group(0)
        if re.search(r'\bmask-type=["\']luminance["\']', tag, flags=re.IGNORECASE):
            id_match = re.search(r'\bid=["\']([^"\']+)["\']', tag, flags=re.IGNORECASE)
            if id_match:
                svg_masks.append(id_match.group(1))

    if not luminosity_masks or not svg_masks:
        return svg_text
    if len(luminosity_masks) != len(svg_masks):
        warnings.append(
            f"PDF page {page_number}: the number of PDF luminosity masks does not "
            "match the exported SVG masks; backdrop colours were left unchanged."
        )
        return svg_text

    backdrops = []
    for _, components, color_space in luminosity_masks:
        expected_components = {"DeviceGray": 1, "DeviceRGB": 3}.get(color_space)
        if expected_components is None or len(components) != expected_components:
            warnings.append(
                f"PDF page {page_number}: luminosity soft-mask /BC uses an unsupported "
                "or unresolved colour space; SVG backdrops were left unchanged."
            )
            return svg_text
        if color_space == "DeviceGray":
            rgb = [int(round(components[0] * 255))] * 3
        else:
            rgb = [int(round(value * 255)) for value in components]
        backdrops.append("#{0:02x}{1:02x}{2:02x}".format(*rgb))

    if len(set(backdrops)) != 1:
        warnings.append(
            f"PDF page {page_number}: multiple luminosity soft masks use different "
            "backdrop colours; their SVG backdrops were left unchanged because a "
            "reliable PDF-to-SVG mask mapping was not available."
        )
        return svg_text

    backdrop = backdrops[0]
    updated_svg = svg_text
    for mask_id in svg_masks:
        contents_id = f"{mask_id}_contents"
        contents_start = re.search(
            rf'<g\b[^>]*\bid=["\']{re.escape(contents_id)}["\'][^>]*>',
            updated_svg,
            flags=re.IGNORECASE,
        )
        if not contents_start:
            warnings.append(
                f"PDF page {page_number}: exported luminosity-mask contents could not "
                "be located; SVG backdrops were left unchanged."
            )
            return svg_text

        mask_start = re.search(
            rf'<mask\b[^>]*\bid=["\']{re.escape(mask_id)}["\'][^>]*>',
            updated_svg[contents_start.end():],
            flags=re.IGNORECASE,
        )
        if not mask_start:
            warnings.append(
                f"PDF page {page_number}: an exported luminosity-mask definition could "
                "not be located; SVG backdrops were left unchanged."
            )
            return svg_text
        contents_end = contents_start.end() + mask_start.start()
        contents = updated_svg[contents_start.end():contents_end]
        backdrop_rect = re.compile(
            r'(<rect\b[^>]*\bfill=["\'])white(["\'][^>]*/?>)',
            flags=re.IGNORECASE,
        )
        updated_contents, replacements = backdrop_rect.subn(
            rf'\g<1>{backdrop}\g<2>', contents, count=1
        )
        if replacements != 1:
            warnings.append(
                f"PDF page {page_number}: PyMuPDF's luminosity-mask backdrop rectangle "
                "was not found; SVG backdrops were left unchanged."
            )
            return svg_text

        updated_svg = (
            updated_svg[:contents_start.end()]
            + updated_contents
            + updated_svg[contents_end:]
        )

    return updated_svg


def image_to_svg(
    img_path: Path,
    svg_path: Path,
    mode: str = "flow",
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Convert any image directly into CorelDRAW-editable vector SVG (shapes + OCR text)."""
    import re
    options = options or ConversionOptions()
    frames = _load_image_frames(img_path)
    page_svgs: List[Tuple[float, float, str]] = []
    for frame in frames:
        px_w, px_h = max(1, frame.width), max(1, frame.height)
        scale = min(1.0, 842.0 / max(px_w, px_h))
        if max(px_w, px_h) < 400:
            scale = 595.0 / max(px_w, px_h)
        pw, ph = px_w * scale, px_h * scale
        svg_text = _raster_page_to_editable_svg(frame, pw, ph, mode=mode, options=options)
        page_svgs.append((pw, ph, svg_text))

    svg_path.parent.mkdir(parents=True, exist_ok=True)
    if len(page_svgs) == 1:
        svg_path.write_text(page_svgs[0][2], encoding="utf-8")
        return svg_path

    gap = 24.0
    max_w = max(w for w, _, _ in page_svgs)
    total_h = sum(h for _, h, _ in page_svgs) + gap * max(0, len(page_svgs) - 1)
    chunks = [
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{max_w:.2f}" height="{total_h:.2f}" viewBox="0 0 {max_w:.2f} {total_h:.2f}">'
    ]
    y_off = 0.0
    for w, h, raw_svg in page_svgs:
        cleaned = re.sub(r"<\?xml[^>]*\?>", "", raw_svg).strip()
        cleaned = re.sub(r"<svg\b", f'<svg x="0" y="{y_off:.2f}"', cleaned, count=1)
        chunks.append(cleaned)
        y_off += h + gap
    chunks.append("</svg>")
    svg_path.write_text("\n".join(chunks), encoding="utf-8")
    return svg_path


def pdf_to_cdr(
    pdf_path: Path,
    cdr_path: Path,
    mode: str = "exact",
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    warnings = warnings if warnings is not None else []
    options = options or ConversionOptions()
    if _is_com_progid_installed("CorelDRAW.Application"):
        # If PDF is scanned/image-only and flow/ocr mode, import editable vector SVG into CorelDRAW
        src_for_corel = pdf_path
        with tempfile.TemporaryDirectory(prefix="docmorph_cdr_vec_") as tmpdir:
            doc = fitz.open(str(pdf_path))
            try:
                is_scan_like = len(doc) > 0 and all(_is_image_dominated_page(p) for p in doc)
            finally:
                doc.close()

            if is_scan_like:
                svg_tmp = Path(tmpdir) / f"{pdf_path.stem}.svg"
                pdf_to_svg(pdf_path, svg_tmp, mode=mode, options=options, warnings=warnings)
                src_for_corel = svg_tmp

            coreldraw_convert(src_for_corel, cdr_path, "cdr")
            if cdr_path.exists() and cdr_path.stat().st_size > 0:
                return cdr_path
    raise RuntimeError(
        "Exporting native .CDR requires an active CorelDRAW installation on Windows. "
        "Tip: Export to .SVG (Vector) instead—CorelDRAW opens SVG files directly with editable vector paths, fonts, and colors."
    )


def pdf_to_svg(
    pdf_path: Path,
    svg_path: Path,
    mode: str = "exact",
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Export PDF pages as CorelDRAW/Illustrator-compatible editable vector SVG."""
    import re
    from app.utils.fonts import parse_page_range

    options = options or ConversionOptions()
    warnings = warnings if warnings is not None else []
    mode = (mode or "exact").lower()

    doc = fitz.open(str(pdf_path))
    try:
        indices = parse_page_range(options.page_range, len(doc))
        page_svgs: List[Tuple[float, float, str]] = []
        for idx in indices:
            page = doc[idx]
            pw, ph = float(page.rect.width), float(page.rect.height)
            # If page is a raster scan / JPEG image PDF, trace into 4-layer editable SVG shapes + OCR text
            if _is_image_dominated_page(page) and (mode in ("flow", "ocr", "exact") or options.auto_ocr):
                pix = page.get_pixmap(dpi=200, alpha=False)
                pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                svg_text = _raster_page_to_editable_svg(
                    pil_img, pw, ph, mode=mode, options=options
                )
            else:
                from app.converters.vector_tracer import normalize_svg_to_coreldraw_layers
                raw_svg = page.get_svg_image(text_as_path=False)
                raw_svg = _apply_pdf_luminosity_mask_backdrop(
                    doc, raw_svg, warnings, idx + 1, page.xref
                )
                svg_text = normalize_svg_to_coreldraw_layers(raw_svg)
            page_svgs.append((pw, ph, svg_text))
    finally:
        doc.close()

    svg_path.parent.mkdir(parents=True, exist_ok=True)
    if len(page_svgs) == 1:
        svg_path.write_text(page_svgs[0][2], encoding="utf-8")
        return svg_path

    # Stack multiple pages vertically inside distinct translated <g id="Page_N"> groups
    # (nested <svg y="..."> offsets are ignored by PyMuPDF and many SVG importers)
    gap = 24.0
    max_w = max(w for w, _, _ in page_svgs)
    total_h = sum(h for _, h, _ in page_svgs) + gap * max(0, len(page_svgs) - 1)
    chunks = [
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{max_w:.2f}" height="{total_h:.2f}" viewBox="0 0 {max_w:.2f} {total_h:.2f}">'
    ]
    _skip_ids = {"Page_Background", "Security_Pattern_And_Watermarks"}
    y_off = 0.0
    for p_num, (w, h, raw_svg) in enumerate(page_svgs, start=1):
        cleaned = re.sub(r"<\?xml[^>]*\?>", "", raw_svg).strip()
        # Extract inner body between root <svg ...> and closing </svg>
        m_open = re.search(r"<svg\b[^>]*>", cleaned, flags=re.IGNORECASE)
        close_idx = cleaned.rfind("</svg>")
        if m_open and close_idx > m_open.end():
            inner = cleaned[m_open.end() : close_idx].strip()
        else:
            inner = cleaned

        # Namespace internal defs/clip/font/image IDs per page so pages never collide
        prefix = f"p{p_num}_"
        page_ids = {
            m_id.group(1)
            for m_id in re.finditer(r'\bid="([^"]+)"', inner)
            if not m_id.group(1).startswith(("Layer_", "Page_", "Artwork_"))
            and m_id.group(1) not in _skip_ids
        }
        if page_ids:
            id_pat = "|".join(re.escape(i) for i in sorted(page_ids, key=len, reverse=True))
            inner = re.sub(rf'\bid="({id_pat})"', lambda m: f'id="{prefix}{m.group(1)}"', inner)
            inner = re.sub(rf'url\(#({id_pat})\)', lambda m: f'url(#{prefix}{m.group(1)})', inner)
            inner = re.sub(rf'((?:xlink:)?href="#)({id_pat})(")', lambda m: f'{m.group(1)}{prefix}{m.group(2)}{m.group(3)}', inner)

        chunks.append(
            f'<g id="Page_{p_num}" data-page="{p_num}" data-width="{w:.2f}" data-height="{h:.2f}" '
            f'transform="translate(0, {y_off:.2f})">\n{inner}\n</g>'
        )
        y_off += h + gap
    chunks.append("</svg>")
    svg_path.write_text("\n".join(chunks), encoding="utf-8")
    return svg_path


def svg_to_pdf(
    svg_path: Path,
    pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Render single or multi-page SVG vector graphics to 1:1 crisp PDF via PyMuPDF (~40ms/page)."""
    import html as html_lib
    from app.converters.open_in_export import _split_svg_page_fragments, _svg_to_multipage_pdf
    from app.utils.office import html_to_pdf_chrome

    options = options or ConversionOptions()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        frags = _split_svg_page_fragments(svg_path)
        if len(frags) > 1:
            _svg_to_multipage_pdf(svg_path, pdf_path, page_range=options.page_range)
            if pdf_path.exists() and pdf_path.stat().st_size > 0:
                return pdf_path
    except Exception:
        pass

    try:
        svg_doc = fitz.open(str(svg_path))
        try:
            pdf_bytes = svg_doc.convert_to_pdf()
            if pdf_bytes:
                pdf_path.write_bytes(pdf_bytes)
                if pdf_path.exists() and pdf_path.stat().st_size > 0:
                    return pdf_path
        finally:
            svg_doc.close()
    except Exception:
        pass

    svg_raw = svg_path.read_text(encoding="utf-8", errors="ignore")
    bg = "#FFFFFF"
    html_doc = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<title>{html_lib.escape(svg_path.stem)}</title>
<style>
@page {{ size: auto; margin: 10mm; background: {bg}; }}
html, body {{ margin: 0; padding: 0; background: {bg}; }}
svg {{ max-width: 100%; height: auto; display: block; }}
</style>
</head>
<body>{svg_raw}</body>
</html>"""
    with tempfile.TemporaryDirectory(prefix="docmorph_svg_") as tmpdir:
        tmp_html = Path(tmpdir) / f"{svg_path.stem}.html"
        tmp_html.write_text(html_doc, encoding="utf-8")
        html_to_pdf_chrome(tmp_html, pdf_path)
    return pdf_path
