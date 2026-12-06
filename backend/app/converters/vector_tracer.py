from __future__ import annotations

import base64
import html as html_lib
import io
import math
import re
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image

from app.models import ConversionOptions
from app.utils.fonts import is_near_white, resolve_font_name, rgb_tuple_to_hex

# Compact high-frequency English & document vocabulary for splitting glued OCR tokens
_COMMON_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "birth", "born", "by",
    "certificate", "certify", "chairman", "citizenship", "community", "concessions",
    "confirmation", "consequently", "date", "day", "days", "details", "district",
    "document", "each", "entitled", "family", "father", "fathers", "federal", "for",
    "form", "from", "full", "fully", "genuine", "given", "government", "hands", "has",
    "have", "he", "her", "here", "his", "home", "in", "indigene", "insert", "is",
    "issued", "it", "kwara", "lagos", "law", "lga", "local", "located", "maiden",
    "mother", "mothers", "name", "natively", "nigeria", "no", "number", "of", "official",
    "on", "or", "origin", "our", "passport", "person", "photograph", "place", "please",
    "privileges", "proper", "quarters", "recommended", "republic", "required", "rights",
    "ruler", "sample", "only", "screening", "seal", "secretary", "she", "signature",
    "stamp", "state", "that", "the", "their", "them", "therefore", "this", "to", "town",
    "traced", "traditional", "rulers", "authorities", "under", "verification", "ward",
    "was", "were", "who", "whose", "with", "year", "area", "any", "assistance", "may",
    "require", "company", "limited", "invoice", "receipt", "total", "amount", "paid",
    "address", "phone", "email", "website", "approved", "school", "fees", "session",
    "term", "student", "class", "welcome", "report", "quarterly", "summary", "executive",
}


def _segment_glued_word(token: str) -> str:
    """Split a glued alphabetic word (e.g. LAGOSSTATEGOVERNMENT or isto) using DP."""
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
                # Prefer longer recognized words
                cost = base_cost + (1.0 if len(sub) >= 3 else 2.0) - len(sub) * 0.15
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


def restore_ocr_spaces(text: str) -> str:
    """Restore missing spaces in RapidOCR text lines at punctuation, case changes, and glued words."""
    if not text:
        return text
    s = text.strip()
    # Common RapidOCR visual confusions inside known phrases
    s = re.sub(r"\bB(?:o|c)(?:m|rr\.?)(?:o|c)n\b", "Born on", s, flags=re.I)
    s = re.sub(r"\bGove[rn]mment\b", "Government", s, flags=re.I)

    # Space around brackets, colons, commas when missing
    s = re.sub(r"([a-zA-Z0-9])(\[)", r"\1 \2", s)
    s = re.sub(r"(\])([a-zA-Z0-9])", r"\1 \2", s)
    s = re.sub(r"([,;:])([A-Za-z0-9\[])", r"\1 \2", s)
    # CamelCase boundaries (e.g. andMother -> and Mother, isanIndigene -> isan Indigene)
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)

    # Also split glued words inside [BRACKETED] placeholders
    def _split_bracketed(m):
        inner = m.group(1).strip()
        segs = []
        for part in re.split(r"([/\s]+)", inner):
            if part.isalpha():
                segs.append(_segment_glued_word(part))
            else:
                segs.append(part)
        return "[" + "".join(segs) + "]"

    s = re.sub(r"\[([^\]]+)\]", _split_bracketed, s)

    tokens = s.split()
    fixed: List[str] = []
    for tok in tokens:
        if any(ch in tok for ch in "/0123456789[]"):
            m = re.match(r"^([A-Za-z]+)(:?)$", tok)
            if m:
                fixed.append(_segment_glued_word(m.group(1)) + m.group(2))
            else:
                fixed.append(tok)
        else:
            m = re.match(r"^([A-Za-z]+)([^A-Za-z]*)$", tok)
            if m:
                fixed.append(_segment_glued_word(m.group(1)) + m.group(2))
            else:
                fixed.append(tok)
    return re.sub(r"\s{2,}", " ", " ".join(fixed)).strip()


