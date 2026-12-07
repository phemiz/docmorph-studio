from __future__ import annotations
import re
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

import fitz
import numpy as np
from PIL import Image

from app.config import PREVIEWS_DIR
from app.converters.forward import convert_to_pdf
from app.converters.inspector import render_fallback_text_preview, render_pdf_previews, set_cached_bridge_pdf
from app.models import ConversionOptions


def render_converted_previews(
    converted_path: Path,
    preview_id: str,
    file_id: Optional[str] = None,
    dpi: int = 120,
) -> List[str]:
    """
    Render converted output document to PNG previews under PREVIEWS_DIR/{preview_id}/converted/.
    Uses fast eager rendering (first 8 pages) + full URL list so lazy requests render remaining pages
    on-demand. Multi-page SVGs are split per page fragment so pages never stack on page 1.
    """
    ext = converted_path.suffix.lower().lstrip(".")
    urls: List[str] = []

    if ext == "svg":
        from app.converters.open_in_export import render_svg_page_previews
        urls = render_svg_page_previews(converted_path, preview_id, kind="converted", dpi=dpi, eager_limit=8)
    elif ext == "pdf":
        urls = render_pdf_previews(converted_path, preview_id, kind="converted", dpi=dpi, eager_limit=8)
    else:
        with tempfile.TemporaryDirectory(prefix="docmorph_prev_") as tmpdir:
            tmp_pdf = Path(tmpdir) / f"{converted_path.stem}.pdf"
            try:
                opts = ConversionOptions(preserve_background=True, theme="paper")
                convert_to_pdf(converted_path, tmp_pdf, options=opts)
                if tmp_pdf.exists() and tmp_pdf.stat().st_size > 0:
                    cached = set_cached_bridge_pdf(f"job_{preview_id}", tmp_pdf, move=True) or tmp_pdf
                    urls = render_pdf_previews(cached, preview_id, kind="converted", dpi=dpi, eager_limit=8)
            except Exception:
                urls = []

        if not urls:
            try:
                raw_txt = converted_path.read_text(encoding="utf-8", errors="ignore")[:3000]
            except Exception:
                raw_txt = f"Converted file: {converted_path.name}"
            urls = render_fallback_text_preview(raw_txt, preview_id, kind="converted", title=converted_path.name)

    if file_id and file_id != preview_id:
        src_dir = PREVIEWS_DIR / preview_id / "converted"
        dst_dir = PREVIEWS_DIR / file_id / "converted"
        dst_dir.mkdir(parents=True, exist_ok=True)
        for old in dst_dir.glob("page_*.png"):
            old.unlink()
        for png in sorted(src_dir.glob("page_*.png")):
            shutil.copy2(str(png), str(dst_dir / png.name))

    return urls


def _extract_plain_text_for_score(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    try:
        if ext in ("pdf", "svg"):
            doc = fitz.open(str(path))
            try:
                return "\n".join(p.get_text("text") for p in doc)
            finally:
                doc.close()
        if ext == "docx":
            from docx import Document
            d = Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for tbl in d.tables:
                for row in tbl.rows:
                    parts.extend(c.text for c in row.cells)
            return "\n".join(parts)
        if ext in ("pptx", "ppsx", "potx", "pptm"):
            from pptx import Presentation
            prs = Presentation(str(path))
            parts = []
            for s in prs.slides:
                for sh in s.shapes:
                    if sh.has_text_frame:
                        parts.append(sh.text_frame.text)
            return "\n".join(parts)
        if ext in ("psd", "psb"):
            from psd_tools import PSDImage
            from app.converters.design_formats import _extract_psd_type_layers
            psd = PSDImage.open(str(path))
            items, _, _, _ = _extract_psd_type_layers(psd)
            return "\n".join(it["text"] for it in items)
        if ext in ("html", "htm"):
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="ignore"), "lxml")
            return soup.get_text(" ", strip=True)
        if ext == "rtf":
            from striprtf.striprtf import rtf_to_text
            return rtf_to_text(path.read_text(encoding="utf-8", errors="ignore"))
        if ext in ("odt",):
            from odf.opendocument import load
            from odf import teletype
            doc = load(str(path))
            return teletype.extractText(doc.text)
        # Never decode binary raster or proprietary design files as UTF-8 text
        from app.config import IMAGE_INPUT_FORMATS
        if ext in IMAGE_INPUT_FORMATS or ext in ("cdr", "cdt", "cmx", "doc", "ppt", "xls", "xlsx"):
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def _text_similarity_score(src_text: str, dst_text: str) -> Optional[float]:
    src_tokens = re.findall(r"\w+", src_text.lower())
    dst_tokens = re.findall(r"\w+", dst_text.lower())
    if not src_tokens or not dst_tokens:
        return None
    src_set = set(src_tokens)
    dst_set = set(dst_tokens)
    jaccard = len(src_set & dst_set) / max(1, len(src_set | dst_set))
    len_ratio = min(len(src_tokens), len(dst_tokens)) / max(1, max(len(src_tokens), len(dst_tokens)))
    return float(0.65 * jaccard + 0.35 * len_ratio)


