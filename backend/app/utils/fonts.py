from __future__ import annotations
import os
import re
import sys

try:
    import winreg  # Available only on Windows.
except ImportError:  # Linux and other non-Windows platforms
    winreg = None
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.config import WINDOWS_FONTS_DIR

# Regex to strip 6-uppercase-letter PDF subset prefix like ABCDEF+Calibri-Bold
SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# Style suffixes commonly appended to PostScript/PDF font names
STYLE_TOKENS = [
    "BoldItalic", "BoldOblique", "SemiBoldItalic", "ExtraBoldItalic",
    "LightItalic", "MediumItalic", "BlackItalic",
    "Bold", "Italic", "Oblique", "Regular",
    "SemiBold", "DemiBold", "ExtraBold", "UltraBold", "Heavy",
    "Light", "ExtraLight", "UltraLight", "Medium",
    "Condensed", "Extended", "PSMT", "MT", "PS",
]

HYPHEN_ONLY_TOKENS = ["Roman", "Normal", "Book", "Thin", "Black", "Narrow"]

PROTECTED_FAMILIES = {
    "timesnewroman": "Times New Roman",
    "couriernew": "Courier New",
    "trebuchetms": "Trebuchet MS",
    "comicsansms": "Comic Sans MS",
    "lucidaconsole": "Lucida Console",
    "lucidasans": "Lucida Sans",
    "palatinolinotype": "Palatino Linotype",
    "segoeui": "Segoe UI",
    "arialnarrow": "Arial Narrow",
    "arialblack": "Arial Black",
    "plusjakartasans": "Plus Jakarta Sans",
    "jetbrainsmono": "JetBrains Mono",
    "centurygothic": "Century Gothic",
    "bookmanoldstyle": "Bookman Old Style",
    "bookantiqua": "Book Antiqua",
    "symbol": "Symbol",
}

METRIC_FALLBACK_MAP: Dict[str, str] = {
    "helvetica": "Arial",
    "helveticaneue": "Segoe UI",
    "helvetica neue": "Segoe UI",
    "arialmt": "Arial",
    "nimbussans": "Arial",
    "nimbus sans": "Arial",
    "liberationsans": "Arial",
    "liberation sans": "Arial",
    "dejavusans": "Segoe UI",
    "dejavu sans": "Segoe UI",
    "times": "Times New Roman",
    "timesroman": "Times New Roman",
    "times-roman": "Times New Roman",
    "timesnewromanpsmt": "Times New Roman",
    "timesnewromanps": "Times New Roman",
    "nimbusroman": "Times New Roman",
    "nimbus roman": "Times New Roman",
    "liberationserif": "Times New Roman",
    "liberation serif": "Times New Roman",
    "freeserif": "Times New Roman",
    "courier": "Courier New",
    "couriernewpsmt": "Courier New",
    "courierstd": "Courier New",
    "liberationmono": "Courier New",
    "liberation mono": "Courier New",
    "nimbusmono": "Courier New",
    "dejavusansmono": "Consolas",
    "dejavu sans mono": "Consolas",
    "carlito": "Calibri",
    "caladea": "Cambria",
    "trebuchetms": "Trebuchet MS",
    "palatino": "Palatino Linotype",
    "bookantiqua": "Palatino Linotype",
    "zapfdingbats": "Segoe UI Symbol",
    "symbol": "Segoe UI Symbol",
    "inter": "Segoe UI",
    "roboto": "Segoe UI",
    "opensans": "Segoe UI",
    "open sans": "Segoe UI",
    "lato": "Calibri",
    "fira code": "Consolas",
    "firacode": "Consolas",
    "jetbrains mono": "Consolas",
    "jetbrainsmono": "Consolas",
    "menlo": "Consolas",
    "monaco": "Consolas",
    "sfpro": "Segoe UI",
    "sf pro": "Segoe UI",
    "sfmono": "Consolas",
}


def strip_subset_prefix(raw_font: str) -> str:
    if not raw_font:
        return "Calibri"
    cleaned = SUBSET_PREFIX_RE.sub("", raw_font.strip())
    return cleaned or "Calibri"


