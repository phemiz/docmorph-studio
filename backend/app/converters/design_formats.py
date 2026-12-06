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
        installed, _ = is_font_installed("Arial")
        font_map["Arial"] = {
            "name": "Arial",
            "raw_names": {"Photoshop Composite"},
            "installed": installed,
            "suggested_fallback": "Arial",
            "styles": set(),
            "sizes_pt": {12.0},
        }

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
                rgba = fixed.convert("RGBA")
                white = Image.new("RGB", rgba.size, (255, 255, 255))
                white.paste(rgba, mask=rgba.split()[3])
                frames.append(white)
            else:
                frames.append(fixed.convert("RGB"))
    if not frames:
        raise RuntimeError(f"Could not decode image frames from {img_path.name}")
    return frames


def inspect_image(img_path: Path, file_id: str) -> Tuple[int, bool, DocumentFingerprint, List[str]]:
    """Inspect JPEG/PNG/WEBP/BMP/TIFF/GIF image, sample palette & background, and render previews."""
    frames = _load_image_frames(img_path)
    out_dir = PREVIEWS_DIR / file_id / "original"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("page_*.png"):
        old.unlink()

    previews: List[str] = []
    bg_colors: Counter = Counter()
    text_colors: Counter = Counter()

    for idx, frame in enumerate(frames):
        prev = frame.copy()
        if max(prev.size) > 1800:
            prev.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        prev.save(str(out_dir / f"page_{idx + 1}.png"))
        previews.append(f"/api/files/{file_id}/preview/original/{idx + 1}")

        edge_bg = _sample_image_edge_bg(frame)
        if edge_bg:
            bg_colors[edge_bg] += 1

        # Sample dominant foreground colors from quantized thumbnail
        thumb = frame.copy()
        thumb.thumbnail((120, 120), Image.Resampling.BILINEAR)
        arr = np.asarray(thumb, dtype=np.uint8).reshape(-1, 3)
        quant = (arr // 24) * 24 + 12
        vals, counts = np.unique(quant, axis=0, return_counts=True)
        order = np.argsort(-counts)
        for q_idx in order[:8]:
            hx = rgb_tuple_to_hex((int(vals[q_idx][0]), int(vals[q_idx][1]), int(vals[q_idx][2])))
            if hx != edge_bg and not is_near_white(hx, threshold=245):
                text_colors[hx] += int(counts[q_idx])

    installed, _ = is_font_installed("Arial")
    page_bg = bg_colors.most_common(1)[0][0] if bg_colors else None
    fp = DocumentFingerprint(
        fonts=[
            FontFingerprint(
                name="Arial",
                raw_names=["Raster Image (OCR / Vector Trace)"],
                installed=installed,
                suggested_fallback="Arial",
                styles=[],
                sizes_pt=[12.0],
            )
        ],
        text_colors=[c for c, _ in text_colors.most_common(8)] or ["#0F172A"],
        background_colors=[c for c, _ in bg_colors.most_common(8)],
        has_page_background=page_bg is not None,
        page_background_color=page_bg,
        has_images=True,
        has_tables=False,
    )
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
            from rapidocr_onnxruntime import RapidOCR
            ocr_engine = RapidOCR()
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
    mode: str = "exact",
    options: Optional[ConversionOptions] = None,
) -> str:
    """
    Convert a raster image or scanned PDF page into an editable CorelDRAW-compatible SVG:
    - <g id="Page_Background">: detected solid page background
    - <g id="Artwork_and_Graphics">: (exact/flow) high-res original borders/crests/watermarks with
      ONLY extracted horizontal text ink cleanly inpainted so visuals stay ~95%+ faithful
    - <g id="Vector_Shapes">: geometric borders/boxes/lines (exact/flow) or high-detail 20-color
      pure OpenCV vector <path> trace (ocr mode)
    - <g id="Editable_Text">: RapidOCR extracted horizontal <text> nodes with bold, color, and exact width
    """
    import base64
    import html as html_lib
    import math
    import cv2

    options = options or ConversionOptions()
    rgb_full = img.convert("RGB")
    # Work at <= 1500px for fast RapidOCR + clean inpainting (~2.5s instead of 18s on 3000px photos)
    if max(rgb_full.size) > 1500:
        rgb_img = rgb_full.copy()
        rgb_img.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
    else:
        rgb_img = rgb_full
    img_w, img_h = max(1, rgb_img.width), max(1, rgb_img.height)
    sx = page_w / img_w
    sy = page_h / img_h

    edge_bg = _sample_image_edge_bg(rgb_img) or "#FFFFFF"
    bg_rgb = tuple(int(edge_bg[i : i + 2], 16) for i in (1, 3, 5))

    # 1. Extract horizontal editable text lines via RapidOCR & build tight proportional ink mask
    arr_rgb = np.asarray(rgb_img, dtype=np.uint8)
    text_elements: List[str] = []
    text_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    max_bh = 12

    if options.auto_ocr or mode in ("ocr", "flow", "exact"):
        try:
            from rapidocr_onnxruntime import RapidOCR
            ocr = RapidOCR()
            res, _ = ocr(arr_rgb)
            if res:
                for item in res:
                    box, txt, conf = item
                    txt_clean = str(txt or "").strip()
                    if not txt_clean or float(conf) < 0.42:
                        continue

                    # Skip tilted/diagonal watermarks (e.g. rotated "SAMPLE ONLY") so they stay on artwork
                    dx = float(box[1][0]) - float(box[0][0])
                    dy = float(box[1][1]) - float(box[0][1])
                    angle_deg = abs(math.degrees(math.atan2(dy, dx)))
                    if angle_deg > 10.0:
                        continue

                    xs = [int(round(float(pt[0]))) for pt in box]
                    ys = [int(round(float(pt[1]))) for pt in box]
                    x0 = max(0, min(xs))
                    y0 = max(0, min(ys))
                    x1 = min(img_w - 1, max(xs))
                    y1 = min(img_h - 1, max(ys))
                    bw = x1 - x0
                    bh = y1 - y0
                    if bw < 4 or bh < 4:
                        continue
                    max_bh = max(max_bh, bh)

                    crop = arr_rgb[y0 : y1 + 1, x0 : x1 + 1]
                    ch, cw = crop.shape[:2]
                    border = np.vstack([crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]]).astype(np.int16)
                    local_bg = np.median(border, axis=0)
                    dists_2d = np.linalg.norm(crop.astype(np.int16) - local_bg, axis=2)

                    # Capture full stroke + 3D outline/shadow cleanly using proportional dilation
                    thresh = max(18.0, float(np.percentile(dists_2d, 58)))
                    ink_2d = (dists_2d > thresh).astype(np.uint8) * 255
                    if not np.any(ink_2d):
                        continue
                    k_px = max(3, min(11, int(round(bh * 0.16)) | 1))
                    ink_dilated = cv2.dilate(ink_2d, np.ones((k_px, k_px), np.uint8), iterations=1)
                    text_mask[y0 : y1 + 1, x0 : x1 + 1] = np.maximum(
                        text_mask[y0 : y1 + 1, x0 : x1 + 1], ink_dilated
                    )

                    ink_pixels = crop[dists_2d > max(26.0, float(np.percentile(dists_2d, 74)))]
                    if len(ink_pixels) > 0:
                        ink_med = np.median(ink_pixels, axis=0).astype(int)
                        ink_hex = rgb_tuple_to_hex((int(ink_med[0]), int(ink_med[1]), int(ink_med[2])))
                    else:
                        ink_hex = "#0F172A"

                    ink_ratio = float(np.count_nonzero(ink_2d)) / max(1, ch * cw)
                    box_h_pt = max(5.5, bh * sy)
                    font_size_pt = round(box_h_pt * 0.78, 2)
                    is_bold = ink_ratio >= 0.25 or (txt_clean.isupper() and box_h_pt >= 11.0)
                    avg_char_w = bw / max(1, len(txt_clean))
                    if avg_char_w < bh * 0.38:
                        font_fam = resolve_font_name("Arial Narrow", options.font_overrides)
                        font_stack = f"{html_lib.escape(font_fam)}, Arial Narrow, Arial, sans-serif"
                    else:
                        font_fam = resolve_font_name("Arial", options.font_overrides)
                        font_stack = f"{html_lib.escape(font_fam)}, Arial, sans-serif"

                    tx = round(x0 * sx, 2)
                    ty = round((y1 - bh * 0.16) * sy, 2)
                    weight_attr = ' font-weight="bold"' if is_bold else ""
                    opacity_attr = ' fill-opacity="0"' if mode == "exact" else ""
                    text_elements.append(
                        f'<text x="{tx}" y="{ty}" font-family="{font_stack}"{weight_attr} '
                        f'font-size="{font_size_pt}" fill="{ink_hex}"{opacity_attr}>{html_lib.escape(txt_clean)}</text>'
                    )
        except Exception:
            pass

    svg_parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{page_w:.2f}" height="{page_h:.2f}" viewBox="0 0 {page_w:.2f} {page_h:.2f}">',
    ]
    if options.preserve_background:
        svg_parts.append(
            f'  <g id="Page_Background"><rect x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" fill="{edge_bg}"/></g>'
        )

    if mode in ("exact", "flow"):
        if mode == "exact":
            # Keep 100% original crisp artwork untouched for exact visual fidelity + selectable text overlay
            art_img = rgb_full
        else:
            # Flow mode: cleanly remove horizontal text strokes so Editable_Text can be edited without ghosting
            art_img = rgb_img
            if text_elements and np.any(text_mask):
                bgr = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2BGR)
                inpaint_r = max(3, min(8, int(round(max_bh * 0.12))))
                cleaned_bgr = cv2.inpaint(bgr, text_mask, inpaint_r, cv2.INPAINT_TELEA)
                art_img = Image.fromarray(cv2.cvtColor(cleaned_bgr, cv2.COLOR_BGR2RGB))

        buf = io.BytesIO()
        art_img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        svg_parts.append(
            f'  <g id="Artwork_and_Graphics"><image x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" '
            f'xlink:href="data:image/png;base64,{b64}"/></g>'
        )

        # In flow mode, also extract crisp geometric vector lines/rectangles (boxes, signature rules)
        if mode == "flow":
            try:
                gray = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2GRAY)
                if np.any(text_mask):
                    gray[text_mask > 0] = 255
                edges = cv2.Canny(gray, 60, 160)
                lines = cv2.HoughLinesP(
                    edges,
                    1,
                    np.pi / 180,
                    threshold=80,
                    minLineLength=max(40, int(min(img_w, img_h) * 0.08)),
                    maxLineGap=6,
                )
                vec_lines: List[str] = []
                if lines is not None:
                    for ln in lines[:80]:
                        lx1, ly1, lx2, ly2 = [int(v) for v in ln[0]]
                        # Keep strictly horizontal or vertical geometric lines/boxes
                        if abs(ly2 - ly1) <= 2 or abs(lx2 - lx1) <= 2:
                            mx = max(0, min(img_w - 1, (lx1 + lx2) // 2))
                            my = max(0, min(img_h - 1, (ly1 + ly2) // 2))
                            px_c = arr_rgb[my, mx]
                            stroke_hex = rgb_tuple_to_hex((int(px_c[0]), int(px_c[1]), int(px_c[2])))
                            if not is_near_white(stroke_hex, threshold=230):
                                vec_lines.append(
                                    f'<line x1="{lx1 * sx:.2f}" y1="{ly1 * sy:.2f}" '
                                    f'x2="{lx2 * sx:.2f}" y2="{ly2 * sy:.2f}" '
                                    f'stroke="{stroke_hex}" stroke-width="0.9"/>'
                                )
                if vec_lines:
                    svg_parts.append('  <g id="Vector_Boxes_and_Lines">')
                    for vl in vec_lines:
                        svg_parts.append(f"    {vl}")
                    svg_parts.append("  </g>")
            except Exception:
                pass
    else:
        # Pure high-detail OpenCV bitmap-to-vector path tracing (ocr mode)
        bgr = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2BGR)
        if np.any(text_mask):
            bgr = cv2.inpaint(bgr, text_mask, 2, cv2.INPAINT_TELEA)

        trace_scale = min(1.0, 1100.0 / max(img_w, img_h))
        tw = max(16, int(round(img_w * trace_scale)))
        th = max(16, int(round(img_h * trace_scale)))
        small = cv2.resize(bgr, (tw, th), interpolation=cv2.INTER_AREA)
        small_rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)

        Z = small_rgb.reshape((-1, 3)).astype(np.float32)
        k = min(20, max(2, len(np.unique(Z // 24, axis=0))))
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 14, 1.2)
        _, labels, centers = cv2.kmeans(Z, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
        labels_2d = labels.reshape((th, tw))
        centers_u8 = np.clip(centers, 0, 255).astype(np.uint8)

        counts = np.bincount(labels.flatten(), minlength=k)
        cluster_order = np.argsort(-counts)

        vx = page_w / tw
        vy = page_h / th
        min_area = 4.0

        vector_paths: List[str] = []
        bg_arr = np.array(bg_rgb, dtype=np.int16)

        for cid in cluster_order:
            c_rgb = centers_u8[cid]
            if options.preserve_background and np.linalg.norm(c_rgb.astype(np.int16) - bg_arr) < 12.0:
                continue
            mask = (labels_2d == cid).astype(np.uint8) * 255
            contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
            if not contours or hierarchy is None:
                continue

            fill_hex = rgb_tuple_to_hex((int(c_rgb[0]), int(c_rgb[1]), int(c_rgb[2])))
            d_cmds: List[str] = []
            for cnt in contours:
                area = abs(cv2.contourArea(cnt))
                if area < min_area:
                    continue
                eps = max(0.45, 0.0025 * cv2.arcLength(cnt, True))
                approx = cv2.approxPolyDP(cnt, eps, True)
                if len(approx) < 3:
                    continue
                pts = approx.reshape(-1, 2)
                seg = [f"M {pts[0][0] * vx:.2f} {pts[0][1] * vy:.2f}"]
                for px, py in pts[1:]:
                    seg.append(f"L {px * vx:.2f} {py * vy:.2f}")
                seg.append("Z")
                d_cmds.append(" ".join(seg))

            if d_cmds:
                vector_paths.append(
                    f'<path fill="{fill_hex}" fill-rule="evenodd" d="{" ".join(d_cmds)}"/>'
                )

        if vector_paths:
            svg_parts.append('  <g id="Vector_Shapes">')
            for vp in vector_paths:
                svg_parts.append(f"    {vp}")
            svg_parts.append("  </g>")

    if text_elements:
        svg_parts.append('  <g id="Editable_Text">')
        for te in text_elements:
            svg_parts.append(f"    {te}")
        svg_parts.append("  </g>")

    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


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
    txt_len = len(page.get_text("text").strip())
    if txt_len < 25:
        return True
    try:
        drawings_count = len(page.get_drawings())
    except Exception:
        drawings_count = 0
    return (max_img_area / page_area) >= 0.70 and drawings_count < 4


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

            if is_scan_like and mode in ("flow", "ocr"):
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
            # If page is a raster scan / JPEG image PDF, trace into editable SVG shapes + OCR text
            if _is_image_dominated_page(page) and (mode in ("flow", "ocr") or options.auto_ocr):
                pix = page.get_pixmap(dpi=150, alpha=False)
                pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                svg_text = _raster_page_to_editable_svg(
                    pil_img, pw, ph, mode=mode, options=options
                )
            else:
                svg_text = page.get_svg_image(text_as_path=False)
            page_svgs.append((pw, ph, svg_text))
    finally:
        doc.close()

    svg_path.parent.mkdir(parents=True, exist_ok=True)
    if len(page_svgs) == 1:
        svg_path.write_text(page_svgs[0][2], encoding="utf-8")
        return svg_path

    # Stack multiple pages vertically inside one clean composite SVG document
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


def svg_to_pdf(
    svg_path: Path,
    pdf_path: Path,
    options: Optional[ConversionOptions] = None,
    warnings: Optional[List[str]] = None,
) -> Path:
    """Render SVG vector graphics to crisp PDF via PyMuPDF (~40ms), falling back to headless Chrome/Edge."""
    import html as html_lib
    from app.utils.office import html_to_pdf_chrome

    options = options or ConversionOptions()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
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