def _sample_edge_bg(img: Image.Image) -> str:
    if img.width < 10 or img.height < 10:
        return "#FFFFFF"
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    m = min(6, img.width // 10, img.height // 10)
    edges = np.vstack([arr[m, ::4], arr[-m - 1, ::4], arr[::4, m], arr[::4, -m - 1]])
    quant = (edges // 4) * 4
    vals, counts = np.unique(quant.reshape(-1, 3), axis=0, return_counts=True)
    idx = int(np.argmax(counts))
    if counts[idx] / len(edges) < 0.50:
        return "#FFFFFF"
    dom = vals[idx]
    mask = np.all(np.abs(edges.astype(int) - dom.astype(int)) <= 10, axis=1)
    exact = np.median(edges[mask], axis=0).astype(int)
    hx = rgb_tuple_to_hex((int(exact[0]), int(exact[1]), int(exact[2])))
    return "#FFFFFF" if is_near_white(hx, threshold=250) else hx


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

    k = min(14, max(2, len(np.unique((fg_pixels // 28).astype(np.int32), axis=0))))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 12, 1.5)
    _, labels_fg, centers = cv2.kmeans(fg_pixels, k, None, criteria, 2, cv2.KMEANS_PP_CENTERS)

    label_map = np.full((th, tw), -1, dtype=np.int32)
    label_map[fg] = labels_fg.flatten()
    centers_u8 = np.clip(centers, 0, 255).astype(np.uint8)
    counts = np.bincount(labels_fg.flatten(), minlength=k)
    order = np.argsort(-counts)

    vx = w_pt / tw
    vy = h_pt / th
    paths: List[str] = []
    for cid in order:
        mask = (label_map == cid).astype(np.uint8) * 255
        contours, _ = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        c_rgb = centers_u8[cid]
        fill_hex = rgb_tuple_to_hex((int(c_rgb[0]), int(c_rgb[1]), int(c_rgb[2])))
        d_cmds: List[str] = []
        for cnt in contours:
            if abs(cv2.contourArea(cnt)) < 3.0:
                continue
            eps = max(0.45, 0.0025 * cv2.arcLength(cnt, True))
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
            paths.append(f'<path fill="{fill_hex}" fill-rule="evenodd" d="{" ".join(d_cmds)}"/>')
    return paths


def decompose_raster_to_editable_svg(
    img: Image.Image,
    page_w: float,
    page_h: float,
    mode: str = "flow",
    options: Optional[ConversionOptions] = None,
) -> str:
    """
    Decompose a bitmap image or scanned PDF page into flat, UNGROUPED, independently
    pickable CorelDRAW objects directly inside <svg> (no <g> wrappers):
    1. Page background <rect>
    2. Separate graphic objects (border frame, coat-of-arms crest, wax seal, stamp, etc.)
       either as transparent-RGBA cropped objects (exact/flow) or vector <path>s (ocr)
    3. Standalone geometric vector <rect> boxes and <line> rules
    4. Standalone editable <text> elements with restored spaces, bold, color, and spacing
    """
    options = options or ConversionOptions()
    mode = (mode or "flow").lower()
    rgb_full = img.convert("RGB")
    if max(rgb_full.size) > 1500:
        rgb_img = rgb_full.copy()
        rgb_img.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
    else:
        rgb_img = rgb_full

    img_w, img_h = max(1, rgb_img.width), max(1, rgb_img.height)
    sx = page_w / img_w
    sy = page_h / img_h

    edge_bg = _sample_edge_bg(rgb_img)
    bg_rgb = np.array([int(edge_bg[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.int16)

    arr_rgb = np.asarray(rgb_img, dtype=np.uint8)
    clean_rgb = arr_rgb.copy()

    # 1. Extract horizontal text via RapidOCR and erase cleanly from working canvas
    text_elements: List[str] = []
    text_mask = np.zeros((img_h, img_w), dtype=np.uint8)

    if options.auto_ocr or mode in ("ocr", "flow", "exact"):
        try:
            from rapidocr_onnxruntime import RapidOCR
            ocr = RapidOCR()
            res, _ = ocr(arr_rgb)
            if res:
                for item in res:
                    box, txt, conf = item
                    raw_txt = str(txt or "").strip()
                    if not raw_txt or float(conf) < 0.42:
                        continue

                    dx = float(box[1][0]) - float(box[0][0])
                    dy = float(box[1][1]) - float(box[0][1])
                    if abs(math.degrees(math.atan2(dy, dx))) > 10.0:
                        continue

                    xs = [int(round(float(pt[0]))) for pt in box]
                    ys = [int(round(float(pt[1]))) for pt in box]
                    x0, y0 = max(0, min(xs)), max(0, min(ys))
                    x1, y1 = min(img_w - 1, max(xs)), min(img_h - 1, max(ys))
                    bw, bh = x1 - x0, y1 - y0
                    if bw < 4 or bh < 4:
                        continue

                    txt_clean = restore_ocr_spaces(raw_txt)
                    crop = arr_rgb[y0 : y1 + 1, x0 : x1 + 1]
                    ch, cw = crop.shape[:2]
                    border = np.vstack([crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]]).astype(np.int16)
                    local_bg = np.median(border, axis=0)
                    border_std = float(np.mean(np.std(border, axis=0)))
                    dists_2d = np.linalg.norm(crop.astype(np.int16) - local_bg, axis=2)

                    thresh = max(18.0, float(np.percentile(dists_2d, 56)))
                    ink_2d = (dists_2d > thresh).astype(np.uint8) * 255
                    if not np.any(ink_2d):
                        continue

                    k_px = max(3, min(13, int(round(bh * 0.18)) | 1))
                    ink_dilated = cv2.dilate(ink_2d, np.ones((k_px, k_px), np.uint8), iterations=1)
                    text_mask[y0 : y1 + 1, x0 : x1 + 1] = np.maximum(
                        text_mask[y0 : y1 + 1, x0 : x1 + 1], ink_dilated
                    )

                    # Cleanly erase text on working canvas (zero smudge on uniform background!)
                    if mode in ("flow", "ocr"):
                        if border_std < 22.0:
                            sub_clean = clean_rgb[y0 : y1 + 1, x0 : x1 + 1]
                            sub_clean[ink_dilated > 0] = np.clip(local_bg, 0, 255).astype(np.uint8)
                        else:
                            # Textured region: run localized fast inpaint
                            pad = 4
                            px0, py0 = max(0, x0 - pad), max(0, y0 - pad)
                            px1, py1 = min(img_w - 1, x1 + pad), min(img_h - 1, y1 + pad)
                            sub_bgr = cv2.cvtColor(clean_rgb[py0 : py1 + 1, px0 : px1 + 1], cv2.COLOR_RGB2BGR)
                            sub_msk = text_mask[py0 : py1 + 1, px0 : px1 + 1]
                            inpainted = cv2.inpaint(sub_bgr, sub_msk, max(2, int(bh * 0.10)), cv2.INPAINT_TELEA)
                            clean_rgb[py0 : py1 + 1, px0 : px1 + 1] = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)

                    ink_pixels = crop[dists_2d > max(26.0, float(np.percentile(dists_2d, 88)))]
                    if len(ink_pixels) > 0:
                        ink_med = np.median(ink_pixels, axis=0).astype(int)
                        ink_hex = rgb_tuple_to_hex((int(ink_med[0]), int(ink_med[1]), int(ink_med[2])))
                    else:
                        ink_hex = "#0F172A"

                    ink_ratio = float(np.count_nonzero(ink_2d)) / max(1, ch * cw)
                    box_h_pt = max(5.5, bh * sy)
                    font_size_pt = round(box_h_pt * 0.78, 2)
                    is_bold = ink_ratio >= 0.24 or (txt_clean.isupper() and box_h_pt >= 11.0)
                    avg_char_w = bw / max(1, len(txt_clean))
                    target_w_pt = bw * sx
                    est_wide = font_size_pt * max(1, len(txt_clean)) * (0.58 if is_bold else 0.52)

                    if avg_char_w < bh * 0.42 or est_wide > target_w_pt * 1.12:
                        font_fam = resolve_font_name("Arial Narrow", options.font_overrides)
                        font_stack = f"{html_lib.escape(font_fam)}, Arial Narrow, Arial, sans-serif"
                        est_char_factor = 0.46 if is_bold else 0.42
                    else:
                        font_fam = resolve_font_name("Arial", options.font_overrides)
                        font_stack = f"{html_lib.escape(font_fam)}, Arial, sans-serif"
                        est_char_factor = 0.57 if is_bold else 0.52

                    # Fit font_size_pt cleanly inside original box width so text never clips border
                    est_w_pt = font_size_pt * max(1, len(txt_clean)) * est_char_factor
                    if target_w_pt > 12 and est_w_pt > target_w_pt * 1.04:
                        font_size_pt = round(max(4.5, font_size_pt * (target_w_pt / est_w_pt)), 2)
                        est_w_pt = font_size_pt * max(1, len(txt_clean)) * est_char_factor

                    tx = round(x0 * sx, 2)
                    ty = round((y1 - bh * 0.16) * sy, 2)
                    ls_attr = ""
                    if len(txt_clean) >= 4 and target_w_pt > est_w_pt * 1.12:
                        ls_val = min(font_size_pt * 0.35, (target_w_pt - est_w_pt) / max(1, len(txt_clean) - 1))
                        if ls_val >= 0.35:
                            ls_attr = f' letter-spacing="{ls_val:.2f}"'

                    weight_attr = ' font-weight="bold"' if is_bold else ""
                    opacity_attr = ' fill-opacity="0"' if mode == "exact" else ""
                    text_elements.append(
                        f'  <text x="{tx}" y="{ty}" font-family="{font_stack}"{weight_attr} '
                        f'font-size="{font_size_pt}" fill="{ink_hex}"{ls_attr}{opacity_attr}>{html_lib.escape(txt_clean)}</text>'
                    )
        except Exception:
            pass

    svg_parts: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{page_w:.2f}" height="{page_h:.2f}" viewBox="0 0 {page_w:.2f} {page_h:.2f}">',
    ]

    if options.preserve_background:
        svg_parts.append(
            f'  <rect id="Page_Background" x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" fill="{edge_bg}"/>'
        )

    if mode == "exact":
        # Exact mode: crisp untouched image + geometric boxes/lines + invisible selectable text overlay
        buf = io.BytesIO()
        rgb_full.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        svg_parts.append(
            f'  <image id="Original_Artwork" x="0" y="0" width="{page_w:.2f}" height="{page_h:.2f}" '
            f'xlink:href="data:image/png;base64,{b64}"/>'
        )
        for te in text_elements:
            svg_parts.append(te)
        svg_parts.append("</svg>")
        return "\n".join(svg_parts)

    # 2. Separate geometric vector <rect> boxes & <line> rules from clean_rgb
    vector_elements: List[str] = []
    geom_erase_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    try:
        gray = cv2.cvtColor(clean_rgb, cv2.COLOR_RGB2GRAY)
        # Detect thin rectangular frames (e.g. Passport Photograph box)
        edges = cv2.Canny(gray, 55, 150)
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < (img_w * img_h) * 0.004 or area > (img_w * img_h) * 0.45:
                continue
            peri = cv2.arcLength(cnt, True)
            approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                rx, ry, rw, rh = cv2.boundingRect(approx)
                # Ensure it's hollow (interior mostly matches background) rather than solid photo
                inner = clean_rgb[ry + 6 : max(ry + 7, ry + rh - 6), rx + 6 : max(rx + 7, rx + rw - 6)]
                if inner.size > 0:
                    inner_diff = float(np.mean(np.linalg.norm(inner.astype(np.int16) - bg_rgb, axis=2)))
                    if inner_diff < 22.0:
                        top_px = clean_rgb[ry + 1, rx + rw // 2]
                        st_hex = rgb_tuple_to_hex((int(top_px[0]), int(top_px[1]), int(top_px[2])))
                        if not is_near_white(st_hex, threshold=230):
                            vector_elements.append(
                                f'  <rect x="{rx * sx:.2f}" y="{ry * sy:.2f}" width="{rw * sx:.2f}" height="{rh * sy:.2f}" '
                                f'fill="none" stroke="{st_hex}" stroke-width="1.0"/>'
                            )
                            cv2.rectangle(geom_erase_mask, (rx, ry), (rx + rw, ry + rh), 255, 4)

        # Detect crisp horizontal/vertical signature or form rules
        edges_clean = edges.copy()
        edges_clean[geom_erase_mask > 0] = 0
        lines = cv2.HoughLinesP(
            edges_clean,
            1,
            np.pi / 180,
            threshold=48,
            minLineLength=max(26, int(min(img_w, img_h) * 0.05)),
            maxLineGap=5,
        )
        if lines is not None:
            for ln in lines[:80]:
                lx1, ly1, lx2, ly2 = [int(v) for v in ln[0]]
                if abs(ly2 - ly1) <= 2 or abs(lx2 - lx1) <= 2:
                    mx = max(0, min(img_w - 1, (lx1 + lx2) // 2))
                    my = max(0, min(img_h - 1, (ly1 + ly2) // 2))
                    px_c = clean_rgb[my, mx]
                    stroke_hex = rgb_tuple_to_hex((int(px_c[0]), int(px_c[1]), int(px_c[2])))
                    if not is_near_white(stroke_hex, threshold=228):
                        vector_elements.append(
                            f'  <line x1="{lx1 * sx:.2f}" y1="{ly1 * sy:.2f}" '
                            f'x2="{lx2 * sx:.2f}" y2="{ly2 * sy:.2f}" '
                            f'stroke="{stroke_hex}" stroke-width="0.9"/>'
                        )
                        cv2.line(geom_erase_mask, (lx1, ly1), (lx2, ly2), 255, 4)
    except Exception:
        pass

    # 3. Segment remaining foreground graphics (border, crest, wax seal, stamps, etc.) into SEPARATE objects
    bg_dist = np.linalg.norm(clean_rgb.astype(np.int16) - bg_rgb, axis=2)
    fg_mask = (bg_dist > 14.0).astype(np.uint8) * 255
    fg_mask[geom_erase_mask > 0] = 0
    fg_mask[text_mask > 0] = 0

    # Gently close micro-gaps within emblems (e.g. crest eagle+shield) without merging distant elements
    close_k = max(3, min(7, int(round(min(img_w, img_h) * 0.004)) | 1))
    fg_closed = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, np.ones((close_k, close_k), np.uint8))

    num_labels, labels_cc, stats, _ = cv2.connectedComponentsWithStats(fg_closed, connectivity=8)
    min_obj_area = max(36, int((img_w * img_h) * 0.00018))

    # Sort components largest-area-first so large background/border frames sit underneath seals/crests
    comp_ids = [cid for cid in range(1, num_labels) if stats[cid, cv2.CC_STAT_AREA] >= min_obj_area]
    comp_ids.sort(key=lambda c: int(stats[c, cv2.CC_STAT_AREA]), reverse=True)

    # Cap to top 28 distinct graphic components to keep SVG lightweight and crisp
    for idx, cid in enumerate(comp_ids[:28]):
        bx = int(stats[cid, cv2.CC_STAT_LEFT])
        by = int(stats[cid, cv2.CC_STAT_TOP])
        bw = int(stats[cid, cv2.CC_STAT_WIDTH])
        bh = int(stats[cid, cv2.CC_STAT_HEIGHT])
        if bw < 6 or bh < 6:
            continue

        # Build tight RGBA cutout for this single graphic component
        comp_alpha = np.where(
            (labels_cc[by : by + bh, bx : bx + bw] == cid) & (fg_mask[by : by + bh, bx : bx + bw] > 0),
            255,
            0,
        ).astype(np.uint8)
        # Soften jagged cutout boundary slightly
        comp_alpha = cv2.GaussianBlur(comp_alpha, (3, 3), 0)
        if not np.any(comp_alpha > 20):
            continue

        crop_rgb = clean_rgb[by : by + bh, bx : bx + bw]
        crop_rgba = np.dstack([crop_rgb, comp_alpha])

        ox_pt = bx * sx
        oy_pt = by * sy
        ow_pt = bw * sx
        oh_pt = bh * sy

        if mode == "ocr":
            # Pure vector trace per individual graphic object (still ungrouped!)
            for p_el in _trace_crop_to_paths(crop_rgba, ox_pt, oy_pt, ow_pt, oh_pt):
                svg_parts.append(f"  {p_el}")
        else:
            uri = _rgba_crop_to_data_uri(crop_rgba)
            svg_parts.append(
                f'  <image id="Graphic_Object_{idx + 1}" x="{ox_pt:.2f}" y="{oy_pt:.2f}" '
                f'width="{ow_pt:.2f}" height="{oh_pt:.2f}" xlink:href="{uri}"/>'
            )

    # 4. Append standalone vector boxes/lines and editable text directly (no <g> wrappers!)
    for ve in vector_elements:
        svg_parts.append(ve)
    for te in text_elements:
        svg_parts.append(te)

    svg_parts.append("</svg>")
    return "\n".join(svg_parts)