def normalize_font_family(raw_font: str) -> Tuple[str, List[str]]:
    """
    Strip PDF subset prefix and PostScript style suffixes, returning
    (clean_family_name, detected_styles_from_name).
    """
    no_subset = strip_subset_prefix(raw_font)
    # Split on comma if PS style comma used (e.g. "Arial,Bold")
    detected_styles: List[str] = []
    name = no_subset

    # Check common suffixes after hyphen/comma/space
    lower_name = name.lower()
    if "bold" in lower_name:
        detected_styles.append("bold")
    if "italic" in lower_name or "oblique" in lower_name:
        detected_styles.append("italic")

    # Strip trailing -BoldItalic, ,Bold, etc.
    base = name.split(",")[0].strip()
    changed = True
    while changed:
        changed = False
        compact_now = re.sub(r"[^a-z0-9]", "", base.lower())
        if compact_now in PROTECTED_FAMILIES:
            base = PROTECTED_FAMILIES[compact_now]
            break
        for token in HYPHEN_ONLY_TOKENS:
            for sep in ("-", "_"):
                suffix = f"{sep}{token}"
                if len(base) > len(suffix) and base.lower().endswith(suffix.lower()):
                    candidate = base[: len(base) - len(suffix)].strip(" -_")
                    if candidate:
                        base = candidate
                        changed = True
                        break
            if changed:
                break
        if changed:
            continue
        for token in STYLE_TOKENS:
            for sep in ("-", "_", " ", ""):
                suffix = f"{sep}{token}"
                if len(base) > len(suffix) and base.lower().endswith(suffix.lower()):
                    candidate = base[: len(base) - len(suffix)].strip(" -_")
                    if candidate:
                        base = candidate
                        changed = True
                        break
            if changed:
                break

    compact = re.sub(r"[^a-z0-9]", "", base.lower())
    if compact in PROTECTED_FAMILIES:
        base = PROTECTED_FAMILIES[compact]

    return (base or "Calibri"), list(dict.fromkeys(detected_styles))


@lru_cache(maxsize=1)
def get_installed_windows_fonts() -> Dict[str, str]:
    """
    Returns a mapping {lowercase_family_name: canonical_display_name}
    by reading the Windows Registry and scanning C:\\Windows\\Fonts.
    """
    fonts: Dict[str, str] = {}

    # Read the Windows font registry only when running on Windows.
    if winreg is not None:
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
        ]
        for hive, subkey in reg_paths:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    count = winreg.QueryInfoKey(key)[1]
                    for i in range(count):
                        try:
                            val_name, _, _ = winreg.EnumValue(key, i)
                            clean = re.sub(r"\s*\((TrueType|OpenType|All res|Type 1)\)\s*$", "", val_name, flags=re.I)
                            for part in clean.split("&"):
                                part = part.strip()
                                if not part:
                                    continue
                                family, _ = normalize_font_family(part)
                                if family:
                                    fonts.setdefault(family.lower(), family)
                                fonts.setdefault(part.lower(), part)
                        except OSError:
                            continue
            except OSError:
                continue

    # Scan platform font directories. Linux containers do not have a Windows registry.
    font_dirs = [WINDOWS_FONTS_DIR] if winreg is not None else [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path.home() / ".fonts",
        Path.home() / ".local" / "share" / "fonts",
    ]
    for font_dir in font_dirs:
        if font_dir.exists():
            try:
                font_files = font_dir.rglob("*") if winreg is None else font_dir.iterdir()
                for font_file in font_files:
                    if font_file.is_file() and font_file.suffix.lower() in {".ttf", ".otf", ".ttc"}:
                        family, _ = normalize_font_family(font_file.stem)
                        if family and len(family) > 2:
                            fonts.setdefault(family.lower(), family)
            except OSError:
                continue

    # Preserve the Windows font aliases for Windows desktop builds only.
    if winreg is not None:
        for core in ["Arial", "Calibri", "Cambria", "Consolas", "Courier New", "Georgia", "Segoe UI", "Tahoma", "Times New Roman", "Trebuchet MS", "Verdana"]:
            fonts.setdefault(core.lower(), core)

    return fonts


def get_system_font_list() -> List[str]:
    fonts = get_installed_windows_fonts()
    # Deduplicate canonical names, prioritize clean family names
    seen = {}
    for k, v in fonts.items():
        # Filter out noisy short stems or style-specific duplicates where base exists
        if any(v.lower().endswith(s) for s in (" bold", " italic", " regular", " light", " semibold")):
            base = v.rsplit(" ", 1)[0]
            if base.lower() in fonts:
                continue
        seen[v.lower()] = v
    return sorted(seen.values(), key=lambda x: x.lower())


def is_font_installed(family: str) -> Tuple[bool, Optional[str]]:
    if not family:
        return False, None
    installed = get_installed_windows_fonts()
    low = family.lower().strip()
    if low in installed:
        return True, installed[low]
    compact = re.sub(r"[^a-z0-9]", "", low)
    for k, v in installed.items():
        if re.sub(r"[^a-z0-9]", "", k) == compact:
            return True, v
    return False, None


