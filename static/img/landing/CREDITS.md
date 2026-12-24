# Landing page images

- `themes/<slug>.webp` (desktop, 1280x800) and `themes/<slug>-m.webp` (phone, 540x1080): captures of
  `/preview/<slug>/?embed=1`, the demo portfolio of each Video Editor theme. Recapture them when a theme's
  look changes, and add both files plus the slug in `core/landing.py` (THEME_SHOTS) for a new theme.
- `after.webp`: the opening of the Minimal Gallery theme, wider (1500x844), for the before/after slider.
- `still-N.webp` / `reel-N.webp`: smaller crops of `../themes/minimal_gallery/still-0N.webp`
  (Unsplash License, sources in that folder's CREDITS.md).
- `og-en.jpg` / `og-ar.jpg`: the 1200x630 picture shown when the landing page is shared.
