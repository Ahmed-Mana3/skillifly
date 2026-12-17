"""Client side of Skillifly: the video explorer and free edits.

Clients come to find an editor whose *style* fits what they are making, so the
client dashboard is built around real videos rather than profile cards:

- ``video_feed`` turns the projects of every showcased editor (the same people
  /hire/ and /examples/ list) into playable cards, tagged with a format (reel /
  long) and editing styles guessed from the title, description and category.
- Free edits (``core.models.FreeEdit``) are granted by the team from
  /manage/free-edits/ and spent by the client on any Skillifly editor.

Views live in core/views.py; this module holds the rules so both languages and
the manage page agree.
"""
import re
from datetime import timedelta

from django.db import transaction
from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils import timezone

from core.models import CustomUser, FreeEdit, Project, Video

# ── Editing styles ──────────────────────────────────────────────────────────
# (key, English label, Arabic label, lucide icon, pattern). A video can carry
# several styles. Latin words are matched on word boundaries so "ad" doesn't
# match "shadow"; Arabic words are matched as substrings (prefixes like ال).
STYLES = [
    ('ads', 'Ads & brand videos', 'إعلانات وفيديوهات براندات', 'megaphone',
     r'\b(ads?|advert\w*|commercials?|promos?|promotional|brand\w*|products?|campaigns?|company|corporate|clinics?|'
     r'real estate|ugc|medical|dent\w*|doctors?)\b|إعلان|اعلان|ترويج|برومو|براند|منتج|شركة|مصنع|عيادة|حملة|عقار|طبي|أسنان|اسنان'),
    ('creator', 'YouTube & creator content', 'يوتيوب وصناع محتوى', 'monitor-play',
     r'\b(youtube|vlogs?|tiktok|content creators?|influencers?)\b|يوتيوب|صانع المحتو|صناع المحتو|تيك توك|فلوج'),
    ('motion', 'Motion graphics', 'موشن جرافيك', 'sparkles',
     r'\b(motion|animat\w*|2d|3d|after effects|vfx|kinetic|typography|logo reveal)\b|موشن|انيميشن|أنيميشن|رسوم متحركة|جرافيك'),
    ('podcast', 'Podcasts & interviews', 'بودكاست ومقابلات', 'mic',
     r'\b(podcasts?|interviews?|talk show|talking head)\b|بودكاست|بودكاستات|مقابلة|حوار|لقاء'),
    ('story', 'Storytelling & documentary', 'قصصي ووثائقي', 'clapperboard',
     r'\b(documentar\w*|story\w*|short films?|films?|cinematic|narrative|trailers?)\b|وثائقي|فيلم|قصة|قصص|سينمائي|تريلر'),
    ('education', 'Educational & explainers', 'تعليمي وشرح', 'graduation-cap',
     r'\b(tutorials?|courses?|educational|lessons?|explainers?|how to|introduction videos?)\b|شرح|تعليمي|كورس|دورة|درس'),
    ('music', 'Music videos', 'فيديو كليب', 'music',
     r'\b(music videos?|songs?)\b|كليب|أغنية|اغنية|موسيقى'),
    ('events', 'Events & weddings', 'مناسبات وأفراح', 'party-popper',
     r'\b(weddings?|events?|conferences?|concerts?|ceremon\w*|highlights?)\b|فرح|زفاف|حفل|مؤتمر|مناسبة'),
    ('ai', 'AI video', 'فيديو بالذكاء الاصطناعي', 'bot',
     r'\b(ai|a\.i\.|artificial intelligence|generative|midjourney|runway|sora)\b|ذكاء اصطناعي'),
]
STYLE_KEYS = [s[0] for s in STYLES]
_STYLE_RES = [(key, re.compile(pattern, re.I)) for key, _en, _ar, _icon, pattern in STYLES]

FORMATS = ('reel', 'long')

#: Videos per page on the explorer.
PAGE_SIZE = 24


def style_label(key, arabic=False):
    for k, en, ar, _icon, _p in STYLES:
        if k == key:
            return ar if arabic else en
    return key


def detect_styles(*texts):
    """Style keys for a video, in STYLES order."""
    blob = ' '.join(t for t in texts if t)
    if not blob:
        return []
    return [key for key, rx in _STYLE_RES if rx.search(blob)]