def suggest_fallback_font(family: str) -> str:
    installed, canonical = is_font_installed(family)
    if installed and canonical:
        return canonical

    low = family.lower().strip()
    compact = re.sub(r"[^a-z0-9]", "", low)
    if low in METRIC_FALLBACK_MAP:
        fb = METRIC_FALLBACK_MAP[low]
        ok, canon = is_font_installed(fb)
        return canon or fb
    if compact in METRIC_FALLBACK_MAP:
        fb = METRIC_FALLBACK_MAP[compact]
        ok, canon = is_font_installed(fb)
        return canon or fb

    # Heuristic by keywords
    if any(w in low for w in ("mono", "code", "courier", "console", "typewriter")):
        return "Consolas"
    if any(w in low for w in ("serif", "times", "garamond", "georgia", "palatino", "cambria", "mincho", "roman")):
        return "Times New Roman"
    return "Calibri"


def resolve_font_name(raw_name: str, font_overrides: Optional[Dict[str, str]] = None) -> str:
    family, _ = normalize_font_family(raw_name)
    if font_overrides:
        if raw_name in font_overrides and font_overrides[raw_name]:
            return font_overrides[raw_name]
        if family in font_overrides and font_overrides[family]:
            return font_overrides[family]
        for k, v in font_overrides.items():
            if k.lower() == family.lower() and v:
                return v
    installed, canonical = is_font_installed(family)
    if installed and canonical:
        return canonical
    return suggest_fallback_font(family)


def int_color_to_hex(color_int: int) -> str:
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return f"#{r:02X}{g:02X}{b:02X}"


def rgb_float_to_hex(rgb: Tuple[float, ...]) -> Optional[str]:
    if not rgb:
        return None
    if len(rgb) == 1:
        v = max(0, min(255, int(round(rgb[0] * 255))))
        return f"#{v:02X}{v:02X}{v:02X}"
    if len(rgb) >= 3:
        r = max(0, min(255, int(round(rgb[0] * 255))))
        g = max(0, min(255, int(round(rgb[1] * 255))))
        b = max(0, min(255, int(round(rgb[2] * 255))))
        return f"#{r:02X}{g:02X}{b:02X}"
    return None


def rgb_tuple_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = [max(0, min(255, int(c))) for c in rgb[:3]]
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_to_rgb_tuple(hex_color: str) -> Tuple[int, int, int]:
    h = (hex_color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (0, 0, 0)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return (0, 0, 0)


def is_near_white(hex_color: str, threshold: int = 246) -> bool:
    r, g, b = hex_to_rgb_tuple(hex_color)
    return r >= threshold and g >= threshold and b >= threshold


def parse_page_range(page_range: str, total_pages: int) -> List[int]:
    """
    Parse 1-indexed page range string like '1-3, 5' into sorted 0-indexed page indices.
    Returns all pages [0..total_pages-1] if page_range is empty or invalid.
    """
    if total_pages <= 0:
        return []
    if not page_range or not page_range.strip():
        return list(range(total_pages))
    selected = set()
    for part in page_range.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            pieces = part.split("-", 1)
            try:
                start = max(1, int(pieces[0].strip()))
                end = min(total_pages, int(pieces[1].strip()))
                if start <= end:
                    for p in range(start, end + 1):
                        selected.add(p - 1)
            except ValueError:
                continue
        else:
            try:
                p = int(part)
                if 1 <= p <= total_pages:
                    selected.add(p - 1)
            except ValueError:
                continue
    return sorted(selected) if selected else list(range(total_pages))


def apply_color_override(hex_color: Optional[str], color_overrides: Optional[Dict[str, str]]) -> Optional[str]:
    """Map an original #RRGGBB color to a user-selected override color (case-insensitive hex lookup)."""
    if not hex_color or not color_overrides:
        return hex_color
    norm = hex_color.strip().upper()
    if not norm.startswith("#"):
        norm = "#" + norm
    for src, dst in color_overrides.items():
        if not src or not dst:
            continue
        s_norm = src.strip().upper()
        if not s_norm.startswith("#"):
            s_norm = "#" + s_norm
        d_norm = dst.strip().upper()
        if not d_norm.startswith("#"):
            d_norm = "#" + d_norm
        if s_norm == norm and len(d_norm) == 7:
            return d_norm
    return hex_color


def apply_text_replacements(text: str, replacements: Optional[List[object]]) -> str:
    """Apply live user find-and-replace substitutions cleanly while preserving surrounding text."""
    if not text or not replacements:
        return text
    out = text
    for item in replacements:
        find_s = getattr(item, "find", None) if not isinstance(item, dict) else item.get("find")
        rep_s = getattr(item, "replace", "") if not isinstance(item, dict) else item.get("replace", "")
        if find_s:
            out = out.replace(str(find_s), str(rep_s or ""))
    return out
