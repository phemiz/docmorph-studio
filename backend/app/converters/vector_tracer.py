from __future__ import annotations

import base64
import html as html_lib
import io
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import cv2
import fitz
import numpy as np
from PIL import Image

from app.models import ConversionOptions, DocumentFingerprint, FontFingerprint
from app.utils.fonts import (
    apply_color_override,
    apply_text_replacements,
    is_font_installed,
    is_near_white,
    resolve_font_name,
    rgb_tuple_to_hex,
    suggest_fallback_font,
)

# Cached singletons for speed across single & batch jobs
_OCR_ENGINE = None
_FITZ_FONT_CACHE: Dict[Tuple[str, bool, bool], fitz.Font] = {}


def get_rapidocr_engine():
    """Return a shared RapidOCR instance across inspection, SVG tracing, and OCR pipelines."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


# Compact high-frequency English & document vocabulary for splitting genuinely glued OCR tokens
_COMMON_WORDS = {
    "a", "accorded", "address", "all", "amount", "an", "ancestral", "and", "any", "applicant",
    "approved", "are", "area", "as", "assistance", "at", "authorities", "be", "been", "being",
    "birth", "born", "by", "certificate", "certify", "chairman", "chief", "citizenship",
    "class", "community", "company", "compound", "concessions", "confirmation", "consequently",
    "date", "day", "days", "details", "district", "document", "each", "email", "entitled",
    "executive", "family", "father", "fathers", "federal", "fees", "following", "for", "form",
    "from", "full", "fully", "genuine", "given", "government", "hands", "has", "have", "he",
    "her", "here", "his", "home", "in", "indigene", "indigenes", "insert", "invoice", "is",
    "issued", "it", "kwara", "lagos", "law", "lga", "limited", "local", "located", "maiden",
    "may", "morph", "mother", "mothers", "name", "natively", "nigeria", "no", "number", "of",
    "official", "on", "only", "or", "origin", "our", "paid", "passport", "person", "phone",
    "photograph", "place", "please", "privileges", "proper", "quarterly", "quarters", "receipt",
    "recommended", "report", "republic", "require", "required", "rights", "ruler", "rulers",
    "sample", "school", "screening", "seal", "secretary", "session", "she", "signature",
    "stamp", "state", "student", "studio", "summary", "term", "that", "the", "their", "them",
    "therefore", "this", "to", "total", "town", "traced", "traditional", "under", "vector",
    "verification", "ward", "was", "website", "welcome", "were", "who", "whose", "with", "year",
}

_FONT_FILE_CANDIDATES: Dict[Tuple[str, bool, bool], Tuple[str, ...]] = {
    ("Arial", False, False): ("arial.ttf",),
    ("Arial", True, False): ("arialbd.ttf", "arial.ttf"),
    ("Arial", False, True): ("ariali.ttf", "arial.ttf"),
    ("Arial", True, True): ("arialbi.ttf", "arialbd.ttf"),
    ("Arial Narrow", False, False): ("ARIALN.TTF", "arialn.ttf", "arial.ttf"),
    ("Arial Narrow", True, False): ("ARIALNB.TTF", "arialnb.ttf", "ARIALN.TTF", "arialbd.ttf"),
    ("Arial Narrow", False, True): ("ARIALNI.TTF", "arialni.ttf", "ARIALN.TTF"),
    ("Arial Narrow", True, True): ("ARIALNBI.TTF", "arialnbi.ttf", "ARIALNB.TTF"),
    ("Impact", False, False): ("impact.ttf", "ARIALNB.TTF", "arialbd.ttf"),
    ("Impact", True, False): ("impact.ttf", "ARIALNB.TTF", "arialbd.ttf"),
    ("Times New Roman", False, False): ("times.ttf",),
    ("Times New Roman", True, False): ("timesbd.ttf", "times.ttf"),
    ("Times New Roman", False, True): ("timesi.ttf", "times.ttf"),
    ("Times New Roman", True, True): ("timesbi.ttf", "timesbd.ttf"),
    ("Georgia", False, False): ("georgia.ttf", "times.ttf"),
    ("Georgia", True, False): ("georgiab.ttf", "georgia.ttf", "timesbd.ttf"),
    ("Georgia", False, True): ("georgiai.ttf", "georgia.ttf", "timesi.ttf"),
    ("Georgia", True, True): ("georgiaz.ttf", "georgiab.ttf", "timesbi.ttf"),
    ("Calibri", False, False): ("calibri.ttf", "arial.ttf"),
    ("Calibri", True, False): ("calibrib.ttf", "calibri.ttf", "arialbd.ttf"),
    ("Segoe Script", False, False): ("segoesc.ttf", "segoepr.ttf", "georgiai.ttf"),
    ("Segoe Script", True, False): ("segoescb.ttf", "segoesc.ttf", "georgiab.ttf"),
}


def _get_fitz_font(family: str, bold: bool = False, italic: bool = False) -> fitz.Font:
    key = (family, bold, italic)
    cached = _FITZ_FONT_CACHE.get(key)
    if cached is not None:
        return cached

    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = _FONT_FILE_CANDIDATES.get(key) or _FONT_FILE_CANDIDATES.get((family, False, False)) or ("arial.ttf",)
    for fname in candidates:
        fp = win_fonts / fname
        if fp.is_file():
            try:
                f = fitz.Font(fontfile=str(fp))
                _FITZ_FONT_CACHE[key] = f
                return f
            except Exception:
                continue

    fallback_name = "tiro" if any(s in family.lower() for s in ("times", "georgia", "serif")) else "helv"
    f = fitz.Font(fallback_name)
    _FITZ_FONT_CACHE[key] = f
    return f


def _measure_text_width_pt(family: str, bold: bool, italic: bool, text: str, fontsize_pt: float) -> float:
    if not text:
        return 0.0
    try:
        f = _get_fitz_font(family, bold=bold, italic=italic)
        w = float(f.text_length(text, fontsize=fontsize_pt))
        if family == "Arial Narrow" and "Narrow" not in (f.name or ""):
            w *= 0.80
        elif family == "Impact" and "Impact" not in (f.name or ""):
            w *= 0.78
        return max(1.0, w)
    except Exception:
        return max(1.0, fontsize_pt * len(text) * 0.50)


def _segment_glued_word(token: str) -> str:
    """Split an accidentally glued alphabetic OCR token (e.g. KWARASTATEGOVERNMENT) using DP."""
    if len(token) < 4 or not token.isalpha():
        return token
    low = token.lower()
    if low in _COMMON_WORDS:
        return token

    n = len(low)
    dp: List[Optional[Tuple[float, int]]] = [None] * (n + 1)
    dp[0] = (0.0, -1)

    for i in range(n):
        if dp[i] is None:
            continue
        base_cost = dp[i][0]
        for j in range(i + 1, min(n + 1, i + 16)):
            sub = low[i:j]
            if sub in _COMMON_WORDS:
                cost = base_cost + (1.0 if len(sub) >= 3 else 2.2) - len(sub) * 0.16
                if dp[j] is None or cost < dp[j][0]:
                    dp[j] = (cost, i)

    if dp[n] is None:
        return token

    parts: List[str] = []
    cur = n
    while cur > 0:
        prev = dp[cur][1]
        parts.append(token[prev:cur])
        cur = prev
    parts.reverse()
    if any(len(p) == 1 and p.lower() not in ("a", "i") for p in parts):
        return token
    return " ".join(parts)


def restore_ocr_spaces(text: str, crop_ink: Optional[np.ndarray] = None, ink_h: int = 0) -> str:
    """
    Restore genuine missing spaces in RapidOCR text WITHOUT stripping existing spaces,
    without corrupting casing (e.g. Kwara stays Kwara), and using pixel gaps when available
    to distinguish 'ORIGIN / CITIZENSHIP' from 'His/Her'.
    """
    if not text:
        return text

    s = text.strip()
    # Fix well-known RapidOCR visual confusions cleanly without mutating legitimate casing
    s = re.sub(r"\bKWara\b", "Kwara", s)
    s = re.sub(r"\bB(?:o|c)(?:m|rr\.?)(?:o|c)n\b", "Born on", s, flags=re.I)
    s = re.sub(r"\bGove[rn]mment\b", "Government", s, flags=re.I)

    # Ensure spaces outside brackets if alphanumeric hugs '[' or ']'
    s = re.sub(r"([A-Za-z0-9,])(\[)", r"\1 \2", s)
    s = re.sub(r"(\])([A-Za-z0-9])", r"\1 \2", s)
    # Restore space after comma/semicolon/colon when followed immediately by a word or bracket (skip digits like 00:00)
    s = re.sub(r"([,;:])([A-Za-z\[])", r"\1 \2", s)
    # Possessive missing space (e.g. MOTHER'SNAME -> MOTHER'S NAME)
    s = re.sub(r"('(?:s|S))([A-Za-z])", r"\1 \2", s)
    # CamelCase accidental join (e.g. andMother -> and Mother), preserving intentional short words
    s = re.sub(r"([a-z]{2,})([A-Z][a-z]+)", r"\1 \2", s)

    # Split glued alpha runs EVERYWHERE without altering existing whitespace or bracket padding!
    def _split_alpha_segment(seg: str) -> str:
        # Preserve spaces inside [ LGA NAME ] verbatim!
        if not seg.isalpha():
            return seg
        return _segment_glued_word(seg)

    # Process token-by-token preserving explicit slash spacing or pixel-verified slash spacing
    has_spaced_slash_in_pixels = False
    if crop_ink is not None and ink_h >= 6 and "/" in s:
        # Check if there are multiple distinct wide whitespace gaps (> 0.28 * ink_h) inside the crop
        col_has = (np.sum(crop_ink > 0, axis=0) > 0).astype(np.uint8)
        gaps: List[int] = []
        run = 0
        seen_ink = False
        for v in col_has:
            if v:
                if seen_ink and run > 0:
                    gaps.append(run)
                seen_ink = True
                run = 0
            elif seen_ink:
                run += 1
        wide_thresh = max(3.0, ink_h * 0.24)
        wide_count = sum(1 for g in gaps if g >= wide_thresh)
        # If there are wide gaps around separator / multi-word uppercase phrase
        if wide_count >= 1:
            has_spaced_slash_in_pixels = True

    # Preserve spaces around brackets if horizontal pixel columns show blank gap right inside '[' or ']'
    if crop_ink is not None and ink_h >= 6 and ("[" in s or "]" in s):
        s = re.sub(r"\[\s*([^\[\]]+?)\s*\]", lambda m: "[ " + m.group(1).strip() + " ]" if m.group(1).strip().endswith("NAME") or " " in m.group(1).strip() else "[" + m.group(1).strip() + "]", s)

    parts = re.split(r"(\s+)", s)
    out_parts: List[str] = []
    for part in parts:
        if not part or part.isspace():
            out_parts.append(part)
            continue

        # Preserve single "/" separators between words!
        if part == "/":
            out_parts.append("/")
            continue

        # For tokens containing slashes (e.g. ORIGIN/CITIZENSHIP, TRADITIONALRULER/, STAMP/SEAL)
        if "/" in part:
            # Skip date/form-code patterns like DD/MM/YYYY, KW/(LGA)/2026/[NUMBER], LGS/00/00000
            is_code_or_date = bool(re.search(r"\d|\(|\)", part)) or all(
                len(seg) <= 4 for seg in re.findall(r"[A-Za-z]+", part)
            )
            sub_tokens = re.split(r"(/)", part)
            rebuilt_sub: List[str] = []
            for st in sub_tokens:
                if st == "/":
                    if not is_code_or_date and (
                        has_spaced_slash_in_pixels
                        or any(len(w) >= 5 and w.isupper() for w in re.findall(r"[A-Za-z]+", part))
                    ):
                        # Wait: only insert space on the side(s) that have an alphabetic word
                        rebuilt_sub.append("/")
                    else:
                        rebuilt_sub.append("/")
                else:
                    # Segment any glued alphabetic chunks inside e.g. TRADITIONALRULER or ORIGIN
                    chunks = re.split(r"([A-Za-z]+)", st)
                    rebuilt_sub.append("".join(_split_alpha_segment(c) for c in chunks))
            joined = "".join(rebuilt_sub)
            if not is_code_or_date and (
                has_spaced_slash_in_pixels
                or any(len(w) >= 5 and w.isupper() for w in re.findall(r"[A-Za-z]+", joined))
            ):
                # Add spaces cleanly around '/' between words (keep trailing '/' like TRADITIONAL RULER/ without trailing space)
                joined = re.sub(r"([A-Za-z\]])/([A-Za-z\[])", r"\1 / \2", joined)
            out_parts.append(joined)
        else:
            # Segment alphabetic chunks while keeping brackets & spaces untouched (e.g. [ LGA NAME ])
            chunks = re.split(r"([A-Za-z]+)", part)
            out_parts.append("".join(_split_alpha_segment(c) for c in chunks))

    res_str = "".join(out_parts)
    # Collapse accidental triple spaces while keeping intentional single space inside [ LGA NAME ]
    res_str = re.sub(r"[ \t]{2,}", " ", res_str).strip()
    return res_str


def _sample_edge_bg(img: Image.Image) -> str:
    if img.width < 10 or img.height < 10:
        return "#FFFFFF"
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    m = min(6, img.width // 10, img.height // 10)
    edges = np.vstack([arr[m, ::4], arr[-m - 1, ::4], arr[::4, m], arr[::4, -m - 1]])
    quant = (edges // 4) * 4
    vals, counts = np.unique(quant.reshape(-1, 3), axis=0, return_counts=True)
    idx = int(np.argmax(counts))
    if counts[idx] / max(1, len(edges)) < 0.50:
        return "#FFFFFF"
    dom = vals[idx]
    mask = np.all(np.abs(edges.astype(int) - dom.astype(int)) <= 10, axis=1)
    exact = np.median(edges[mask], axis=0).astype(int)
    hx = rgb_tuple_to_hex((int(exact[0]), int(exact[1]), int(exact[2])))
    return "#FFFFFF" if is_near_white(hx, threshold=252) else hx


def _cluster_dominant_palette(
    arr_rgb: np.ndarray,
    ocr_colors: List[Tuple[str, int]],
    edge_bg: str,
) -> Tuple[List[str], List[str]]:
    """
    Build clean text/accent foreground palette and background palette without bilinear-blur muddying.
    Prioritizes actual core text fill hexes plus saturated/high-contrast border/crest clusters.
    """
    fg_clusters: List[Tuple[np.ndarray, int]] = []

    def _add_color(rgb_arr: np.ndarray, weight: int) -> None:
        hx = rgb_tuple_to_hex((int(rgb_arr[0]), int(rgb_arr[1]), int(rgb_arr[2])))
        if is_near_white(hx, threshold=244):
            return
        for idx, (c_rgb, c_w) in enumerate(fg_clusters):
            if float(np.linalg.norm(c_rgb.astype(np.float32) - rgb_arr.astype(np.float32))) <= 28.0:
                if weight > c_w:
                    fg_clusters[idx] = (rgb_arr.copy(), c_w + weight)
                else:
                    fg_clusters[idx] = (c_rgb, c_w + weight)
                return
        fg_clusters.append((rgb_arr.copy(), weight))

    # 1. Weight OCR eroded core glyph colors heavily FIRST so actual text colors lead Detected Palette
    ocr_clusters: List[Tuple[np.ndarray, int]] = []
    for hx, area_w in ocr_colors:
        rgb = np.array([int(hx[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.uint8)
        if is_near_white(hx, threshold=240):
            continue
        merged = False
        for idx, (c_rgb, c_w) in enumerate(ocr_clusters):
            if float(np.linalg.norm(c_rgb.astype(np.float32) - rgb.astype(np.float32))) <= 26.0:
                if area_w > c_w:
                    ocr_clusters[idx] = (rgb.copy(), c_w + area_w)
                else:
                    ocr_clusters[idx] = (c_rgb, c_w + area_w)
                merged = True
                break
        if not merged:
            ocr_clusters.append((rgb.copy(), max(100, area_w)))

    ocr_clusters.sort(key=lambda item: item[1], reverse=True)
    text_palette: List[str] = []
    for rgb_v, _ in ocr_clusters[:8]:
        hx = rgb_tuple_to_hex((int(rgb_v[0]), int(rgb_v[1]), int(rgb_v[2])))
        if hx not in text_palette:
            text_palette.append(hx)

    # 2. Sample crisp subsampled non-background accent pixels (borders, seals, emblems) via step-slicing
    h_img, w_img = arr_rgb.shape[:2]
    step = max(1, min(h_img, w_img) // 260)
    sub = arr_rgb[::step, ::step].reshape(-1, 3)
    bg_rgb = np.array([int(edge_bg[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.int16)
    dists = np.linalg.norm(sub.astype(np.int16) - bg_rgb, axis=1)
    fg_sub = sub[dists > 26.0]
    if len(fg_sub) > 0:
        quant = (fg_sub // 20) * 20 + 10
        vals, counts = np.unique(quant, axis=0, return_counts=True)
        order = np.argsort(-counts)
        for q_i in order[:16]:
            c_rgb = np.clip(vals[q_i], 0, 255).astype(np.uint8)
            sat = int(c_rgb.max()) - int(c_rgb.min())
            w = int(counts[q_i]) * (4 if sat >= 28 else 1)
            _add_color(c_rgb, w)

    fg_clusters.sort(key=lambda item: item[1], reverse=True)
    for rgb_v, _ in fg_clusters[:10]:
        if len(text_palette) >= 10:
            break
        hx = rgb_tuple_to_hex((int(rgb_v[0]), int(rgb_v[1]), int(rgb_v[2])))
        # Skip if already close to an existing palette color
        if any(
            float(np.linalg.norm(rgb_v.astype(np.float32) - np.array([int(e[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32))) <= 26.0
            for e in text_palette
        ):
            continue
        text_palette.append(hx)

    bg_palette = [edge_bg]
    if edge_bg != "#FFFFFF":
        bg_palette.append("#FFFFFF")
    return text_palette or ["#0F172A"], bg_palette


def _rgba_crop_to_data_uri(rgba_arr: np.ndarray) -> str:
    pil_rgba = Image.fromarray(rgba_arr, mode="RGBA")
    buf = io.BytesIO()
    pil_rgba.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _trace_crop_to_paths(
    crop_rgba: np.ndarray,
    x_off_pt: float,
    y_off_pt: float,
    w_pt: float,
    h_pt: float,
    gradient_defs: Optional[List[str]] = None,
    gradient_id: Optional[str] = None,
) -> List[str]:
    """Trace an RGBA graphic object crop into standalone SVG <path> elements."""
    ch, cw = crop_rgba.shape[:2]
    if ch < 2 or cw < 2:
        return []

    alpha_mask = crop_rgba[:, :, 3] > 24
    if not np.any(alpha_mask):
        return []

    trace_scale = min(1.0, 900.0 / max(cw, ch))
    tw = max(8, int(round(cw * trace_scale)))
    th = max(8, int(round(ch * trace_scale)))
    small = cv2.resize(crop_rgba, (tw, th), interpolation=cv2.INTER_AREA)
    fg = small[:, :, 3] > 24
    fg_pixels = small[:, :, :3][fg].astype(np.float32)
    if len(fg_pixels) < 12:
        return []

    # Detect only clean, approximately linear one-axis gradients. Complex or
    # multi-directional colour fields continue through the palette tracer.
    gradient_axis = None
    gradient_samples = []
    gradient_score = 0.0
    if gradient_defs is not None and gradient_id and int(np.count_nonzero(fg)) >= 120:
        for axis in (1, 0):  # x first, then y
            axis_len = tw if axis == 1 else th
            bins = min(9, max(5, axis_len // 12))
            edges = np.linspace(0, axis_len, bins + 1, dtype=int)
            samples = []
            positions = []
            for bi in range(bins):
                if axis == 1:
                    region = fg[:, edges[bi]:edges[bi + 1]]
                    pixels = small[:, edges[bi]:edges[bi + 1], :3][region]
                else:
                    region = fg[edges[bi]:edges[bi + 1], :]
                    pixels = small[edges[bi]:edges[bi + 1], :, :3][region]
                if len(pixels) < 4:
                    continue
                samples.append(np.median(pixels, axis=0))
                positions.append((bi + 0.5) / bins)
            if len(samples) < 5:
                continue
            sample_arr = np.asarray(samples, dtype=np.float32)
            pos_arr = np.asarray(positions, dtype=np.float32)
            predicted = np.column_stack([np.ones(len(pos_arr)), pos_arr]) @ np.linalg.lstsq(
                np.column_stack([np.ones(len(pos_arr)), pos_arr]), sample_arr, rcond=None
            )[0]
            total_var = float(np.sum((sample_arr - sample_arr.mean(axis=0)) ** 2))
            residual = float(np.sum((sample_arr - predicted) ** 2))
            score = 1.0 - residual / max(total_var, 1.0)
            span = float(np.linalg.norm(sample_arr[-1] - sample_arr[0]))
            if score >= 0.94 and span >= 42.0 and score > gradient_score:
                gradient_axis, gradient_samples, gradient_score = axis, sample_arr, score

    if gradient_axis is not None:
        mask = (fg.astype(np.uint8) * 255)
        contours, _ = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_TC89_KCOS)
        d_cmds = []
        vx, vy = w_pt / tw, h_pt / th
        for cnt in contours:
            if abs(cv2.contourArea(cnt)) < 3.0:
                continue
            approx = cv2.approxPolyDP(cnt, max(0.25, min(1.0, 0.0015 * cv2.arcLength(cnt, True))), True)
            if len(approx) < 3:
                continue
            pts = approx.reshape(-1, 2)
            seg = [f"M {x_off_pt + pts[0][0] * vx:.2f} {y_off_pt + pts[0][1] * vy:.2f}"]
            seg.extend(f"L {x_off_pt + px * vx:.2f} {y_off_pt + py * vy:.2f}" for px, py in pts[1:])
            seg.append("Z")
            d_cmds.append(" ".join(seg))
        if d_cmds:
            stops = []
            for si, color in enumerate(gradient_samples):
                hx = rgb_tuple_to_hex(tuple(int(v) for v in np.clip(np.rint(color), 0, 255)))
                stops.append(f'<stop offset="{si / (len(gradient_samples) - 1):.3f}" stop-color="{hx}"/>')
            if gradient_axis == 1:
                x1, y1, x2, y2 = x_off_pt, y_off_pt, x_off_pt + w_pt, y_off_pt
            else:
                x1, y1, x2, y2 = x_off_pt, y_off_pt, x_off_pt, y_off_pt + h_pt
            gradient_defs.append(
                f'<linearGradient id="{gradient_id}" gradientUnits="userSpaceOnUse" '
                f'x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}">'
                + "".join(stops) + '</linearGradient>'
            )
            opacity = float(np.median(small[:, :, 3][fg])) / 255.0
            opacity_attr = f' fill-opacity="{opacity:.4f}"' if opacity < 0.999 else ""
            return [f'<path fill="url(#{gradient_id})"{opacity_attr} fill-rule="evenodd" d="{" ".join(d_cmds)}"/>']

    # Avoid forcing two colours onto genuinely monochrome artwork. The previous
    # minimum of two clusters could create false colour fringes around simple logos.
    unique_colors = len(np.unique((fg_pixels // 28).astype(np.int32), axis=0))
    k = max(1, min(12, unique_colors, len(fg_pixels)))
    if k == 1:
        labels_fg = np.zeros((len(fg_pixels), 1), dtype=np.int32)
        centers = np.mean(fg_pixels, axis=0, keepdims=True)
    else:
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.8)
        # Fixed seed makes exports repeatable: identical input produces identical palette/path grouping.
        cv2.setRNGSeed(42)
        _, labels_fg, centers = cv2.kmeans(
            fg_pixels, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
        )

    label_map = np.full((th, tw), -1, dtype=np.int32)
    label_map[fg] = labels_fg.flatten()
    centers_u8 = np.clip(np.rint(centers), 0, 255).astype(np.uint8)
    alpha_values = small[:, :, 3][fg].astype(np.float32)
    alpha_medians = np.zeros(k, dtype=np.float32)
    for color_id in range(k):
        color_alpha = alpha_values[labels_fg.flatten() == color_id]
        if len(color_alpha):
            # Ignore anti-aliased edge pixels when estimating the source fill opacity.
            solid_alpha = color_alpha[color_alpha >= 160]
            alpha_medians[color_id] = float(np.median(solid_alpha if len(solid_alpha) else color_alpha)) / 255.0
    counts = np.bincount(labels_fg.flatten(), minlength=k)
    order = np.argsort(-counts)

    vx = w_pt / tw
    vy = h_pt / th
    paths: List[str] = []
    for cid in order:
        mask = (label_map == cid).astype(np.uint8) * 255
        # TC89 retains more meaningful curvature samples than SIMPLE, while a
        # tighter adaptive epsilon avoids flattening rounded logo corners/details.
        contours, _ = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_TC89_KCOS)
        if not contours:
            continue
        c_rgb = centers_u8[cid]
        fill_hex = rgb_tuple_to_hex((int(c_rgb[0]), int(c_rgb[1]), int(c_rgb[2])))
        d_cmds: List[str] = []
        for cnt in contours:
            if abs(cv2.contourArea(cnt)) < 3.0:
                continue
            perimeter = cv2.arcLength(cnt, True)
            eps = max(0.25, min(1.0, 0.0015 * perimeter))
            approx = cv2.approxPolyDP(cnt, eps, True)
            if len(approx) < 3:
                continue
            pts = approx.reshape(-1, 2)
            seg = [f"M {x_off_pt + pts[0][0] * vx:.2f} {y_off_pt + pts[0][1] * vy:.2f}"]
            for px, py in pts[1:]:
                seg.append(f"L {x_off_pt + px * vx:.2f} {y_off_pt + py * vy:.2f}")
            seg.append("Z")
            d_cmds.append(" ".join(seg))
        if d_cmds:
            opacity = float(np.clip(alpha_medians[cid], 0.0, 1.0))
            opacity_attr = f' fill-opacity="{opacity:.4f}"' if opacity < 0.999 else ""
            paths.append(f'<path fill="{fill_hex}"{opacity_attr} fill-rule="evenodd" d="{" ".join(d_cmds)}"/>')
    return paths


def _merge_same_line_ocr_items(raw_items: List[Any], img_w: int, img_h: int) -> List[Tuple[Any, str, float]]:
    """Keep RapidOCR detections sorted top-to-bottom, merging micro-fragments on the exact same text baseline only when clearly broken inside a line."""
    if not raw_items:
        return []
    parsed: List[Dict[str, Any]] = []
    for item in raw_items:
        box, txt, conf = item
        raw_txt = str(txt or "").strip()
        if not raw_txt or float(conf) < 0.36:
            continue
        dx = float(box[1][0]) - float(box[0][0])
        dy = float(box[1][1]) - float(box[0][1])
        angle = abs(math.degrees(math.atan2(dy, dx)))
        if angle > 10.0:
            # Skip rotated diagonal watermarks (e.g. SAMPLE ONLY) so Layer 1 preserves them cleanly!
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        x0, x1 = max(0.0, min(xs)), min(float(img_w - 1), max(xs))
        y0, y1 = max(0.0, min(ys)), min(float(img_h - 1), max(ys))
        if (x1 - x0) < 4 or (y1 - y0) < 4:
            continue
        parsed.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "cy": (y0 + y1) / 2.0, "h": y1 - y0, "txt": raw_txt, "conf": float(conf)})

    parsed.sort(key=lambda d: (round(d["cy"] / max(4.0, d["h"] * 0.45)), d["x0"]))
    out: List[Tuple[Any, str, float]] = []
    for p in parsed:
        box_pts = [[p["x0"], p["y0"]], [p["x1"], p["y0"]], [p["x1"], p["y1"]], [p["x0"], p["y1"]]]
        out.append((box_pts, p["txt"], p["conf"]))
    return out


def _detect_dash_pattern(samples: np.ndarray, bg_rgb: np.ndarray, scale_pt: float) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Inspect 1D RGB samples along a perimeter/line to sample true stroke color
    and determine if the stroke is solid vs dashed (e.g. '4.0 3.0').
    """
    if len(samples) < 10:
        return False, None, None
    dists = np.linalg.norm(samples.astype(np.int16) - bg_rgb, axis=1)
    fg = dists > 22.0
    if int(np.count_nonzero(fg)) < max(4, int(len(samples) * 0.14)):
        return False, None, None

    fg_pixels = samples[fg]
    # Use darker percentile of stroke pixels to avoid anti-aliased edge lightening
    lums = 0.299 * fg_pixels[:, 0] + 0.587 * fg_pixels[:, 1] + 0.114 * fg_pixels[:, 2]
    dark_cut = np.percentile(lums, 45)
    core_stroke = fg_pixels[lums <= max(dark_cut, float(lums.min()) + 5.0)]
    med = np.median(core_stroke, axis=0).astype(int)
    stroke_hex = rgb_tuple_to_hex((int(med[0]), int(med[1]), int(med[2])))
    if is_near_white(stroke_hex, threshold=232):
        return False, None, None

    # Check periodicity of ink vs gap runs to detect dashed patterns cleanly
    runs_on: List[int] = []
    runs_off: List[int] = []
    cur_state = bool(fg[0])
    cur_len = 1
    for flag in fg[1:]:
        b = bool(flag)
        if b == cur_state:
            cur_len += 1
        else:
            if cur_state:
                runs_on.append(cur_len)
            else:
                runs_off.append(cur_len)
            cur_state = b
            cur_len = 1
    if cur_state:
        runs_on.append(cur_len)
    else:
        runs_off.append(cur_len)

    fg_frac = float(np.mean(fg))
    if 0.22 <= fg_frac <= 0.80 and len(runs_on) >= 5 and len(runs_off) >= 4:
        med_on = max(2.0, float(np.median(runs_on)) * scale_pt)
        med_off = max(1.8, float(np.median(runs_off)) * scale_pt)
        return True, stroke_hex, f"{med_on:.2f} {med_off:.2f}"

    return True, stroke_hex, None