def _page_visual_similarity(orig_png: Path, conv_png: Path) -> float:
    """Compute perceptual + structural + color visual similarity in [0.0, 1.0]."""
    img_a = Image.open(orig_png).convert("RGB").resize((400, 520), Image.Resampling.BILINEAR)
    img_b = Image.open(conv_png).convert("RGB").resize((400, 520), Image.Resampling.BILINEAR)

    arr_a = np.asarray(img_a, dtype=np.float32) / 255.0
    arr_b = np.asarray(img_b, dtype=np.float32) / 255.0

    # 1. Color & perceptual pixel similarity (mild 3x3 smoothing tolerates 1px font rasterizer / kerning differences)
    import cv2
    raw_mae = float(np.mean(np.abs(arr_a - arr_b)))
    blur_a = cv2.GaussianBlur(arr_a, (3, 3), 0.75)
    blur_b = cv2.GaussianBlur(arr_b, (3, 3), 0.75)
    perc_mae = float(np.mean(np.abs(blur_a - blur_b)))
    mae = 0.45 * raw_mae + 0.55 * perc_mae
    pixel_sim = max(0.0, 1.0 - mae * 2.2)

    # 2. Structural grid density correlation (16x16 blocks on luminance)
    lum_a = 0.299 * arr_a[:, :, 0] + 0.587 * arr_a[:, :, 1] + 0.114 * arr_a[:, :, 2]
    lum_b = 0.299 * arr_b[:, :, 0] + 0.587 * arr_b[:, :, 1] + 0.114 * arr_b[:, :, 2]

    # Downsample to 20x26 spatial energy grid (mean & ink density)
    grid_a = lum_a.reshape(20, 26, 20, 20).mean(axis=(1, 3)).flatten()
    grid_b = lum_b.reshape(20, 26, 20, 20).mean(axis=(1, 3)).flatten()

    norm_a = float(np.linalg.norm(grid_a))
    norm_b = float(np.linalg.norm(grid_b))
    if norm_a > 1e-6 and norm_b > 1e-6:
        cos_sim = float(np.dot(grid_a, grid_b) / (norm_a * norm_b))
    else:
        cos_sim = 1.0

    # 3. Mean color palette similarity (background & overall tint)
    mean_rgb_a = arr_a.mean(axis=(0, 1))
    mean_rgb_b = arr_b.mean(axis=(0, 1))
    palette_sim = max(0.0, 1.0 - float(np.linalg.norm(mean_rgb_a - mean_rgb_b)) * 1.4)

    combined = 0.40 * pixel_sim + 0.40 * cos_sim + 0.20 * palette_sim
    return max(0.0, min(1.0, combined))


def compute_visual_fidelity(
    original_path: Path,
    converted_path: Path,
    file_id: str,
    preview_id: str,
) -> float:
    """Compute a 0-100 Visual Fidelity Score combining rendered PNG similarity and text preservation."""
    orig_dir = PREVIEWS_DIR / file_id / "original"
    conv_dir = PREVIEWS_DIR / preview_id / "converted"

    def _page_sort_key(p: Path) -> int:
        m = re.search(r"(\d+)", p.stem)
        return int(m.group(1)) if m else 0

    orig_pages = sorted(orig_dir.glob("page_*.png"), key=_page_sort_key)
    conv_pages = sorted(conv_dir.glob("page_*.png"), key=_page_sort_key)

    visual_scores: List[float] = []
    n_compare = min(len(orig_pages), len(conv_pages), 5)
    for i in range(n_compare):
        try:
            visual_scores.append(_page_visual_similarity(orig_pages[i], conv_pages[i]))
        except Exception:
            continue

    visual_avg = float(np.mean(visual_scores)) if visual_scores else 0.75
    if orig_pages and conv_pages:
        page_count_penalty = min(len(orig_pages), len(conv_pages)) / max(len(orig_pages), len(conv_pages))
        visual_avg = visual_avg * (0.85 + 0.15 * page_count_penalty)

    src_text = _extract_plain_text_for_score(original_path)
    dst_text = _extract_plain_text_for_score(converted_path)
    text_sim = _text_similarity_score(src_text, dst_text)

    if text_sim is not None:
        final_score = (0.65 * visual_avg + 0.35 * text_sim) * 100.0
    else:
        final_score = visual_avg * 100.0

    return round(max(0.0, min(100.0, final_score)), 1)