# ── Video feed ──────────────────────────────────────────────────────────────

_HTTP_RE = re.compile(r'^https?://[^\s"<>]+$', re.I)


def _https(url):
    return url if url and url.startswith('https://') and _HTTP_RE.match(url) else ''


def _thumb(project, video):
    if project.image:
        return reverse('image_thumb', args=[project.image.name, 640])
    if video is not None and video.thumbnail_url:
        return video.thumbnail_url
    if project.youtube_id:
        return f'https://i.ytimg.com/vi/{project.youtube_id}/hqdefault.jpg'
    return ''


def _avatar(profile):
    picture = getattr(profile, 'picture', None)
    if picture:
        return reverse('image_thumb', args=[picture.name, 96])
    return ''


def video_feed(editor_cards, arabic=False):
    """Every playable video of the given editors, interleaved so no one editor floods the page.

    ``editor_cards`` come from ``core.views._build_editor_cards`` and are taken
    in the order given (best rated first): the feed deals one video from each
    editor in turn, each editor's videos in their own portfolio order.
    """
    if not editor_cards:
        return []
    by_user = {c['user'].id: c for c in editor_cards}
    projects = (
        Project.objects.filter(user_id__in=by_user)
        .select_related('category')
        .prefetch_related(Prefetch(
            'videos', queryset=Video.objects.filter(status='ready', storage='stream').order_by('-updated_at'), to_attr='ready_videos'))
        .order_by('order', 'id')
    )
    queues = {uid: [] for uid in by_user}
    for p in projects:
        video = p.ready_videos[0] if p.ready_videos else None
        # project.url is free text: only ever hand the browser https players and http(s) links.
        embed = _https(p.embed_url) or (video.embed_url if video else '')
        link = p.url if _HTTP_RE.match(p.url or '') else ''
        thumb = _thumb(p, video)
        if not (embed or thumb or link):
            continue
        card = by_user[p.user_id]
        styles = detect_styles(p.title, p.details, p.category.name if p.category else '')
        queues[p.user_id].append({
            'id': p.id,
            'title': p.title,
            'format': 'reel' if p.video_type == 'reel' else 'long',
            'styles': styles,
            'style_labels': [style_label(s, arabic) for s in styles],
            'thumb': thumb,
            'embed': embed,
            'link': link,
            'editor': card,
        })

    feed, round_ = [], 0
    order = [c['user'].id for c in editor_cards]
    while True:
        dealt = False
        for uid in order:
            queue = queues[uid]
            if round_ < len(queue):
                feed.append(queue[round_])
                dealt = True
        if not dealt:
            return feed
        round_ += 1


def editor_extras(editor_cards):
    """Add the avatar and portfolio URL the client pages show next to each video."""
    for c in editor_cards:
        c['avatar'] = _avatar(c['showcase'].profile)
        c['initial'] = (c['name'] or c['username'])[:1].upper()
        c['portfolio_url'] = reverse('preview', args=[c['username']])
    return editor_cards


def filter_feed(feed, fmt='', style='', editor=''):
    return [v for v in feed
            if (not fmt or v['format'] == fmt)
            and (not style or style in v['styles'])
            and (not editor or v['editor']['username'] == editor)]


def style_counts(feed, arabic=False):
    """[{key, label, icon, count}] for styles with at least one video, most common first."""
    counts = {}
    for v in feed:
        for s in v['styles']:
            counts[s] = counts.get(s, 0) + 1
    rows = [{'key': k, 'label': ar if arabic else en, 'icon': icon, 'count': counts[k]}
            for k, en, ar, icon, _p in STYLES if counts.get(k)]
    rows.sort(key=lambda r: -r['count'])
    return rows


# ── Free edits ──────────────────────────────────────────────────────────────

#: Moves the team can make from the manage page: status -> {action: new status}.
TRANSITIONS = {
    'available': {'revoke': 'cancelled'},
    'requested': {'start': 'in_progress', 'deliver': 'delivered', 'return': 'available', 'cancel': 'cancelled'},
    'in_progress': {'deliver': 'delivered', 'cancel': 'cancelled'},
    'delivered': {},
    'cancelled': {'restore': 'available'},
}
MAX_GRANT = 5
BRIEF_MIN = 20

