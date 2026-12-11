"""Build the GitAffinity brand assets from the approved logo images.

The approved artwork (`branding/source/`) is traced, not redrawn: each colour layer is
separated by nearest-colour classification and vectorised with vtracer (binary spline
mode), then stacked in the original order (blue, purple, overlap, white glyphs). Text is
traced the same way from the approved wordmark, so no font is needed.

    uv run --no-project --with numpy --with pillow --with scipy --with vtracer \\
        --with cairosvg python scripts/build_brand_assets.py
"""

from __future__ import annotations

import io
import re
import tempfile
from pathlib import Path

import cairosvg
import numpy as np
import vtracer
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "branding" / "source"
OUT = ROOT / "branding"
PUBLIC = ROOT / "frontend" / "public"

PURPLE = "#6A3CEB"
BLUE = "#0192FD"
OVER_TOP, OVER_BOTTOM = "#2945C0", "#3A3AC2"  # the overlap's own top-to-bottom shading
RING_BLUE = "#0466DC"  # the blue edge seen through the right-hand node
TEXT_DARK = "#08182D"  # "Git" on light backgrounds (as approved)
TEXT_BLUE = "#0354EF"  # "Affinity" (as approved)
TEXT_LIGHT = "#F3F5FA"  # "Git" on dark backgrounds
TEXT_BLUE_ON_DARK = "#3D7BFF"  # "Affinity" on dark: same hue, lighter for contrast
DARK_BG = "#0B0F17"  # the site's background
SVG_NS = "http://www.w3.org/2000/svg"


def _rgb(h: str) -> np.ndarray:
    return np.array([int(h[i : i + 2], 16) for i in (1, 3, 5)], float)


def classify(img: np.ndarray, palette: dict[str, str]) -> dict[str, np.ndarray]:
    names = list(palette)
    cols = np.stack([_rgb(palette[n]) for n in names])
    d = ((img[..., None, :] - cols[None, None]) ** 2).sum(-1)
    lab = d.argmin(-1)
    # Anti-aliased edge pixels (far from every palette colour) take the label of the
    # nearest confident pixel, so blended edges are not misread as a third colour.
    unsure = d.min(-1) > 90**2
    if unsure.any():
        _, (iy, ix) = ndimage.distance_transform_edt(unsure, return_indices=True)
        lab = lab[iy, ix]
    return {n: lab == i for i, n in enumerate(names)}


def trace(mask: np.ndarray, *, speckle: int = 8) -> str:
    """Path data for a boolean mask (black = shape)."""
    im = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8)).convert("RGB")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp, "m.png"), Path(tmp, "m.svg")
        im.save(src)
        cfg = vtracer.Config.bw()
        cfg.filter_speckle = speckle
        cfg.corner_threshold = 60
        cfg.length_threshold = 4.0
        cfg.splice_threshold = 45
        cfg.path_precision = 2
        cfg.convert_file(str(src), str(dst))
        svg = dst.read_text()
    parts = []
    for m in re.finditer(
        r'<path d="([^"]+)"[^>]*?(?:transform="translate\(([-\d.]+),([-\d.]+)\)")?', svg
    ):
        d, tx, ty = m.group(1), m.group(2), m.group(3)
        parts.append((d, float(tx or 0), float(ty or 0)))
    out = []
    for d, tx, ty in parts:
        out.append(_translate(d, tx, ty) if (tx or ty) else d)
    return " ".join(out)


def _translate(d: str, tx: float, ty: float) -> str:
    """Apply a translation to absolute path coordinates (vtracer emits M/L/C/Z only)."""
    toks = re.findall(r"[MLCZmlcz]|-?\d*\.?\d+", d)
    out, i, cmd = [], 0, ""
    while i < len(toks):
        t = toks[i]
        if t.isalpha():
            cmd = t
            out.append(t)
            i += 1
            continue
        x, y = float(toks[i]), float(toks[i + 1])
        if cmd.isupper():
            x, y = x + tx, y + ty
        out.append(f"{x:.1f} {y:.1f}")
        i += 2
    return " ".join(out)


# --- symbol ------------------------------------------------------------------------------