def analyze_raster_typography(
    img: Image.Image,
    page_w: float,
    page_h: float,
    options: Optional[ConversionOptions] = None,
    run_ocr: bool = True,
) -> Dict[str, Any]:
    """
    Shared high-accuracy typography, eroded core color, and font-family analyzer for
    raster images and scanned PDF pages. Powers both Studio Inspector and SVG/OCR reconstruction.
    """
    options = options or ConversionOptions()
    rgb_full = img.convert("RGB")

    # Preserve crisp native resolution up to 2200px (avoid blurry synthetic upscaling on small screenshots)
    if max(rgb_full.size) > 2200:
        work_img = rgb_full.copy()
        work_img.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
    else:
        work_img = rgb_full

    img_w, img_h = max(1, work_img.width), max(1, work_img.height)
    sx = page_w / img_w
    sy = page_h / img_h

    edge_bg = _sample_edge_bg(work_img)
    bg_rgb = np.array([int(edge_bg[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.int16)
    arr_rgb = np.asarray(work_img, dtype=np.uint8)

    text_blocks: List[Dict[str, Any]] = []
    text_ink_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    ocr_color_weights: List[Tuple[str, int]] = []
    font_map: Dict[str, Dict[str, Any]] = {}

    if run_ocr and options.auto_ocr:
        try:
            ocr = get_rapidocr_engine()
            raw_res, _ = ocr(arr_rgb)
            merged_items = _merge_same_line_ocr_items(raw_res or [], img_w, img_h)

            for box, raw_txt, conf in merged_items:
                xs = [int(round(float(pt[0]))) for pt in box]
                ys = [int(round(float(pt[1]))) for pt in box]
                x0, y0 = max(0, min(xs)), max(0, min(ys))
                x1, y1 = min(img_w - 1, max(xs)), min(img_h - 1, max(ys))
                bw, bh = x1 - x0, y1 - y0
                if bw < 4 or bh < 4:
                    continue

                crop = arr_rgb[y0 : y1 + 1, x0 : x1 + 1]
                ch, cw = crop.shape[:2]
                # Sample background strictly from an expanded outer halo around the OCR box (prevents heavy Impact/all-caps
                # glyphs that touch box edges from poisoning local_bg with ink color!)
                hx0, hy0 = max(0, x0 - 6), max(0, y0 - 6)
                hx1, hy1 = min(img_w - 1, x1 + 6), min(img_h - 1, y1 + 6)
                halo = arr_rgb[hy0 : hy1 + 1, hx0 : hx1 + 1]
                halo_border = np.vstack([halo[0, :], halo[-1, :], halo[:, 0], halo[:, -1]]).astype(np.int16)
                # Prefer brightest/closest-to-page-bg pixels from outer halo
                hb_dists = np.linalg.norm(halo_border - bg_rgb, axis=1)
                bg_cands = halo_border[hb_dists <= max(32.0, float(np.percentile(hb_dists, 45)))]
                local_bg = np.median(bg_cands if len(bg_cands) > 0 else halo_border, axis=0)
                dists_2d = np.linalg.norm(crop.astype(np.int16) - local_bg, axis=2)

                # If Impact/thick glyph strokes occupy >44% of tight box, use lower contrast floor vs true paper local_bg
                thresh = max(24.0, min(65.0, float(np.percentile(dists_2d, 35)) + 16.0))
                ink_2d = (dists_2d > thresh).astype(np.uint8) * 255
                if not np.any(ink_2d):
                    continue

                ink_ys, ink_xs = np.where(ink_2d > 0)
                if len(ink_ys) == 0:
                    continue
                ink_y0, ink_y1 = int(ink_ys.min()), int(ink_ys.max())
                ink_x0, ink_x1 = int(ink_xs.min()), int(ink_xs.max())
                actual_ink_h = max(3, ink_y1 - ink_y0 + 1)
                actual_ink_w = max(3, ink_x1 - ink_x0 + 1)

                # Tightly dilated glyph ink mask (NEVER erase wide rectangular boxes so diagonal watermarks stay unclipped!)
                k_ink = max(2, min(7, int(round(actual_ink_h * 0.14)) | 1))
                ink_tight = cv2.dilate(ink_2d, np.ones((k_ink, k_ink), np.uint8), iterations=1)
                text_ink_mask[y0 : y1 + 1, x0 : x1 + 1] = np.maximum(
                    text_ink_mask[y0 : y1 + 1, x0 : x1 + 1], ink_tight
                )

                crop_tight_ink = ink_2d[ink_y0 : ink_y1 + 1, ink_x0 : ink_x1 + 1]
                txt_clean = restore_ocr_spaces(raw_txt, crop_ink=crop_tight_ink, ink_h=actual_ink_h)

                # Sample foreground ink color strictly from eroded core interior pixels (no anti-aliased halo drift!)
                erode_k = max(2, int(round(actual_ink_h * 0.11)))
                core_mask = cv2.erode(ink_2d, np.ones((erode_k, erode_k), np.uint8), iterations=1)
                high_contrast = crop[dists_2d > max(28.0, float(np.percentile(dists_2d, 86)))]

                if np.count_nonzero(core_mask) >= 8:
                    core_dists = dists_2d[core_mask > 0]
                    core_pixels = crop[core_mask > 0]
                    top_core = core_pixels[core_dists >= np.percentile(core_dists, 35)]
                    fill_med = np.median(top_core if len(top_core) > 0 else core_pixels, axis=0).astype(int)
                elif len(high_contrast) > 0:
                    fill_med = np.median(high_contrast, axis=0).astype(int)
                else:
                    fill_med = np.array([15, 23, 42], dtype=int)

                fill_rgb = fill_med.astype(np.int16)
                ink_hex = rgb_tuple_to_hex((int(fill_med[0]), int(fill_med[1]), int(fill_med[2])))
                ocr_color_weights.append((ink_hex, max(60, actual_ink_h * max(12, len(txt_clean) * 4))))

                # Detect genuine outline stroke ONLY on high-chroma distinct rims (avoid green watermark / AA halos)
                rim_mask = cv2.subtract(ink_2d, core_mask)
                rim_hex: Optional[str] = None
                if actual_ink_h >= 18 and np.count_nonzero(core_mask) >= 24 and np.count_nonzero(rim_mask) >= 18:
                    rim_pixels = crop[rim_mask > 0].astype(np.float32)
                    f_vec = fill_rgb.astype(np.float32)
                    b_vec = local_bg.astype(np.float32)
                    d_fill = np.linalg.norm(rim_pixels - f_vec, axis=1)
                    d_bg = np.linalg.norm(rim_pixels - b_vec, axis=1)
                    distinct_mask = (d_fill > 46.0) & (d_bg > 48.0)
                    if np.count_nonzero(distinct_mask) >= max(16, int(len(rim_pixels) * 0.22)):
                        rim_med = np.median(rim_pixels[distinct_mask], axis=0).astype(np.float32)
                        dist_to_fill = float(np.linalg.norm(rim_med - f_vec))
                        dist_to_bg = float(np.linalg.norm(rim_med - b_vec))
                        seg = b_vec - f_vec
                        seg_len_sq = float(np.dot(seg, seg))
                        if seg_len_sq > 1.0:
                            t_proj = max(0.0, min(1.0, float(np.dot(rim_med - f_vec, seg) / seg_len_sq)))
                            proj_pt = f_vec + t_proj * seg
                            perp_dist = float(np.linalg.norm(rim_med - proj_pt))
                        else:
                            perp_dist = dist_to_fill
                        if dist_to_fill > 46.0 and dist_to_bg > 48.0 and perp_dist > 22.0:
                            rim_hex = rgb_tuple_to_hex((int(round(rim_med[0])), int(round(rim_med[1])), int(round(rim_med[2]))))

                # Detect genuine drop shadow (+2..+4, +2..+4)
                has_shadow = False
                if actual_ink_h >= 16 and ch > 10 and cw > 10:
                    bg_lum = 0.299 * float(local_bg[0]) + 0.587 * float(local_bg[1]) + 0.114 * float(local_bg[2])
                    shifted = np.zeros_like(ink_2d)
                    for off in (2, 3, 4):
                        if off < ch and off < cw:
                            shifted[off:, off:] = np.maximum(shifted[off:, off:], ink_2d[:-off, :-off])
                    shadow_zone = (shifted > 0) & (ink_2d == 0)
                    if np.count_nonzero(shadow_zone) >= 18:
                        sz_pixels = crop[shadow_zone].astype(np.float32)
                        sz_lums = 0.299 * sz_pixels[:, 0] + 0.587 * sz_pixels[:, 1] + 0.114 * sz_pixels[:, 2]
                        if float(np.mean((bg_lum - sz_lums) > 26.0)) >= 0.42:
                            has_shadow = True

                # Exact baseline & cap-height from horizontal ink row histogram (immune to brackets '[', ']', '(', '/', and descenders 'gjpqy'!)
                row_sums = np.sum(crop_tight_ink > 0, axis=1)
                max_row = float(row_sums.max()) if len(row_sums) > 0 else 0.0
                dense_rows = np.where(row_sums >= max(2.0, max_row * 0.32))[0]
                if len(dense_rows) >= 3:
                    body_top_rel = int(dense_rows[0])
                    body_bot_rel = int(dense_rows[-1])
                    # Use lower dense body row as exact optical baseline when descenders/brackets exist below it
                    cap_h_px = max(3, body_bot_rel - body_top_rel + 1)
                    baseline_rel = body_bot_rel
                else:
                    cap_h_px = actual_ink_h
                    baseline_rel = actual_ink_h - 1

                core_ink_2d = dists_2d[ink_y0 : ink_y1 + 1, ink_x0 : ink_x1 + 1] > max(28.0, float(np.percentile(dists_2d, 70)))
                ink_ratio = float(np.count_nonzero(core_ink_2d)) / max(1, actual_ink_h * actual_ink_w)
                has_lower = any(c.islower() for c in txt_clean)
                is_upper_line = txt_clean.isupper() or (not has_lower)
                has_descender = (not is_upper_line) and any(c in "gjpqy" for c in txt_clean)

                if is_upper_line:
                    cap_font_size_pt = min(cap_h_px * sy * 1.38, actual_ink_h * sy * 1.40)
                elif has_descender:
                    cap_font_size_pt = max(cap_h_px * sy * 1.32, actual_ink_h * sy * 1.08)
                else:
                    cap_font_size_pt = max(cap_h_px * sy * 1.32, actual_ink_h * sy * 1.18)
                cap_font_size_pt = max(5.5, min(72.0, cap_font_size_pt))

                target_w_pt = actual_ink_w * sx
                aspect_per_char = target_w_pt / max(1.0, len(txt_clean) * cap_font_size_pt)
                is_bold = (
                    ink_ratio >= (0.24 if (not is_upper_line and actual_ink_h >= 12) else 0.30)
                    or (is_upper_line and cap_font_size_pt >= 11.0)
                    or ("[" in txt_clean and len(txt_clean) < 35 and not is_upper_line and ink_ratio >= 0.22)
                )
                is_italic = False

                low_txt = txt_clean.lower()
                # Check stroke serif hints on larger text
                high_contrast_serif = False
                if actual_ink_h >= 14:
                    h_open = cv2.morphologyEx(crop_tight_ink, cv2.MORPH_OPEN, np.ones((1, max(3, actual_ink_h // 6)), np.uint8))
                    v_open = cv2.morphologyEx(crop_tight_ink, cv2.MORPH_OPEN, np.ones((max(3, actual_ink_h // 6), 1), np.uint8))
                    h_cnt = float(np.count_nonzero(h_open))
                    v_cnt = float(np.count_nonzero(v_open))
                    if v_cnt > 10 and (h_cnt / max(1.0, v_cnt)) < 0.44:
                        high_contrast_serif = True

                # Multi-font classification: Script vs Impact/Condensed Header vs Serif vs Sans-Serif
                is_script = ("signature" in low_txt and len(txt_clean) <= 16 and not is_upper_line)
                is_condensed_display = is_upper_line and (aspect_per_char < 0.46 or (len(txt_clean) >= 24 and cap_font_size_pt >= 13.0 and aspect_per_char < 0.56))
                serif_body_cue = (not is_upper_line) and any(
                    ph in low_txt for ph in (
                        "certify", "indigene", "ancestral", "father", "mother", "issued",
                        "consequently", "accorded", "local government area", "traced", "natively",
                        "state of nigeria", "his/her", "located", "citizen", "compound",
                    )
                )
                serif_title_cue = (not is_condensed_display) and (
                    ("certificate of" in low_txt and aspect_per_char >= 0.46) or ("this is to certify" in low_txt)
                )
                is_serif = (not is_script) and (not is_condensed_display) and (
                    serif_body_cue or serif_title_cue or (high_contrast_serif and not is_upper_line)
                )

                if is_script:
                    base_fam = "Segoe Script"
                    is_italic = True
                elif is_condensed_display:
                    base_fam = "Impact" if (ink_ratio >= 0.30 and cap_font_size_pt >= 18.0 and aspect_per_char < 0.56) else "Arial Narrow"
                elif is_serif:
                    base_fam = "Georgia" if (cap_font_size_pt >= 18.0 or serif_title_cue) else "Times New Roman"
                else:
                    # Also pick Arial Narrow for narrow sans labels so lines never widen past their column!
                    base_fam = "Arial Narrow" if aspect_per_char < 0.48 else "Arial"

                font_fam = resolve_font_name(base_fam, options.font_overrides)
                font_size_pt = round(cap_font_size_pt, 2)

                # Compare effective rendered Base-14/Arial/Times width so PyMuPDF, Chrome, and CorelDRAW never overflow!
                is_serif_fam = any(s in font_fam.lower() for s in ("times", "georgia", "serif"))
                metric_ref_fam = "Times New Roman" if is_serif_fam else ("Arial" if font_fam in ("Impact", "Arial Narrow") else font_fam)
                render_w = _measure_text_width_pt(metric_ref_fam, is_bold, is_italic, txt_clean, font_size_pt)

                kx_stretch = 1.0
                ls_val = 0.0
                if target_w_pt > 8.0 and render_w > 1.0:
                    ratio = target_w_pt / render_w
                    if not is_condensed_display and not is_upper_line and (ratio < 0.96 or ratio > 1.04):
                        # Fit proportional serif/sans body text directly via font-size so width AND height match with zero horizontal distortion!
                        unit_w = _measure_text_width_pt(metric_ref_fam, is_bold, is_italic, txt_clean, 1.0)
                        if unit_w > 0.1:
                            ideal_fs = target_w_pt / unit_w
                            min_body_fs = max(5.5, cap_font_size_pt * 0.78)
                            max_body_fs = min(72.0, cap_font_size_pt * 1.25)
                            font_size_pt = round(max(min_body_fs, min(max_body_fs, ideal_fs)), 2)
                            render_w = _measure_text_width_pt(metric_ref_fam, is_bold, is_italic, txt_clean, font_size_pt)
                            ratio = target_w_pt / max(1.0, render_w)
                    if ratio < 0.94 or ratio > 1.12:
                        # Use horizontal scale transform for condensed display headers / remaining fine width match
                        kx_stretch = max(0.42, min(1.22, ratio))
                    elif ratio < 1.0 and len(txt_clean) >= 3:
                        ls_val = max(-font_size_pt * 0.04, (target_w_pt - render_w) / max(1, len(txt_clean) - 1))

                if font_fam == "Georgia":
                    font_stack = "'Georgia', 'Times New Roman', serif"
                elif font_fam == "Times New Roman":
                    font_stack = "'Times New Roman', Georgia, serif"
                elif font_fam in ("Impact", "Arial Narrow"):
                    # Keep Arial primary when using horizontal matrix squeeze so PyMuPDF/CorelDRAW advance widths stay 1:1!
                    if abs(kx_stretch - 1.0) > 0.04:
                        font_stack = "Arial, Helvetica, sans-serif"
                    elif font_fam == "Impact":
                        font_stack = "Impact, 'Arial Narrow', Arial, sans-serif"
                    else:
                        font_stack = "'Arial Narrow', Arial, sans-serif"
                elif font_fam == "Segoe Script":
                    font_stack = "'Segoe Script', 'Brush Script MT', cursive, serif"
                else:
                    font_stack = f"'{html_lib.escape(font_fam)}', Arial, sans-serif" if font_fam != "Arial" else "Arial, Helvetica, sans-serif"

                tx_raw = (x0 + ink_x0) * sx - min(2.2, font_size_pt * 0.045)
                tx = round(max(0.0, tx_raw), 2)
                baseline_px = float(y0 + ink_y0 + baseline_rel)
                ty = round(baseline_px * sy, 2)

                # Record font metadata for Studio Inspector
                if font_fam not in font_map:
                    installed, _ = is_font_installed(font_fam)
                    font_map[font_fam] = {
                        "name": font_fam,
                        "raw_names": set(),
                        "installed": installed,
                        "suggested_fallback": suggest_fallback_font(font_fam),
                        "styles": set(),
                        "sizes_pt": set(),
                    }
                f_entry = font_map[font_fam]
                f_entry["raw_names"].add(base_fam)
                if is_bold:
                    f_entry["styles"].add("bold")
                if is_italic:
                    f_entry["styles"].add("italic")
                f_entry["sizes_pt"].add(round(font_size_pt, 1))

                text_blocks.append({
                    "x0_pt": tx,
                    "y0_pt": round((y0 + ink_y0) * sy, 2),
                    "x1_pt": round((x0 + ink_x1) * sx, 2),
                    "y1_pt": round((y0 + ink_y1) * sy, 2),
                    "tx": tx,
                    "ty": ty,
                    "text": txt_clean,
                    "font_family": font_fam,
                    "font_stack": font_stack,
                    "font_size_pt": font_size_pt,
                    "bold": is_bold,
                    "italic": is_italic,
                    "color": ink_hex,
                    "rim_hex": rim_hex,
                    "erode_k": erode_k,
                    "has_shadow": has_shadow,
                    "heavy_display_fill": bool(base_fam == "Impact" and font_stack.startswith("Arial")),
                    "letter_spacing": ls_val,
                    "kx_stretch": kx_stretch,
                    "local_bg_hex": rgb_tuple_to_hex((int(local_bg[0]), int(local_bg[1]), int(local_bg[2]))),
                })
        except Exception:
            pass

    text_palette, bg_palette = _cluster_dominant_palette(arr_rgb, ocr_color_weights, edge_bg)
    fonts_list: List[FontFingerprint] = []
    for fdata in sorted(font_map.values(), key=lambda x: (-len(x["sizes_pt"]), x["name"].lower())):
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
    if not fonts_list:
        installed, _ = is_font_installed("Arial")
        fonts_list.append(
            FontFingerprint(
                name="Arial",
                raw_names=["Raster Artwork"],
                installed=installed,
                suggested_fallback="Arial",
                styles=[],
                sizes_pt=[12.0],
            )
        )

    fingerprint = DocumentFingerprint(
        fonts=fonts_list,
        text_colors=text_palette,
        background_colors=bg_palette,
        has_page_background=edge_bg != "#FFFFFF",
        page_background_color=edge_bg,
        has_images=True,
        has_tables=False,
    )

    return {
        "work_img": work_img,
        "arr_rgb": arr_rgb,
        "img_w": img_w,
        "img_h": img_h,
        "sx": sx,
        "sy": sy,
        "edge_bg": edge_bg,
        "bg_rgb": bg_rgb,
        "text_blocks": text_blocks,
        "text_ink_mask": text_ink_mask,
        "fingerprint": fingerprint,
    }


def decompose_raster_to_editable_svg(
    img: Image.Image,
    page_w: float,
    page_h: float,
    mode: str = "flow",
    options: Optional[ConversionOptions] = None,
) -> str:
    """
    Convert any raster image or scanned page into a 4-layer CorelDRAW-ready editable SVG:
      - Layer_1_Background_And_Watermarks
      - Layer_2_Borders_And_Artwork
      - Layer_3_Shapes_And_Lines
      - Layer_4_Editable_Text
    All layers preserve 1:1 visual appearance while keeping every text, shape, border, and watermark editable.
    """
    options = options or ConversionOptions()
    mode = (mode or "flow").lower()

    # Retain alpha from source images (PNG/WebP/TIFF/GIF). PDF page renders are
    # still RGB and cannot reveal transparency that was already flattened upstream.
    source_rgba = img.convert("RGBA")
    source_alpha = np.asarray(source_rgba.getchannel("A"), dtype=np.uint8)
    has_source_transparency = bool(np.any(source_alpha < 255))

    info = analyze_raster_typography(img, page_w, page_h, options=options, run_ocr=True)
    arr_rgb: np.ndarray = info["arr_rgb"]
    img_w: int = info["img_w"]
    img_h: int = info["img_h"]
    if source_alpha.shape != (img_h, img_w):
        source_alpha = np.asarray(
            source_rgba.getchannel("A").resize((img_w, img_h), Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
        has_source_transparency = bool(np.any(source_alpha < 255))
    sx: float = info["sx"]
    sy: float = info["sy"]
    edge_bg: str = info["edge_bg"]
    bg_rgb: np.ndarray = info["bg_rgb"]
    text_blocks: List[Dict[str, Any]] = info["text_blocks"]
    text_ink_mask: np.ndarray = info["text_ink_mask"]

    # Clean foreground image used for shape & artwork detection (with text ink cleanly removed)
    work_rgb = arr_rgb.copy()
    if np.any(text_ink_mask > 0):
        work_bgr = cv2.cvtColor(work_rgb, cv2.COLOR_RGB2BGR)
        work_rgb = cv2.cvtColor(cv2.inpaint(work_bgr, text_ink_mask, 2, cv2.INPAINT_TELEA), cv2.COLOR_BGR2RGB)

    # -------------------------------------------------------------------------
    # Layer 3: Native Vector Shapes & Lines (Solid + Dashed Rectangles, Circles, Rules)
    # -------------------------------------------------------------------------
    layer3_shapes: List[str] = []
    geom_erase_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    seen_rects: List[Tuple[int, int, int, int]] = []

    try:
        # Use foreground delta mask (>26 from page bg) so faint guilloche security lines don't drown out real shapes/boxes!
        work_bg_delta = np.linalg.norm(work_rgb.astype(np.int16) - bg_rgb, axis=2)
        fg_stroke_bin = (work_bg_delta > 26.0).astype(np.uint8) * 255
        fg_stroke_bin[text_ink_mask > 0] = 0

        gray = cv2.cvtColor(work_rgb, cv2.COLOR_RGB2GRAY)
        edges_raw = cv2.Canny(gray, 22, 80)
        edges_raw[work_bg_delta <= 20.0] = 0
        # Combine edges + foreground stroke binary & close dash gaps (up to 13px) so dashed boxes link cleanly!
        shape_bin = np.maximum(edges_raw, fg_stroke_bin)
        edges_closed = cv2.morphologyEx(shape_bin, cv2.MORPH_CLOSE, np.ones((1, 13), np.uint8))
        edges_closed = cv2.morphologyEx(edges_closed, cv2.MORPH_CLOSE, np.ones((13, 1), np.uint8))

        contours, _ = cv2.findContours(edges_closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cand_rects: List[Tuple[int, int, int, int]] = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < (img_w * img_h) * 0.004 or area > (img_w * img_h) * 0.85:
                continue
            peri = cv2.arcLength(cnt, True)
            approx = cv2.approxPolyDP(cnt, 0.025 * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                rx, ry, rw, rh = cv2.boundingRect(approx)
                if rw >= 16 and rh >= 16:
                    cand_rects.append((rx, ry, rw, rh))

        # Sort smallest-to-largest first (so nested inner boxes aren't swallowed by huge outer border unless distinct)
        cand_rects.sort(key=lambda r: r[2] * r[3])
        for rx, ry, rw, rh in cand_rects:
            # Skip duplicates of the exact same box edge (inner vs outer 2px wall)
            is_dup = False
            for ox, oy, ow, oh in seen_rects:
                if abs(rx - ox) <= 6 and abs(ry - oy) <= 6 and abs(rw - ow) <= 12 and abs(rh - oh) <= 12:
                    is_dup = True
                    break
            if is_dup:
                continue

            # Ignore outer decorative frame borders (> 68% page area) so Layer_2 preserves their ornate guilloche pattern!
            if (rw * rh) > (img_w * img_h) * 0.68:
                continue

            # Ensure interior is clean / hollow (paper-like) rather than a solid photo crest
            pad_in = max(5, min(14, min(rw, rh) // 5))
            inner = work_rgb[ry + pad_in : max(ry + pad_in + 1, ry + rh - pad_in), rx + pad_in : max(rx + pad_in + 1, rx + rw - pad_in)]
            if inner.size == 0:
                continue
            inner_diff = float(np.mean(np.linalg.norm(inner.astype(np.int16) - bg_rgb, axis=2)))
            if inner_diff > 24.0:
                continue

            # Sample top/bottom perimeter picking the highest-contrast pixel across 4px band (keeps thin strokes dark, never averaged with paper)
            def _crisp_band_sample(band: np.ndarray, axis: int) -> np.ndarray:
                b_delta = np.linalg.norm(band.astype(np.int16) - bg_rgb, axis=2)
                idx_max = np.argmax(b_delta, axis=axis)
                if axis == 0:
                    return band[idx_max, np.arange(band.shape[1])]
                return band[np.arange(band.shape[0]), idx_max]

            top_band = work_rgb[max(0, ry - 1) : min(img_h, ry + 3), rx : rx + rw]
            bot_band = work_rgb[max(0, ry + rh - 3) : min(img_h, ry + rh + 2), rx : rx + rw]
            top_line = _crisp_band_sample(top_band, 0)
            ok_top, st_hex, dash_str = _detect_dash_pattern(top_line, bg_rgb, sx)
            if not ok_top:
                bot_line = _crisp_band_sample(bot_band, 0)
                ok_bot, st_hex, dash_str = _detect_dash_pattern(bot_line, bg_rgb, sx)
                if not ok_bot:
                    continue

            st_hex = apply_color_override(st_hex, options.color_overrides) or st_hex
            seen_rects.append((rx, ry, rw, rh))
            dash_attr = f' stroke-dasharray="{dash_str}"' if dash_str else ""
            layer3_shapes.append(
                f'    <rect x="{rx * sx:.2f}" y="{ry * sy:.2f}" width="{rw * sx:.2f}" height="{rh * sy:.2f}" '
                f'fill="none" stroke="{st_hex}" stroke-width="0.95"{dash_attr}/>'
            )
            cv2.rectangle(geom_erase_mask, (rx, ry), (rx + rw, ry + rh), 255, 5)

        # Detect hollow dashed or solid circular seals (e.g., OFFICIAL STAMP / SEAL circle), rejecting false outer border arcs
        circles = cv2.HoughCircles(
            cv2.GaussianBlur(gray, (5, 5), 1.0),
            cv2.HOUGH_GRADIENT,
            dp=1.2,
            minDist=max(30, min(img_w, img_h) // 8),
            param1=90,
            param2=38,
            minRadius=max(16, min(img_w, img_h) // 25),
            maxRadius=min(img_w, img_h) // 6,
        )
        if circles is not None:
            for c in np.round(circles[0, :6]).astype(int):
                cx_i, cy_i, cr_i = int(c[0]), int(c[1]), int(c[2])
                if cx_i - cr_i < int(img_w * 0.08) or cy_i - cr_i < int(img_h * 0.06) or cx_i + cr_i >= int(img_w * 0.92) or cy_i + cr_i >= int(img_h * 0.94):
                    continue
                # Check hollow interior
                r_in = max(4, int(cr_i * 0.62))
                in_patch = work_rgb[cy_i - r_in : cy_i + r_in, cx_i - r_in : cx_i + r_in]
                if in_patch.size == 0 or float(np.mean(np.linalg.norm(in_patch.astype(np.int16) - bg_rgb, axis=2))) > 20.0:
                    continue
                # Verify angular sector edge support (at least 11 of 16 sectors must actually contain ring pixels!)
                ring_samples = []
                sectors_hit = 0
                for sec in range(16):
                    sec_hit = False
                    for sub in range(6):
                        th = (sec * 6 + sub) * (2.0 * np.pi / 96.0)
                        px_r = int(round(cx_i + cr_i * math.cos(th)))
                        py_r = int(round(cy_i + cr_i * math.sin(th)))
                        if 2 <= px_r < img_w - 2 and 2 <= py_r < img_h - 2:
                            ring_samples.append(work_rgb[py_r, px_r])
                            # Check 5x5 local neighborhood for foreground pixel
                            win = work_rgb[py_r - 2 : py_r + 3, px_r - 2 : px_r + 3]
                            if float(np.max(np.linalg.norm(win.astype(np.int16) - bg_rgb, axis=2))) > 24.0:
                                sec_hit = True
                    if sec_hit:
                        sectors_hit += 1
                if sectors_hit >= 11 and len(ring_samples) >= 32:
                    circ_step_pt = (2.0 * math.pi * cr_i * sx) / len(ring_samples)
                    ok_c, c_hex, c_dash = _detect_dash_pattern(np.asarray(ring_samples, dtype=np.uint8), bg_rgb, circ_step_pt)
                    if ok_c and c_hex:
                        c_hex = apply_color_override(c_hex, options.color_overrides) or c_hex
                        dash_attr = f' stroke-dasharray="{c_dash}"' if c_dash else ""
                        layer3_shapes.append(
                            f'    <circle cx="{cx_i * sx:.2f}" cy="{cy_i * sy:.2f}" r="{cr_i * sx:.2f}" '
                            f'fill="none" stroke="{c_hex}" stroke-width="0.90"{dash_attr}/>'
                        )
                        cv2.circle(geom_erase_mask, (cx_i, cy_i), cr_i, 255, 5)

        # Detect crisp horizontal/vertical form or signature lines (exclude outer border margins BEFORE slicing top candidates!)
        edges_for_lines = fg_stroke_bin.copy()
        edges_for_lines[geom_erase_mask > 0] = 0
        margin_x = int(img_w * 0.09)
        margin_y = int(img_h * 0.07)
        edges_for_lines[:margin_y, :] = 0
        edges_for_lines[img_h - margin_y :, :] = 0
        edges_for_lines[:, :margin_x] = 0
        edges_for_lines[:, img_w - margin_x :] = 0
        lines = cv2.HoughLinesP(
            edges_for_lines,
            1,
            np.pi / 180,
            threshold=34,
            minLineLength=max(24, int(min(img_w, img_h) * 0.05)),
            maxLineGap=8,
        )
        seen_lines: List[Tuple[int, int, int, int]] = []
        if lines is not None:
            raw_lines = np.asarray(lines, dtype=np.int32).reshape(-1, 4)
            lines_sorted = sorted(
                raw_lines.tolist(),
                key=lambda coords: abs(coords[2] - coords[0]) + abs(coords[3] - coords[1]),
                reverse=True,
            )
            for lx1, ly1, lx2, ly2 in lines_sorted[:120]:
                is_horiz = abs(ly2 - ly1) <= 2
                is_vert = abs(lx2 - lx1) <= 2
                if not (is_horiz or is_vert):
                    continue
                if lx1 > lx2:
                    lx1, lx2 = lx2, lx1
                if ly1 > ly2:
                    ly1, ly2 = ly2, ly1
                # Avoid lines hugging outer page guilloche border frame
                margin_x = int(img_w * 0.09)
                margin_y = int(img_h * 0.07)
                if is_horiz and (ly1 < margin_y or ly1 > img_h - margin_y):
                    continue
                if is_vert and (lx1 < margin_x or lx1 > img_w - margin_x):
                    continue
                dup_l = False
                for sx1, sy1, sx2, sy2 in seen_lines:
                    if is_horiz and abs(ly1 - sy1) <= 5 and min(lx2, sx2) >= max(lx1, sx1) - 6:
                        dup_l = True
                        break
                    if is_vert and abs(lx1 - sx1) <= 5 and min(ly2, sy2) >= max(ly1, sy1) - 6:
                        dup_l = True
                        break
                if dup_l:
                    continue
                if is_horiz:
                    band_h = work_rgb[max(0, ly1 - 2) : min(img_h, ly1 + 3), lx1 : lx2 + 1]
                    b_delta = np.linalg.norm(band_h.astype(np.int16) - bg_rgb, axis=2)
                    line_samps = band_h[np.argmax(b_delta, axis=0), np.arange(band_h.shape[1])]
                else:
                    band_v = work_rgb[ly1 : ly2 + 1, max(0, lx1 - 2) : min(img_w, lx1 + 3)]
                    b_delta = np.linalg.norm(band_v.astype(np.int16) - bg_rgb, axis=2)
                    line_samps = band_v[np.arange(band_v.shape[0]), np.argmax(b_delta, axis=1)]
                ok_l, stroke_hex, l_dash = _detect_dash_pattern(line_samps, bg_rgb, sx if is_horiz else sy)
                if ok_l and stroke_hex:
                    stroke_hex = apply_color_override(stroke_hex, options.color_overrides) or stroke_hex
                    seen_lines.append((lx1, ly1, lx2, ly2))
                    dash_attr = f' stroke-dasharray="{l_dash}"' if l_dash else ""
                    layer3_shapes.append(
                        f'    <line x1="{lx1 * sx:.2f}" y1="{ly1 * sy:.2f}" x2="{lx2 * sx:.2f}" y2="{ly2 * sy:.2f}" '
                        f'stroke="{stroke_hex}" stroke-width="0.90"{dash_attr}/>'
                    )
                    cv2.line(geom_erase_mask, (lx1, ly1), (lx2, ly2), 255, 4)
    except Exception:
        pass

    # -------------------------------------------------------------------------
    # Layer 2: Decorative Borders, Crests, Seals, Logos & Signature Artwork
    # -------------------------------------------------------------------------
    layer2_artwork: List[str] = []
    artwork_gradient_defs: List[str] = []
    artwork_erase_mask = np.zeros((img_h, img_w), dtype=np.uint8)

    # Separate crisp foreground artwork (>34 delta vs background) from soft watermarks/guilloche texture (8..32 delta)
    bg_dist = np.linalg.norm(work_rgb.astype(np.int16) - bg_rgb, axis=2)
    fg_art_mask = (bg_dist > 34.0).astype(np.uint8) * 255
    fg_art_mask[geom_erase_mask > 0] = 0
    fg_art_mask[text_ink_mask > 0] = 0

    close_k = max(3, min(7, int(round(min(img_w, img_h) * 0.004)) | 1))
    fg_closed = cv2.morphologyEx(fg_art_mask, cv2.MORPH_CLOSE, np.ones((close_k, close_k), np.uint8))
    num_labels, labels_cc, stats, _ = cv2.connectedComponentsWithStats(fg_closed, connectivity=8)
    min_art_area = max(32, int((img_w * img_h) * 0.00014))
    comp_ids = [cid for cid in range(1, num_labels) if stats[cid, cv2.CC_STAT_AREA] >= min_art_area]
    comp_ids.sort(key=lambda c: int(stats[c, cv2.CC_STAT_AREA]), reverse=True)

    for idx, cid in enumerate(comp_ids[:30]):
        bx = int(stats[cid, cv2.CC_STAT_LEFT])
        by = int(stats[cid, cv2.CC_STAT_TOP])
        bw = int(stats[cid, cv2.CC_STAT_WIDTH])
        bh = int(stats[cid, cv2.CC_STAT_HEIGHT])
        if bw < 6 or bh < 6:
            continue

        comp_alpha = np.where(
            (labels_cc[by : by + bh, bx : bx + bw] == cid) & (fg_art_mask[by : by + bh, bx : bx + bw] > 0),
            255,
            0,
        ).astype(np.uint8)
        if has_source_transparency:
            # Segmentation identifies the object silhouette; source alpha supplies
            # its actual per-pixel opacity, including partially transparent edges.
            comp_alpha = (
                comp_alpha.astype(np.uint16)
                * source_alpha[by : by + bh, bx : bx + bw].astype(np.uint16)
                // 255
            ).astype(np.uint8)
        # Skip faint sparse scatter (likely faint watermark stroke remnants that belong in Layer 1)
        sub_dists = bg_dist[by : by + bh, bx : bx + bw][comp_alpha > 0]
        if len(sub_dists) == 0 or float(np.median(sub_dists)) < 42.0:
            continue

        # Record dilated mask for cleanly removing artwork from Layer 1 background texture
        comp_mask_full = np.zeros((img_h, img_w), dtype=np.uint8)
        comp_mask_full[by : by + bh, bx : bx + bw] = comp_alpha
        artwork_erase_mask = np.maximum(artwork_erase_mask, cv2.dilate(comp_mask_full, np.ones((3, 3), np.uint8), iterations=1))

        # For opaque sources, feather only the silhouette edge. For RGBA sources,
        # retain source opacity exactly rather than forcing interior pixels to 255.
        if not has_source_transparency:
            soft_alpha = cv2.GaussianBlur(comp_alpha, (3, 3), 0)
            eroded_art = cv2.erode(comp_alpha, np.ones((3, 3), np.uint8), iterations=1)
            comp_alpha = np.where(eroded_art > 0, 255, soft_alpha).astype(np.uint8)
        crop_rgb = work_rgb[by : by + bh, bx : bx + bw]
        crop_rgba = np.dstack([crop_rgb, comp_alpha])

        ox_pt, oy_pt, ow_pt, oh_pt = bx * sx, by * sy, bw * sx, bh * sy
        if mode == "ocr":
            for p_el in _trace_crop_to_paths(
                crop_rgba, ox_pt, oy_pt, ow_pt, oh_pt,
                gradient_defs=artwork_gradient_defs,
                gradient_id=f"Artwork_Gradient_{idx + 1}",
            ):
                layer2_artwork.append(f"    {p_el}")
        else:
            uri = _rgba_crop_to_data_uri(crop_rgba)
            layer2_artwork.append(
                f'    <image id="Artwork_Object_{idx + 1}" x="{ox_pt:.2f}" y="{oy_pt:.2f}" '
                f'width="{ow_pt:.2f}" height="{oh_pt:.2f}" xlink:href="{uri}"/>'
            )

    # -------------------------------------------------------------------------
    # Layer 1: Background Fills, Guilloche Security Patterns & Watermarks
    # -------------------------------------------------------------------------
    layer1_bg: List[str] = []
    edge_bg_out = apply_color_override(edge_bg, options.color_overrides) or edge_bg
    if options.preserve_background:
        if not has_source_transparency:
            layer1_bg.append(
                f'    <rect id="Page_Background" x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" fill="{edge_bg_out}"/>'
            )
        # Remove extracted foreground objects from the background image while preserving
        # its original alpha channel. This avoids flattening transparent PNG/WebP canvases.
        remove_mask = np.maximum(text_ink_mask, np.maximum(geom_erase_mask, artwork_erase_mask))
        bg_only_bgr = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2BGR)
        if np.any(remove_mask > 0):
            bg_only_bgr = cv2.inpaint(bg_only_bgr, remove_mask, 3, cv2.INPAINT_TELEA)
        bg_only_rgb = cv2.cvtColor(bg_only_bgr, cv2.COLOR_BGR2RGB)
        bg_delta = np.linalg.norm(bg_only_rgb.astype(np.int16) - bg_rgb, axis=2)
        if has_source_transparency:
            bg_alpha = source_alpha.copy()
            bg_alpha[remove_mask > 0] = 0
            visible_delta = bg_delta[bg_alpha > 0]
            has_background_detail = visible_delta.size > 0 and float(np.percentile(visible_delta, 95)) > 3.5
            pil_bg = Image.fromarray(np.dstack([bg_only_rgb, bg_alpha]), mode="RGBA") if has_background_detail else None
        else:
            has_background_detail = float(np.percentile(bg_delta, 95)) > 3.5
            pil_bg = Image.fromarray(bg_only_rgb, mode="RGB") if has_background_detail else None
        if pil_bg is not None:
            buf_bg = io.BytesIO()
            pil_bg.save(buf_bg, format="PNG")
            b64_bg = base64.b64encode(buf_bg.getvalue()).decode("ascii")
            layer1_bg.append(
                f'    <image id="Security_Pattern_And_Watermarks" x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" '
                f'xlink:href="data:image/png;base64,{b64_bg}"/>'
            )
    elif not has_source_transparency:
        layer1_bg.append(
            f'    <rect id="Page_Background" x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" fill="#FFFFFF"/>'
        )

    # -------------------------------------------------------------------------
    # Layer 4: Live Editable Text Objects (Matched Fonts, Sizes, Colors & Effects)
    # -------------------------------------------------------------------------
    layer4_text: List[str] = []
    for tb in text_blocks:
        tx = tb["tx"]
        ty = tb["ty"]
        font_stack = tb["font_stack"]
        font_size_pt = tb["font_size_pt"]
        weight_attr = ' font-weight="bold"' if tb["bold"] else ""
        style_attr = ' font-style="italic"' if tb["italic"] else ""
        ls_val = float(tb["letter_spacing"])
        ls_attr = f' letter-spacing="{ls_val:.2f}"' if abs(ls_val) >= 0.12 else ""
        kx = float(tb.get("kx_stretch", 1.0))
        tx_shift = tx * (1.0 - kx)
        tf_attr = f' transform="matrix({kx:.4f} 0 0 1 {tx_shift:.2f} 0)"' if abs(kx - 1.0) > 0.04 else ""
        rendered_txt = apply_text_replacements(tb["text"], options.text_replacements)
        esc_txt = html_lib.escape(rendered_txt)
        text_color = apply_color_override(tb["color"], options.color_overrides) or tb["color"]
        rim_col = apply_color_override(tb["rim_hex"], options.color_overrides) if tb["rim_hex"] else None

        if tb["has_shadow"]:
            tx_s = tx + 1.1
            tf_s_attr = f' transform="matrix({kx:.4f} 0 0 1 {tx_s * (1.0 - kx):.2f} 0)"' if abs(kx - 1.0) > 0.04 else ""
            layer4_text.append(
                f'    <text x="{tx_s:.2f}" y="{ty + 1.1:.2f}" font-family="{font_stack}"{weight_attr}{style_attr} '
                f'font-size="{font_size_pt}" fill="#000000" fill-opacity="0.22"{ls_attr}{tf_s_attr}>{esc_txt}</text>'
            )
        if rim_col:
            stroke_w = max(0.7, min(font_size_pt * 0.12, tb["erode_k"] * sx * 1.5))
            layer4_text.append(
                f'    <text x="{tx}" y="{ty}" font-family="{font_stack}"{weight_attr}{style_attr} '
                f'font-size="{font_size_pt}" fill="none" stroke="{rim_col}" '
                f'stroke-width="{stroke_w:.2f}" stroke-linejoin="round"{ls_attr}{tf_attr}>{esc_txt}</text>'
            )
        heavy_stroke_attr = ""
        if not rim_col and tb.get("heavy_display_fill"):
            sw = max(0.5, min(0.9, font_size_pt * 0.025))
            heavy_stroke_attr = f' stroke="{text_color}" stroke-width="{sw:.2f}" stroke-linejoin="round"'
        layer4_text.append(
            f'    <text x="{tx}" y="{ty}" font-family="{font_stack}"{weight_attr}{style_attr} '
            f'font-size="{font_size_pt}" fill="{text_color}"{heavy_stroke_attr}{ls_attr}{tf_attr}>{esc_txt}</text>'
        )

    svg_parts: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{page_w:.2f}" height="{page_h:.2f}" viewBox="0 0 {page_w:.2f} {page_h:.2f}">',
        *(['  <defs>', *[f'    {definition}' for definition in artwork_gradient_defs], '  </defs>'] if artwork_gradient_defs else []),
        '  <g id="Layer_1_Background_And_Watermarks">',
        *layer1_bg,
        '  </g>',
        '  <g id="Layer_2_Borders_And_Artwork">',
        *layer2_artwork,
        '  </g>',
        '  <g id="Layer_3_Shapes_And_Lines">',
        *layer3_shapes,
        '  </g>',
        '  <g id="Layer_4_Editable_Text">',
        *layer4_text,
        '  </g>',
        '</svg>',
    ]
    return "\n".join(svg_parts)


def normalize_svg_to_coreldraw_layers(svg_text: str) -> str:
    """
    Add four convenient top-level layers without flattening source SVG groups.
    Keeping each original <g> intact preserves transforms, opacity, clipping,
    masks, filters, blend modes and inherited styles on the correct descendants.
    """
    layer_ids = (
        "Layer_1_Background_And_Watermarks",
        "Layer_2_Borders_And_Artwork",
        "Layer_3_Shapes_And_Lines",
        "Layer_4_Editable_Text",
    )
    if all(f'id="{layer_id}"' in svg_text for layer_id in layer_ids):
        return svg_text
    try:
        SVG_NS = "http://www.w3.org/2000/svg"
        ET.register_namespace("", SVG_NS)
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        root = ET.fromstring(svg_text)
        layers: Dict[str, List[ET.Element]] = {layer_id: [] for layer_id in layer_ids}
        metadata: List[ET.Element] = []

        def local_tag(el: ET.Element) -> str:
            return el.tag.split("}", 1)[-1].lower()

        def descendants(el: ET.Element):
            yield el
            for child in list(el):
                yield from descendants(child)

        def classify(el: ET.Element) -> str:
            tag = local_tag(el)
            eid = el.get("id", "")
            if tag in ("defs", "style", "title", "metadata", "desc", "namedview"):
                return "root"
            nodes = list(descendants(el))
            tags = {local_tag(node) for node in nodes}
            ids = {node.get("id", "") for node in nodes}
            if tag == "g":
                if any(i.startswith(("Page_Background", "Security_", "Watermark_")) for i in ids):
                    return layer_ids[0]
                if tags <= {"g", "text", "tspan"} and "text" in tags:
                    return layer_ids[3]
                if tags & {"image", "path", "use"}:
                    return layer_ids[1]
                if tags & {"rect", "circle", "ellipse", "line", "polyline", "polygon"}:
                    return layer_ids[2]
                return layer_ids[1]
            if tag in ("text", "tspan"):
                return layer_ids[3]
            if tag == "image":
                return layer_ids[0] if eid.startswith(("Page_", "Security_", "Watermark_")) else layer_ids[1]
            if tag in ("rect", "circle", "ellipse", "line", "polyline", "polygon"):
                return layer_ids[0] if eid.startswith("Page_Background") else layer_ids[2]
            if tag == "path":
                d = el.get("d", "")
                fill = (el.get("fill") or "").strip().lower()
                return layer_ids[1] if len(d) > 220 and fill not in ("", "none") else layer_ids[2]
            return layer_ids[1]

        for child in list(root):
            root.remove(child)
            target = classify(child)
            if target == "root":
                metadata.append(child)
            else:
                layers[target].append(child)
        for item in metadata:
            root.append(item)
        for layer_id in layer_ids:
            group = ET.SubElement(root, f"{{{SVG_NS}}}g", {"id": layer_id})
            for item in layers[layer_id]:
                group.append(item)
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
    except (ET.ParseError, TypeError, ValueError):
        return svg_text