STATUS_AR = {
    'available': 'متاح', 'requested': 'تم إرسال الطلب', 'in_progress': 'قيد التنفيذ',
    'delivered': 'تم التسليم', 'cancelled': 'ملغي',
}


def is_client(user):
    account = getattr(user, 'user_account', None)
    return bool(account and account.account_type == 'client')


def usable_free_edits(user):
    """The client's unused, unexpired free edits, oldest first (the one spent next comes first)."""
    now = timezone.now()
    return (FreeEdit.objects.filter(client=user, status='available')
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .order_by('expires_at', 'created_at'))


def find_editor(handle):
    """A Skillifly editor by username (with or without @), or None.

    "Any editor" means any editor account with a live (not deleted) profile,
    not just the ones in the /hire/ directory.
    """
    handle = (handle or '').strip().lstrip('@').strip()
    if not handle:
        return None
    user = (CustomUser.objects.filter(username__iexact=handle, is_active=True)
            .select_related('user_account', 'profile', 'personal_info').first())
    if user is None:
        return None
    account = getattr(user, 'user_account', None)
    if account is not None and account.account_type != 'editor':
        return None
    profile = getattr(user, 'profile', None)
    if profile is None or profile.is_deleted:
        return None
    return user


def redeem(client, editor, video_format, brief, footage_url=''):
    """Spend the client's next free edit on ``editor``. Returns the FreeEdit, or None if none is left."""
    with transaction.atomic():
        grant = usable_free_edits(client).select_for_update().first()
        if grant is None:
            return None
        grant.editor = editor
        grant.video_format = video_format if video_format in FORMATS else ''
        grant.brief = brief.strip()
        grant.footage_url = footage_url.strip()
        grant.status = 'requested'
        grant.requested_at = timezone.now()
        grant.save()
        return grant


def withdraw(client, grant_id):
    """The client takes back a request the team hasn't started. Returns True when it worked."""
    with transaction.atomic():
        grant = (FreeEdit.objects.select_for_update()
                 .filter(pk=grant_id, client=client, status='requested').first())
        if grant is None:
            return False
        _reopen(grant)
        grant.save()
        return True


def _reopen(grant):
    grant.status = 'available'
    grant.editor = None
    grant.video_format = ''
    grant.brief = ''
    grant.footage_url = ''
    grant.requested_at = None


def grant(client, by, count=1, days=None, note=''):
    """Give ``client`` ``count`` free edits. Returns the new rows."""
    count = max(1, min(int(count), MAX_GRANT))
    expires = timezone.now() + timedelta(days=days) if days else None
    return [FreeEdit.objects.create(client=client, granted_by=by, expires_at=expires, note=note[:200])
            for _ in range(count)]


def apply_action(grant_obj, action, delivered_url=''):
    """Move a free edit along TRANSITIONS. Returns True when the move is allowed and saved."""
    new = TRANSITIONS.get(grant_obj.status, {}).get(action)
    if new is None:
        return False
    now = timezone.now()
    if action == 'return':
        _reopen(grant_obj)
    elif action == 'restore':
        grant_obj.status = 'available'
        grant_obj.cancelled_at = None
    else:
        grant_obj.status = new
        if new == 'in_progress':
            grant_obj.started_at = now
        elif new == 'delivered':
            grant_obj.delivered_at = now
            if delivered_url:
                grant_obj.delivered_url = delivered_url.strip()
        elif new == 'cancelled':
            grant_obj.cancelled_at = now
    grant_obj.save()
    return True


def progress_steps(grant_obj, arabic=False):
    """The three-step tracker the client sees for a spent free edit."""
    labels = (('تم إرسال الطلب', 'قيد التنفيذ', 'تم التسليم') if arabic
              else ('Request sent', 'Editing', 'Delivered'))
    reached = {'requested': 1, 'in_progress': 2, 'delivered': 3}.get(grant_obj.status, 0)
    return [{'label': label, 'done': i < reached, 'current': i == reached - 1}
            for i, label in enumerate(labels)]
