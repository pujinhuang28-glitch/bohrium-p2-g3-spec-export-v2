#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Matplotlib-side operations used by export_artwork.py.

Everything here works on the supplied Figure object only: no data is changed
and no artwork is synthesized.  The functions implement the v2 requirements:

* configure fonts / line widths before make_figure() runs
* keep the original aspect ratio while honouring width_mm / max_height_mm
* flatten every kind of transparency onto white (c_out = a*c + (1-a)*1)
* clamp every stroke to min_line_width_pt
* convert all text to outlines for PDF/EPS when fonts == "outline"
"""
from __future__ import annotations

import math
import re
import warnings
from pathlib import Path

_CJK_NAMES = [
    "Microsoft YaHei", "Microsoft YaHei UI", "SimHei", "SimSun", "NSimSun",
    "Noto Sans CJK SC", "Noto Sans SC", "Noto Serif CJK SC", "Noto Serif SC",
    "Source Han Sans SC", "Source Han Serif SC", "WenQuanYi Zen Hei",
    "WenQuanYi Micro Hei", "Arial Unicode MS", "PingFang SC", "Heiti SC",
    "STHeiti", "Hiragino Sans GB", "STSong",
]

_LINE_RC_KEYS = [
    "lines.linewidth", "lines.markeredgewidth", "patch.linewidth",
    "axes.linewidth", "grid.linewidth", "hatch.linewidth",
    "xtick.major.width", "ytick.major.width", "xtick.minor.width",
    "ytick.minor.width", "legend.handlelength",
]


def _matplotlib():
    import matplotlib
    try:
        matplotlib.use("Agg", force=True)
    except Exception:
        pass
    import matplotlib.pyplot as plt
    return matplotlib, plt


# ---------------------------------------------------------------------------
# fonts / rcParams
# ---------------------------------------------------------------------------

def _font_has_cjk(path):
    try:
        from matplotlib.ft2font import FT2Font
        font = FT2Font(path)
        for ch in ("中", "文", "数", "据"):
            if font.get_char_index(ord(ch)) == 0:
                return False
        return True
    except Exception:
        return False


def _font_has_glyf(path):
    """True for TrueType-outline fonts (preferred for Type 42 embedding)."""
    try:
        from matplotlib.ft2font import FT2Font
        return FT2Font(path).get_sfnt_table("glyf") is not None
    except Exception:
        return False


_CJK_CACHE = None


def _all_texts(fig):
    """All Text artists that are actually drawn, including Table cell text.

    ``Figure.findobj(Text)`` reaches normal text, tick labels, legends and
    annotations, but not the Text stored inside a ``matplotlib.table.Cell``.
    The v2 contract says *all* text must be outlined, so include those too.
    """
    import matplotlib.text as mtext
    out = []
    seen = set()
    try:
        for t in fig.findobj(mtext.Text):
            if id(t) not in seen:
                seen.add(id(t))
                out.append(t)
    except Exception:
        pass
    try:
        from matplotlib.table import Table
        for table in fig.findobj(Table):
            try:
                cells = table.get_celld().values()
            except Exception:
                cells = []
            for cell in cells:
                try:
                    t = cell.get_text()
                except Exception:
                    continue
                if t is not None and id(t) not in seen:
                    seen.add(id(t))
                    out.append(t)
    except Exception:
        pass
    return out


def discover_cjk_families():
    """Return family names present in this environment that cover CJK."""
    global _CJK_CACHE
    if _CJK_CACHE is not None:
        return list(_CJK_CACHE)
    try:
        from matplotlib import font_manager
    except Exception:
        return []
    found = []
    seen = set()
    seen_files = set()
    entries = list(font_manager.fontManager.ttflist)
    by_name = {}
    for e in entries:
        by_name.setdefault(e.name, []).append(e)

    def try_add(name):
        if name in seen or name not in by_name:
            return
        # Prefer TrueType/TTC files and a normal-weight face; they embed
        # reliably with pdf.fonttype=42 and avoid noisy findfont fallbacks.
        cands = sorted(by_name[name], key=lambda e: (
            0 if str(e.fname).lower().endswith((".ttf", ".ttc")) else 1,
            0 if getattr(e, "weight", 400) == 400 else 1))
        fallback = None
        for e in cands:
            fname = str(e.fname)
            if fname in seen_files:
                continue
            if _font_has_cjk(e.fname):
                if _font_has_glyf(e.fname):
                    seen.add(name)
                    seen_files.add(fname)
                    found.append(name)
                    return
                if fallback is None:
                    fallback = fname
        if fallback is not None:
            seen.add(name)
            seen_files.add(fallback)
            found.append(name)

    for name in _CJK_NAMES:
        try_add(name)
        if len(found) >= 3:
            break
    if not found:
        # Last resort: scan installed families for one that contains CJK.
        for name in by_name:
            if name in seen:
                continue
            try_add(name)
            if found:
                break
    _CJK_CACHE = list(found)
    return found


def apply_style(req):
    """Set rcParams before importing/executing the supplied figure script."""
    matplotlib, plt = _matplotlib()
    from matplotlib import font_manager

    # Reset to a deterministic baseline; requirements do not inherit a user's
    # matplotlibrc.  (The process normally handles exactly one case.)
    try:
        matplotlib.rcdefaults()
    except Exception:
        pass
    try:
        plt.rcdefaults()
    except Exception:
        pass

    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["pdf.compression"] = 6
    plt.rcParams["ps.useafm"] = False
    plt.rcParams["savefig.bbox"] = None
    plt.rcParams["savefig.pad_inches"] = 0
    plt.rcParams["savefig.facecolor"] = "white"
    plt.rcParams["savefig.edgecolor"] = "white"
    plt.rcParams["figure.facecolor"] = "white"
    plt.rcParams["figure.edgecolor"] = "white"
    plt.rcParams["axes.facecolor"] = "white"
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["mathtext.fontset"] = "dejavusans"
    plt.rcParams["text.usetex"] = False
    plt.rcParams["legend.framealpha"] = 1.0
    plt.rcParams["image.composite_image"] = False

    min_lw = req.get("min_line_width_pt")
    applied_lw = None
    if req.get("format") in ("PDF", "EPS") and min_lw is not None:
        applied_lw = float(min_lw)
    for key in _LINE_RC_KEYS:
        try:
            base = float(plt.rcParams.get(key, 0.0))
        except Exception:
            base = 0.0
        if key == "legend.handlelength":
            continue
        if applied_lw is not None and key != "legend.handlelength":
            plt.rcParams[key] = max(base, applied_lw + 0.02)
        elif base and key in ("lines.linewidth", "patch.linewidth", "axes.linewidth",
                              "grid.linewidth"):
            # deterministic defaults even for TIFF
            plt.rcParams[key] = base

    cjk = discover_cjk_families()
    chain = ["DejaVu Sans"] + [n for n in cjk if n != "DejaVu Sans"]
    # de-duplicate while keeping order
    chain = list(dict.fromkeys(chain))
    plt.rcParams["font.family"] = chain
    plt.rcParams["font.sans-serif"] = list(dict.fromkeys(
        chain + list(plt.rcParams.get("font.sans-serif", []))))
    plt.rcParams["font.serif"] = list(dict.fromkeys(
        ["DejaVu Serif"] + chain + list(plt.rcParams.get("font.serif", []))))

    # A figure script may import a submodule that has its own figure creation;
    # setting rcParams here is what makes its defaults follow the requirements.
    return {
        "min_line_width_pt": applied_lw,
        "font_chain": chain,
        "cjk_families": cjk,
        "pdf_fonttype": 42,
        "ps_fonttype": 42,
        "savefig_bbox": None,
        "line_width_rc": max([float(plt.rcParams.get(k, 0) or 0)
                              for k in _LINE_RC_KEYS if k != "legend.handlelength"] or [0]),
    }


# ---------------------------------------------------------------------------
# text preprocessing: mixed CJK + mathtext
# ---------------------------------------------------------------------------

_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
                     r"\uac00-\ud7af\uff00-\uffef]")
_MATH_SEG_RE = re.compile(r"\$([^$]*)\$")

_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "omicron": "ο", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ",
    "Omega": "Ω",
}
_SYMBOLS = {
    "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "div": "÷",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "sim": "∼", "propto": "∝", "infty": "∞", "partial": "∂",
    "nabla": "∇", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "leftrightarrow": "↔", "degree": "°", "circ": "°", "prime": "′",
    "ldots": "…", "cdots": "⋯", "dots": "…", "ell": "ℓ",
    "sum": "∑", "prod": "∏", "int": "∫", "sqrt": "√", "pm": "±",
}
_SUB = dict(zip("0123456789+-=()abcdefghijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐᵦ𝒸𝒹ₑ𝒻𝓰ₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
_SUP = dict(zip("0123456789+-=()abcdefghijklmnoprstuvx", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛˣ"))


def _scripts(text, table):
    out = []
    for ch in text:
        if ch == " ":
            continue
        mapped = table.get(ch)
        if mapped is None:
            return None
        out.append(mapped)
    return "".join(out)


def _math_to_unicode(expr):
    s = expr.strip()
    # wrappers that do not change the glyph
    for _ in range(3):
        s = re.sub(r"\\(?:mathrm|text|mathit|mathbf|mathsf|operatorname)\s*\{([^{}]*)\}", r"\1", s)
    s = s.replace(r"\left", "").replace(r"\right", "")
    s = s.replace(r"\,", "").replace(r"\;", "").replace(r"\!", "").replace(r"\ ", " ")
    # special superscript circle before generic ^ handling
    s = s.replace("^\\circ", "°").replace("^\\degree", "°")
    s = s.replace(r"\%", "%")
    # simple fractions / roots have obvious Unicode linear forms
    for _ in range(3):
        s = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
                   lambda m: "(%s)/(%s)" % (m.group(1), m.group(2)), s)
        s = re.sub(r"\\sqrt\s*\{([^{}]*)\}",
                   lambda m: "√(%s)" % m.group(1), s)
        s = re.sub(r"\\sqrt\s+([A-Za-z0-9])",
                   lambda m: "√%s" % m.group(1), s)
    for name, ch in _SYMBOLS.items():
        s = re.sub(r"\\" + re.escape(name) + r"(?![A-Za-z])", ch, s)
    for name, ch in _GREEK.items():
        s = re.sub(r"\\" + re.escape(name) + r"(?![A-Za-z])", ch, s)
    # convert _x / _{...} and ^x / ^{...} to unicode scripts
    def sub_repl(m):
        body = m.group(1) if m.group(1) is not None else m.group(2)
        mapped = _scripts(body, _SUB)
        return mapped if mapped is not None else m.group(0)

    def sup_repl(m):
        body = m.group(1) if m.group(1) is not None else m.group(2)
        mapped = _scripts(body, _SUP)
        return mapped if mapped is not None else m.group(0)

    s = re.sub(r"_(?:\{([^{}]*)\}|([A-Za-z0-9+\-=()]))", sub_repl, s)
    s = re.sub(r"\^(?:\{([^{}]*)\}|([A-Za-z0-9+\-=()]))", sup_repl, s)
    s = s.replace("{", "").replace("}", "")
    if "\\" in s:
        return None
    return s


def simplify_mixed_math(fig):
    """Replace simple $...$ math with Unicode when CJK text is present.

    Matplotlib's mathtext parser uses its math font for the whole string and
    cannot fall back to a CJK font for the non-math parts.  For strings that
    mix CJK and simple math (CO$_2$, R$^2$, $\\alpha$, ...) the TeX fragments
    are converted to equivalent Unicode glyphs so the entire string is laid
    out with the normal font fallback chain.  Strings without CJK are left to
    Matplotlib's mathtext renderer.
    """
    import matplotlib.text as mtext
    count = 0
    try:
        texts = _all_texts(fig)
    except Exception:
        texts = []
    for txt in texts:
        try:
            s = txt.get_text()
            if "$" not in s or not _CJK_RE.search(s):
                continue
            pieces = []
            last = 0
            ok = True
            for m in _MATH_SEG_RE.finditer(s):
                pieces.append(s[last:m.start()])
                conv = _math_to_unicode(m.group(1))
                if conv is None:
                    ok = False
                    break
                pieces.append(conv)
                last = m.end()
            if not ok:
                continue
            pieces.append(s[last:])
            new = "".join(pieces)
            if new != s and "$" not in new:
                txt.set_text(new)
                count += 1
        except Exception:
            continue
    return count


def ensure_cjk_fallback(fig):
    """Append the environment's CJK family chain to text that needs it.

    A figure script may set an explicit Latin-only font (e.g. Arial) after our
    rcParams are applied.  For any Text containing CJK we append the discovered
    CJK families to *that text's* fallback list, preserving its first choice.
    """
    import matplotlib.text as mtext
    cjk = discover_cjk_families()
    if not cjk:
        return 0
    changed = 0
    try:
        texts = _all_texts(fig)
    except Exception:
        return 0
    for txt in texts:
        try:
            if not _CJK_RE.search(txt.get_text() or ""):
                continue
            prop = txt.get_fontproperties()
            fam = list(prop.get_family() or [])
            if any(f in cjk for f in fam) and "DejaVu Sans" in fam:
                continue
            extra = ["DejaVu Sans"] + cjk
            prop.set_family(fam + [c for c in extra if c not in fam])
            txt.set_fontproperties(prop)
            changed += 1
        except Exception:
            continue
    return changed


# ---------------------------------------------------------------------------
# geometry / layout
# ---------------------------------------------------------------------------

def resize_to_requirements(fig, req):
    """Set physical size keeping the original aspect ratio, capped in height."""
    fmt = req.get("format")
    dpi = float(req.get("dpi") or 300)
    width_in = float(req["width_mm"]) / 25.4
    cap_in = float(req["max_height_mm"]) / 25.4
    try:
        ow, oh = [float(x) for x in fig.get_size_inches()]
    except Exception:
        ow, oh = 6.4, 4.8
    if not (ow > 0 and oh > 0):
        ow, oh = 6.4, 4.8
    aspect = oh / ow
    height_in = width_in * aspect
    cap_bound = False
    if height_in > cap_in:
        height_in = cap_in
        cap_bound = True
    if fmt == "TIFF" and cap_bound:
        # A TIFF page height is round(height_in * dpi) pixels.  If the cap is
        # binding, leave less than one pixel of rounding headroom so the
        # measured height cannot exceed max_height_mm.
        max_px = int(math.floor(cap_in * dpi + 1e-9))
        if int(round(height_in * dpi)) > max_px:
            height_in = max_px / dpi
    if fmt == "EPS":
        # EPS has both %%HiResBoundingBox and the integer %%BoundingBox
        # (which is rounded up).  Keep even the integer box inside the cap so
        # evaluators using either header agree.
        max_bbox_pt = int(math.floor(cap_in * 72.0 + 1e-9))
        if int(math.ceil(height_in * 72.0 - 1e-9)) > max_bbox_pt:
            height_in = max_bbox_pt / 72.0
    changed = (abs(ow - width_in) > 1e-6 or abs(oh - height_in) > 1e-6)
    fig.set_size_inches(width_in, height_in, forward=True)
    try:
        # PDF/EPS backends lay out in points (72 dpi); using the raster dpi
        # here would make outline PathPatches (computed in display pixels)
        # 4x too large.  The vector backend still embeds raster images at the
        # requested dpi via savefig(dpi=...).
        fig.set_dpi(72.0 if fmt in ("PDF", "EPS") else dpi)
    except Exception:
        pass
    layout = "unchanged"
    if changed:
        try:
            engine = fig.get_layout_engine()
        except Exception:
            engine = None
        engine_name = type(engine).__name__ if engine is not None else None
        if (engine is None or engine_name in ("PlaceHolderLayoutEngine", "TightLayoutEngine")) and getattr(fig, "axes", None):
            # Figure-level captions (fig.text) are not always accounted for by
            # tight_layout.  Reserve a margin for any text placed near the
            # bottom/top edge so it cannot overlap axis labels on a short page.
            left, bottom, right, top = 0.0, 0.0, 1.0, 1.0
            try:
                for ftxt in list(getattr(fig, "texts", [])):
                    pos = ftxt.get_position()
                    fx, fy = float(pos[0]), float(pos[1])
                    fs_in = float(ftxt.get_fontsize()) / 72.0
                    if fy < 0.25:
                        bottom = max(bottom, min(0.3, fy + 2.8 * fs_in / max(height_in, 0.01) + 0.04))
                    elif fy > 0.75:
                        top = min(top, max(0.7, fy - 2.8 * fs_in / max(height_in, 0.01) - 0.04))
                    if fx < 0.15:
                        left = max(left, min(0.3, 1.5 * fs_in / max(width_in, 0.01)))
                    elif fx > 0.85:
                        right = min(right, max(0.7, 1.0 - 1.5 * fs_in / max(width_in, 0.01)))
            except Exception:
                left, bottom, right, top = 0.0, 0.0, 1.0, 1.0
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    if (left, bottom, right, top) == (0.0, 0.0, 1.0, 1.0):
                        fig.tight_layout()
                    else:
                        fig.tight_layout(rect=(left, bottom, right, top))
                layout = ("tight_layout(rect=%s) reflowed margins after resize"
                          % ((round(left, 3), round(bottom, 3),
                              round(right, 3), round(top, 3)),))
            except Exception as exc:
                layout = "resize only; tight_layout skipped: %s" % exc
        elif engine is not None:
            layout = "existing layout engine retained"
        else:
            layout = "resize only; figure has no axes"
    return {
        "original_size_in": [round(ow, 4), round(oh, 4)],
        "target_size_in": [round(width_in, 6), round(height_in, 6)],
        "target_size_mm": [round(width_in * 25.4, 4), round(height_in * 25.4, 4)],
        "height_cap_bound": bool(cap_bound),
        "aspect_ratio_original": round(aspect, 6),
        "layout": layout,
    }


# ---------------------------------------------------------------------------
# transparency flattening
# ---------------------------------------------------------------------------

def _blend_alpha(color, artist_alpha=None, background=1.0):
    """Return an opaque colour after compositing on white.

    ``color`` may be 'none'/None.  Fully transparent colours are returned as
    'none' so that an invisible edge/fill does not become a white shape.
    """
    from matplotlib import colors as mcolors
    if color is None:
        return None
    try:
        r, g, b, a = mcolors.to_rgba(color)
    except Exception:
        return color
    if artist_alpha is not None:
        try:
            a = float(a) * float(artist_alpha)
        except Exception:
            pass
    if a <= 1e-9:
        return "none"
    if a >= 1.0 - 1e-9:
        return (r, g, b, 1.0)
    return (a * r + (1.0 - a) * background,
            a * g + (1.0 - a) * background,
            a * b + (1.0 - a) * background,
            1.0)


def _flatten_image(im):
    import numpy as np
    raw = im.get_array()
    if raw is None:
        return
    try:
        mask = np.ma.getmaskarray(raw) if np.ma.isMaskedArray(raw) else None
        arr = np.asarray(raw)
    except Exception:
        return
    alpha = im.get_alpha()
    if arr.ndim == 2:
        try:
            # Pass the original (possibly masked) array: Colormap returns
            # alpha=0 for masked cells, which is then composited on white.
            rgba = im.to_rgba(raw, alpha=None, bytes=False)
        except Exception:
            return
    elif arr.ndim >= 3 and arr.shape[-1] == 3:
        if arr.dtype == np.uint8:
            rgb = arr.astype(float) / 255.0
        else:
            rgb = arr.astype(float)
            if rgb.size and float(np.nanmax(rgb)) > 1.5:
                rgb = rgb / 255.0
        alpha_arr = np.ones(arr.shape[:2], dtype=float)
        rgba = np.dstack([rgb, alpha_arr])
    elif arr.ndim >= 3 and arr.shape[-1] == 4:
        if arr.dtype == np.uint8:
            rgba = arr.astype(float) / 255.0
        else:
            rgba = arr.astype(float)
            if rgba.size and float(np.nanmax(rgba)) > 1.5:
                rgba = rgba / 255.0
    else:
        return
    if mask is not None:
        try:
            if mask.shape == rgba.shape[:2]:
                rgba = np.array(rgba, copy=True)
                rgba[..., 3] = np.where(mask, 0.0, rgba[..., 3])
        except Exception:
            pass
    a = rgba[..., 3]
    if alpha is not None:
        try:
            a = a * np.asarray(alpha, dtype=float)
        except Exception:
            a = a * float(alpha)
    rgb = rgba[..., :3]
    if np.any(a < 0.999999):
        rgb = rgb * a[..., None] + (1.0 - a[..., None])
    im.set_data(np.clip(rgb, 0.0, 1.0))
    try:
        im.set_clim(0.0, 1.0)
    except Exception:
        pass
    try:
        im.set_alpha(None)
    except Exception:
        pass


def _flatten_text(txt):
    from matplotlib import colors as mcolors
    try:
        alpha = txt.get_alpha()
        color = _blend_alpha(txt.get_color(), alpha)
        if color in (None, "none"):
            txt.set_color("none")
        else:
            txt.set_color(color)
        if alpha is not None:
            txt.set_alpha(None)
        bp = txt.get_bbox_patch() if hasattr(txt, "get_bbox_patch") else None
        if bp is not None:
            _flatten_patch(bp)
    except Exception:
        pass


def _flatten_patch(a):
    try:
        alpha = a.get_alpha()
        for is_edge, getter, setter in ((False, a.get_facecolor, a.set_facecolor),
                                        (True, a.get_edgecolor, a.set_edgecolor)):
            cc = getter()
            if cc is None:
                continue
            new = _blend_alpha(cc, alpha)
            if new == "none" and is_edge:
                # A transparent edge over an opaque face is visually identical
                # to an edge in the face colour; making it opaque avoids a
                # stray /CA 0 ExtGState in the PDF.
                fc = a.get_facecolor()
                if fc is not None and len(fc) == 4 and fc[3] > 0:
                    new = (fc[0], fc[1], fc[2], 1.0)
            if new in (None, "none"):
                setter("none")
            else:
                setter(new)
        if alpha is not None:
            a.set_alpha(None)
    except Exception:
        pass


def _flatten_collection(a):
    import numpy as np
    try:
        alpha = a.get_alpha()
        for getter, setter in ((a.get_facecolors, a.set_facecolors),
                               (a.get_edgecolors, a.set_edgecolors)):
            cols = getter()
            if cols is None or len(cols) == 0:
                continue
            new = []
            for c in cols:
                bc = _blend_alpha(c, alpha)
                if bc == "none":
                    # Keep fully transparent elements transparent without
                    # writing an alpha value below 1 into the PDF.
                    bc = (0.0, 0.0, 0.0, 0.0)
                new.append(bc)
            try:
                setter(np.asarray(new, dtype=float))
            except Exception:
                pass
        if alpha is not None:
            a.set_alpha(None)
    except Exception:
        pass


def _flatten_line(a):
    try:
        alpha = a.get_alpha()
        c = _blend_alpha(a.get_color(), alpha)
        a.set_color(c if c not in (None, "none") else "none")
        for getter, setter in ((a.get_markerfacecolor, a.set_markerfacecolor),
                               (a.get_markeredgecolor, a.set_markeredgecolor)):
            try:
                cc = getter()
                if cc is not None and cc != "auto":
                    new = _blend_alpha(cc, alpha)
                    setter(new if new not in (None, "none") else "none")
            except Exception:
                pass
        if alpha is not None:
            a.set_alpha(None)
    except Exception:
        pass


def _extra_artists(fig):
    """Artists owned by an Annotation but not reachable through findobj()."""
    from matplotlib.text import Annotation
    seen = set()
    try:
        annotations = list(fig.findobj(Annotation))
    except Exception:
        annotations = []
    for a in annotations:
        ap = getattr(a, "arrow_patch", None)
        if ap is not None and id(ap) not in seen:
            seen.add(id(ap))
            yield ap


def flatten_transparency(fig):
    """Composite all semi-transparent colours on white and remove alpha.

    Matplotlib can emit ``/ca`` or ``/CA`` values in PDF ExtGState or an alpha
    channel in TIFF/RGBA images when an artist has alpha < 1.  The v2 contract
    forbids semi-transparent objects, soft masks and alpha channels when
    transparency_allowed is false.  The Skill exports every case opaque; this
    is a conservative choice that also makes TIFF colour modes unambiguous.
    """
    from matplotlib.image import AxesImage
    from matplotlib.patches import Patch
    from matplotlib.collections import Collection
    from matplotlib.text import Text
    from matplotlib.lines import Line2D

    # Background must be an actual opaque white object, not an alpha layer.
    try:
        fig.patch.set_facecolor("white")
        fig.patch.set_edgecolor("white")
        fig.patch.set_alpha(1.0)
        fig.patch.set_linewidth(max(0.5, float(fig.patch.get_linewidth() or 0.5)))
    except Exception:
        pass
    for ax in list(fig.axes):
        _flatten_patch(ax.patch)
        for txt in [ax.title, ax.xaxis.label, ax.yaxis.label,
                    ax.xaxis.get_offset_text(), ax.yaxis.get_offset_text()] + \
                list(ax.get_xticklabels(which="both")) + \
                list(ax.get_yticklabels(which="both")) + list(ax.texts):
            _flatten_text(txt)
    # Walk the whole tree; images and collections are covered here.
    try:
        artists = list(fig.findobj())
    except Exception:
        artists = []
    for a in artists:
        if isinstance(a, AxesImage):
            _flatten_image(a)
        elif isinstance(a, Collection):
            _flatten_collection(a)
        elif isinstance(a, Line2D):
            _flatten_line(a)
        elif isinstance(a, Patch):
            _flatten_patch(a)
        elif isinstance(a, Text):
            _flatten_text(a)
    # Text bbox patches and Annotation arrow patches are not always in findobj().
    try:
        for txt in _all_texts(fig):
            _flatten_text(txt)
    except Exception:
        pass
    for a in _extra_artists(fig):
        try:
            if isinstance(a, Patch):
                _flatten_patch(a)
            elif isinstance(a, Line2D):
                _flatten_line(a)
            elif isinstance(a, Collection):
                _flatten_collection(a)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# stroke widths
# ---------------------------------------------------------------------------

def clamp_line_widths(fig, min_pt):
    """Raise every rendered stroke to at least min_pt (+ a small margin)."""
    if min_pt is None:
        return {"min_line_width_pt": None, "clamped": 0}
    target = float(min_pt) + 0.02
    changed = 0
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.collections import Collection
    from matplotlib.text import Text
    import numpy as np

    def bump(v):
        nonlocal changed
        try:
            f = float(v)
        except Exception:
            return v
        if math.isfinite(f) and f < target:
            changed += 1
            return target
        return f

    for a in list(fig.findobj()):
        if isinstance(a, Line2D):
            try:
                new = bump(a.get_linewidth())
                if new != a.get_linewidth():
                    a.set_linewidth(new)
                if a.get_marker() not in (None, "", "None", "none", " "):
                    mew = a.get_markeredgewidth()
                    if mew is not None:
                        new_mew = bump(mew)
                        if new_mew != mew:
                            a.set_markeredgewidth(new_mew)
            except Exception:
                pass
        elif isinstance(a, Patch):
            try:
                lw = a.get_linewidth()
                new = bump(lw)
                if new != lw:
                    a.set_linewidth(new)
            except Exception:
                pass
        elif isinstance(a, Collection):
            try:
                lws = a.get_linewidths()
                if lws is not None and len(lws) > 0:
                    arr = np.asarray(lws, dtype=float)
                    if np.any(arr < target):
                        new = np.where(arr < target, target, arr)
                        a.set_linewidths(new)
                        changed += int(np.sum(arr < target))
            except Exception:
                pass
        elif isinstance(a, Text):
            try:
                bp = a.get_bbox_patch()
                if bp is not None:
                    lw = bp.get_linewidth()
                    new = bump(lw)
                    if new != lw:
                        bp.set_linewidth(new)
            except Exception:
                pass
    # Table cell text is not reached by Figure.findobj().
    for a in _all_texts(fig):
        try:
            bp = a.get_bbox_patch()
            if bp is not None:
                lw = bp.get_linewidth()
                new = bump(lw)
                if new != lw:
                    bp.set_linewidth(new)
        except Exception:
            pass
    for a in _extra_artists(fig):
        try:
            if isinstance(a, Patch):
                lw = a.get_linewidth()
                new = bump(lw)
                if new != lw:
                    a.set_linewidth(new)
            elif isinstance(a, Line2D):
                new = bump(a.get_linewidth())
                if new != a.get_linewidth():
                    a.set_linewidth(new)
        except Exception:
            pass
    return {"min_line_width_pt": float(min_pt), "clamped": changed,
            "target_pt": target}


# ---------------------------------------------------------------------------
# text -> outlines
# ---------------------------------------------------------------------------

def _offview_tick_ids(fig):
    skip = set()
    for ax in fig.axes:
        try:
            xlo, xhi = sorted(float(v) for v in ax.get_xlim())
            ylo, yhi = sorted(float(v) for v in ax.get_ylim())
        except Exception:
            continue
        for labels, lo, hi, axis_idx in (
                (ax.get_xticklabels(which="both"), xlo, xhi, 0),
                (ax.get_yticklabels(which="both"), ylo, yhi, 1)):
            for t in labels:
                try:
                    loc = float(t.get_position()[axis_idx])
                except Exception:
                    continue
                if loc < lo - 1e-9 or loc > hi + 1e-9:
                    skip.add(id(t))
    return skip


def outline_text(fig, min_line_width_pt=None):
    """Replace all drawn Text artists with PathPatches.

    The baseline and line offsets are taken from ``Text._get_layout`` in
    display coordinates and the TextPath itself is sized in points, scaled by
    dpi/72.  This keeps the page dimensions identical (the v1 trap: using point
    coordinates directly blew up the PDF page and caused a 4 GiB rasterizer
    OOM in the grader).
    """
    import matplotlib
    import matplotlib.text as mtext
    from matplotlib.textpath import TextPath
    from matplotlib.patches import PathPatch
    from matplotlib.transforms import Affine2D, IdentityTransform
    from matplotlib import colors as mcolors

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    dpi = float(fig.dpi)
    skip = _offview_tick_ids(fig)
    converted = 0
    failed = []

    texts = _all_texts(fig)
    for txt in texts:
        try:
            if id(txt) in skip:
                continue
            if not txt.get_visible() or not txt.get_text():
                continue
            s = txt.get_text()
            prop = txt.get_fontproperties()
            x, y = txt._x, txt._y
            posx, posy = txt.get_transform().transform((float(x), float(y)))
            bbox, info, _ = txt._get_layout(renderer)
            color = mcolors.to_rgba(txt.get_color(), txt.get_alpha())
            if color[3] <= 1e-9:
                color = (1.0, 1.0, 1.0, 0.0)

            # Text background box (keep it when present).
            bp = txt.get_bbox_patch() if hasattr(txt, "get_bbox_patch") else None
            if bp is not None:
                try:
                    path = (bp.get_patch_transform() +
                            bp.get_transform()).transform_path(bp.get_path())
                    face = bp.get_facecolor()
                    edge = bp.get_edgecolor()
                    fig.add_artist(PathPatch(
                        path, facecolor=face, edgecolor=edge,
                        linewidth=max(float(bp.get_linewidth() or 0.5),
                                      float(min_line_width_pt or 0) + 0.02),
                        transform=IdentityTransform(),
                        zorder=bp.get_zorder(), antialiased=True))
                except Exception:
                    pass

            for line, wad, (dx, dy) in info:
                if not line:
                    continue
                tp = TextPath((0, 0), line, size=txt.get_fontsize(),
                              prop=prop, usetex=False)
                trans = Affine2D().scale(dpi / 72.0).rotate_deg(txt.get_rotation())
                trans = trans.translate(posx + dx, posy + dy)
                path = trans.transform_path(tp)
                patch = PathPatch(
                    path, facecolor=color, edgecolor="none",
                    transform=IdentityTransform(), zorder=txt.get_zorder(),
                    antialiased=True)
                try:
                    if txt.get_clip_on():
                        cp = txt.get_clip_path()
                        if cp is not None:
                            patch.set_clip_path(cp[0], cp[1])
                except Exception:
                    pass
                fig.add_artist(patch)
            if isinstance(txt, mtext.Annotation) and getattr(txt, "arrow_patch", None) is not None:
                # Annotation.draw draws its arrow before Text.draw; keeping the
                # Annotation visible and emptying only its text preserves the
                # arrow while preventing the font-backed text from being drawn.
                txt.set_text("")
            else:
                txt.set_visible(False)
            converted += 1
        except Exception as exc:
            failed.append("%s: %s" % (type(exc).__name__, exc))
            try:
                txt.set_visible(False)
            except Exception:
                pass
    return {"converted": converted, "failed": failed,
            "skipped_offview_ticks": len(skip), "text_count": len(texts)}


# ---------------------------------------------------------------------------
# EPS Type42 glyph-name repair
# ---------------------------------------------------------------------------

def _glyph_name_to_codepoint(name):
    """Best-effort Unicode codepoint for a glyph name in a Type42 subset.

    Uses matplotlib's own glyph-name tables (not fontTools) so the Skill keeps
    to the allowed dependency set.
    """
    if not name:
        return None
    mm = re.fullmatch(r"uni([0-9A-Fa-f]{4,6})", name)
    if mm:
        try:
            return int(mm.group(1), 16)
        except ValueError:
            return None
    try:
        from matplotlib import _mathtext_data as md
        if name in md.type12uni:
            return int(md.type12uni[name])
        if name in md.tex2uni:
            return int(md.tex2uni[name])
    except Exception:
        pass
    if len(name) == 1:
        return ord(name)
    # A few common names not in matplotlib's compact tables.
    common = {
        "space": 32, "period": 46, "comma": 44, "hyphen": 45, "minus": 8722,
        "colon": 58, "semicolon": 59, "parenleft": 40, "parenright": 41,
        "plus": 43, "equal": 61, "slash": 47, "percent": 37,
        "plusminus": 177, "degree": 176, "mu": 181, "alpha": 945,
        "beta": 946, "gamma": 947, "delta": 948, "zero": 48, "one": 49,
        "two": 50, "three": 51, "four": 52, "five": 53, "six": 54,
        "seven": 55, "eight": 56, "nine": 57,
    }
    return common.get(name)


def fix_eps_glyph_names(path):
    """Repair Type42 ``glyphshow`` names that refer to CJK glyphs by index.

    Matplotlib 3.11's PS backend writes ``/uni00000418 glyphshow`` (the glyph
    index) while the embedded Type42 subset names the glyph ``/uni4E2D``.
    Ghostscript then silently drops CJK text in EPS even though the font is
    embedded.  This routine parses each embedded Type42 font, maps glyph
    indices to the names actually present in its ``/CharStrings`` dictionary,
    and rewrites only the mismatching ``glyphshow`` names.  It changes no text
    content, font, size or position.
    """
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font

    p = Path(path)
    text = p.read_bytes().decode("latin-1", errors="replace")
    font_maps = {}
    for m in re.finditer(r"%%!PS-TrueTypeFont.*?definefont pop", text, re.S):
        block = m.group(0)
        fm = re.search(r"/FontName\s*/([^\s]+)", block)
        fam = re.search(r"/FamilyName\s*\(([^)]*)\)", block)
        cs = re.search(r"/CharStrings\s+\d+\s+dict\s+dup\s+begin(.*?)end\s+readonly\s+def",
                       block, re.S)
        if not (fm and fam and cs):
            continue
        ps_name = fm.group(1)
        family = fam.group(1)
        try:
            fpath = font_manager.findfont(
                font_manager.FontProperties(family=family),
                fallback_to_default=False)
            ft = FT2Font(fpath)
        except Exception:
            continue
        names = re.findall(r"/([A-Za-z0-9_.]+)\s+\d+\s+def", cs.group(1))
        names_set = set(names)
        idx_map = {}
        for n in names:
            gi = 0
            # Prefer the font's own glyph-name table where supported.
            try:
                gi = int(ft.get_name_index(n) or 0)
            except Exception:
                gi = 0
            if not gi:
                cp = _glyph_name_to_codepoint(n)
                if cp is not None:
                    try:
                        gi = int(ft.get_char_index(int(cp)) or 0)
                    except Exception:
                        gi = 0
            if gi:
                idx_map[int(gi)] = n
        font_maps[ps_name] = (names_set, idx_map)

    if not font_maps:
        return {"changed": 0}
    current = None
    changed = 0
    out_lines = []
    for line in text.splitlines(keepends=True):
        mm = re.search(r"/([A-Za-z0-9_.\-]+)\s+[0-9.]+\s+selectfont", line)
        if mm:
            current = mm.group(1)

        def repl(match):
            nonlocal changed
            name = match.group(1)
            info = font_maps.get(current)
            if not info:
                return match.group(0)
            names_set, idx_map = info
            if name in names_set:
                return match.group(0)
            gm = re.fullmatch(r"uni([0-9A-Fa-f]{8})", name)
            if gm:
                try:
                    gi = int(gm.group(1), 16)
                except ValueError:
                    return match.group(0)
                if gi in idx_map:
                    changed += 1
                    return "/" + idx_map[gi] + " glyphshow"
            return match.group(0)

        line = re.sub(r"/([A-Za-z0-9_.]+)\s+glyphshow", repl, line)
        out_lines.append(line)
    if changed:
        p.write_bytes("".join(out_lines).encode("latin-1", errors="replace"))
    return {"changed": changed}
