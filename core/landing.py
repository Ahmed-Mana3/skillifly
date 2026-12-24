"""Data for the public landing page (/ and /ar/) that is shared by both languages."""
from django.db.models import F

from .models import Theme

# Video Editor themes with captures in static/img/landing/themes/ (<slug>.webp + <slug>-m.webp).
# A theme missing from this list still works everywhere else; it just isn't in the landing gallery.
THEME_SHOTS = frozenset({
    'animated', 'animated_dark', 'categories', 'categories_white', 'creative', 'creative_white',
    'crimson', 'cyan', 'editorial_studio', 'kinetic', 'minimal', 'minimal_gallery', 'monochrome',
    'pro', 'space', 'yellow',
})

# Looks offered in the hero's "this is your portfolio" preview, best first. They all print the
# owner's name large, which is the point: the visitor sees their own name in a finished portfolio.
NAME_PREVIEW_THEMES = ('minimal_gallery', 'kinetic', 'space', 'animated_dark', 'monochrome')


def theme_slug(name):
    return name.lower().replace('-', '_').replace(' ', '_')


def video_themes():
    """Every Video Editor theme that has captures, in the order of the themes page."""
    rows = (Theme.objects.filter(category__name__iexact='Video Editor')
            .order_by(F('display_order').asc(nulls_last=True), 'id').values_list('name', flat=True))
    themes, seen = [], set()
    for name in rows:
        slug = theme_slug(name)
        if slug in THEME_SHOTS and slug not in seen:
            seen.add(slug)
            themes.append({
                'slug': slug, 'name': name,
                'shot': f'img/landing/themes/{slug}.webp',
                'shot_phone': f'img/landing/themes/{slug}-m.webp',
            })
    return themes


def name_preview_themes(themes):
    """The hero preview's looks, limited to themes this site really has."""
    by_slug = {t['slug']: t for t in themes}
    return [by_slug[s] for s in NAME_PREVIEW_THEMES if s in by_slug]