def symbol_layers() -> tuple[list[tuple[str, str]], tuple[int, int, int, int]]:
    img = np.asarray(Image.open(SRC / "gitaffinity-icon.png").convert("RGB")).astype(float)
    m = classify(
        img,
        {
            "white": "#FFFFFF",
            "purple": PURPLE,
            "blue": BLUE,
            "over_t": OVER_TOP,
            "over_b": OVER_BOTTOM,
            "ring": RING_BLUE,
        },
    )
    over = m["over_t"] | m["over_b"]
    global OVER_STOPS
    oy = np.where(over.any(1))[0]
    band = max(1, (oy.max() - oy.min()) // 10)
    top = np.median(img[oy.min() : oy.min() + band][over[oy.min() : oy.min() + band]], axis=0)
    bot = np.median(img[oy.max() - band : oy.max()][over[oy.max() - band : oy.max()]], axis=0)
    OVER_STOPS = (int(oy.min()), int(oy.max()), _hex(top), _hex(bot))
    colored = m["purple"] | m["blue"] | over | m["ring"]
    silhouette = ndimage.binary_fill_holes(ndimage.binary_closing(colored, iterations=2))
    glyphs = m["white"] & silhouette
    glyphs = ndimage.binary_opening(glyphs, iterations=1)
    # Under the white strokes, each colour is extended to the nearest coloured pixel,
    # so the layers meet where they meet in the artwork and ring centres keep their
    # own colours (no hole filling).
    code = np.select([m["purple"], over, m["blue"], m["ring"]], [1, 2, 3, 4], 0)
    _, (iy, ix) = ndimage.distance_transform_edt(code == 0, return_indices=True)
    under = np.where(silhouette, code[iy, ix], 0)
    purple_layer = (under == 1) | (under == 2) | (under == 4)
    over_layer = (under == 2) | (under == 4)
    ring_layer = ndimage.binary_opening(under == 4, iterations=2)
    ys, xs = np.where(silhouette)
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    layers = [
        (BLUE, trace(silhouette)),
        (PURPLE, trace(purple_layer)),
        ("url(#ga-overlap)", trace(over_layer)),
        (RING_BLUE, trace(ring_layer)),
        ("#FFFFFF", trace(glyphs, speckle=4)),
    ]
    return layers, bbox


OVER_STOPS: tuple[int, int, str, str] = (0, 1, OVER_TOP, OVER_BOTTOM)


def _hex(c: np.ndarray) -> str:
    return "#" + "".join(f"{round(float(v)):02X}" for v in c)


def _defs(_y0: float = 0, _y1: float = 0) -> str:
    """The overlap's subtle vertical shading, measured from the approved artwork."""
    y0, y1, top, bot = OVER_STOPS
    return (
        f'<defs><linearGradient id="ga-overlap" gradientUnits="userSpaceOnUse" x1="0" y1="{y0}" '
        f'x2="0" y2="{y1}"><stop offset="0" stop-color="{top}"/>'
        f'<stop offset="1" stop-color="{bot}"/></linearGradient></defs>'
    )


def symbol_svg(
    layers: list[tuple[str, str]], bbox: tuple[int, int, int, int], pad: float = 0.04
) -> str:
    x0, y0, x1, y1 = bbox
    w, h = x1 - x0, y1 - y0
    side = max(w, h) * (1 + 2 * pad)
    vx, vy = x0 + w / 2 - side / 2, y0 + h / 2 - side / 2
    body = "".join(f'<path fill="{c}" fill-rule="evenodd" d="{d}"/>' for c, d in layers)
    return (
        f'<svg xmlns="{SVG_NS}" viewBox="{vx:.1f} {vy:.1f} {side:.1f} {side:.1f}" '
        f'role="img" aria-label="GitAffinity">{_defs(y0, y1)}<title>GitAffinity</title>'
        f"{body}</svg>\n"
    )


# --- wordmark ----------------------------------------------------------------------------


def wordmark_text() -> tuple[
    str, str, tuple[float, float, float, float], tuple[int, int, int, int]
]:
    """Traced "Git" and "Affinity" paths, the text bbox, and the icon bbox in the wordmark."""
    img = np.asarray(Image.open(SRC / "gitaffinity-wordmark.png").convert("RGB")).astype(float)
    m = classify(
        img,
        {
            "white": "#FFFFFF",
            "dark": TEXT_DARK,
            "blue": TEXT_BLUE,
            "purple": PURPLE,
            "lblue": BLUE,
            "over": OVER_TOP,
        },
    )
    nonwhite = ~m["white"]
    cols = np.where(ndimage.binary_opening(nonwhite, iterations=2).any(0))[0]
    gaps = np.where(np.diff(cols) > 20)[0]
    icon_end = cols[gaps[0]]  # first big gap separates the symbol from the text
    text_mask = np.zeros_like(nonwhite)
    text_mask[:, icon_end + 10 :] = True
    dark = ndimage.binary_opening(m["dark"] & text_mask, iterations=1)
    blue = ndimage.binary_opening((m["blue"] | m["lblue"] | m["over"]) & text_mask, iterations=1)
    icon = nonwhite.copy()
    icon[:, icon_end + 10 :] = False
    iy, ix = np.where(ndimage.binary_opening(icon, iterations=2))
    ty, tx = np.where(dark | blue)
    return (
        trace(dark),
        trace(blue),
        (float(tx.min()), float(ty.min()), float(tx.max()), float(ty.max())),
        (int(ix.min()), int(iy.min()), int(ix.max()), int(iy.max())),
    )


def wordmark_svg(
    sym_layers, sym_bbox, git_d, aff_d, text_bbox, icon_bbox, git_fill, aff_fill
) -> str:
    sx0, sy0, _sx1, sy1 = sym_bbox
    ix0, iy0, _ix1, iy1 = icon_bbox
    scale = (iy1 - iy0) / (sy1 - sy0)  # place the high-resolution symbol where it sits
    _tx0, ty0, tx1, ty1 = text_bbox
    left, top = ix0, min(iy0, ty0)
    right, bottom = tx1, max(iy1, ty1)
    pad = (bottom - top) * 0.06
    width, height = right - left + 2 * pad, bottom - top + 2 * pad
    vb = f"{left - pad:.1f} {top - pad:.1f} {width:.1f} {height:.1f}"
    sym = "".join(f'<path fill="{c}" fill-rule="evenodd" d="{d}"/>' for c, d in sym_layers)
    tr = f"translate({ix0 - sx0 * scale:.2f} {iy0 - sy0 * scale:.2f}) scale({scale:.5f})"
    return (
        f'<svg xmlns="{SVG_NS}" viewBox="{vb}" role="img" aria-label="GitAffinity">'
        f'{_defs(sy0, sy1)}<title>GitAffinity</title><g transform="{tr}">{sym}</g>'
        f'<path fill="{git_fill}" fill-rule="evenodd" d="{git_d}"/>'
        f'<path fill="{aff_fill}" fill-rule="evenodd" d="{aff_d}"/></svg>\n'
    )


# --- rasters -----------------------------------------------------------------------------


def png(
    svg: str, size: int, path: Path, *, height: int | None = None, bg: str | None = None
) -> None:
    data = cairosvg.svg2png(
        bytestring=svg.encode(), output_width=size, output_height=height, background_color=bg
    )
    path.write_bytes(data)


def og_image(wordmark_dark: str, path: Path) -> None:
    """1200x630 social card: the site's dark background and the wordmark, nothing else."""
    w, h = 1200, 630
    logo = Image.open(
        io.BytesIO(cairosvg.svg2png(bytestring=wordmark_dark.encode(), output_width=860))
    )
    card = Image.new("RGBA", (w, h), DARK_BG)
    card.alpha_composite(logo, ((w - logo.width) // 2, (h - logo.height) // 2))
    card.convert("RGB").save(path, optimize=True)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "png").mkdir(exist_ok=True)
    PUBLIC.mkdir(parents=True, exist_ok=True)
    layers, bbox = symbol_layers()
    mark = symbol_svg(layers, bbox)
    git_d, aff_d, text_bbox, icon_bbox = wordmark_text()
    light = wordmark_svg(layers, bbox, git_d, aff_d, text_bbox, icon_bbox, TEXT_DARK, TEXT_BLUE)
    dark = wordmark_svg(
        layers, bbox, git_d, aff_d, text_bbox, icon_bbox, TEXT_LIGHT, TEXT_BLUE_ON_DARK
    )
    files = {
        "gitaffinity-mark.svg": mark,
        "gitaffinity-wordmark-light.svg": light,  # for light backgrounds (as approved)
        "gitaffinity-wordmark-dark.svg": dark,  # for dark backgrounds
    }
    for name, svg in files.items():
        (OUT / name).write_text(svg)
    for size in (16, 32, 48, 180, 192, 512):
        png(mark, size, OUT / "png" / f"gitaffinity-mark-{size}.png")
    png(light, 1200, OUT / "png" / "gitaffinity-wordmark-light.png")
    png(dark, 1200, OUT / "png" / "gitaffinity-wordmark-dark.png")
    og_image(dark, OUT / "png" / "og-image.png")
    ico = [Image.open(OUT / "png" / f"gitaffinity-mark-{s}.png") for s in (16, 32, 48)]
    ico[2].save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)], append_images=ico[:2])
    # Web copies (served from / by Vite and the API's static handler).
    brand = PUBLIC / "brand"
    brand.mkdir(exist_ok=True)
    (PUBLIC / "favicon.svg").write_text(mark)
    (PUBLIC / "favicon.ico").write_bytes((OUT / "favicon.ico").read_bytes())
    (PUBLIC / "apple-touch-icon.png").write_bytes(
        (OUT / "png" / "gitaffinity-mark-180.png").read_bytes()
    )
    (brand / "gitaffinity-mark.svg").write_text(mark)
    (brand / "gitaffinity-wordmark-dark.svg").write_text(dark)
    (brand / "icon-192.png").write_bytes((OUT / "png" / "gitaffinity-mark-192.png").read_bytes())
    (brand / "icon-512.png").write_bytes((OUT / "png" / "gitaffinity-mark-512.png").read_bytes())
    # site.webmanifest is hand-written in frontend/public and references icon-192/512.
    (brand / "og-image.png").write_bytes((OUT / "png" / "og-image.png").read_bytes())
    for name in files:
        print(name, len(files[name]) // 1024, "KiB")


if __name__ == "__main__":
    main()
