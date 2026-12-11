# GitAffinity brand assets

Approved logo: the overlapping blue and purple diamonds with the Git branching symbol and
code brackets. The vector files are traced from the approved artwork in `source/`, with
no redesign. Regenerate everything with:

```sh
uv run --no-project --with numpy --with pillow --with scipy --with vtracer --with cairosvg \
  python scripts/build_brand_assets.py
```

| File | Use |
|---|---|
| `gitaffinity-mark.svg` | Symbol only, transparent: favicons, app icons, compact layouts |
| `gitaffinity-wordmark-light.svg` / `png/gitaffinity-wordmark-light.png` | Full wordmark for light backgrounds, colours as approved ("Git" `#08182D`, "Affinity" `#0354EF`) |
| `gitaffinity-wordmark-dark.svg` / `png/gitaffinity-wordmark-dark.png` | Full wordmark for dark backgrounds ("Git" `#F3F5FA`, "Affinity" `#3D7BFF`, same hue, lighter for contrast) |
| `png/gitaffinity-mark-512.png` | 512×512 symbol: **GitHub OAuth application icon** |
| `png/gitaffinity-mark-{16,32,48,180,192}.png`, `favicon.ico` | Favicons and touch/app icons |
| `png/og-image.png` | 1200×630 social sharing card |
| `source/` | The approved artwork (raster originals) |

**Colours:**

- **Symbol:** purple `#6A3CEB`, blue `#0192FD`, overlap shaded from `#2846C1` to
  `#373AC2`, glyphs white.
- **Site accents** (lightened for contrast on the dark theme): blue `#3D7BFF` and purple
  `#8B6CF2`.

**Web copies:** the build script writes the files the site serves to `frontend/public/`
(`favicon.svg`, `favicon.ico`, `apple-touch-icon.png` and `brand/`).
