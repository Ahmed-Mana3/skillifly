"""Who may upload and play R2 videos, and what happens after the annual plan ends.

* Annual plan running: the user uploads, and their videos play on the portfolio.
* Plan ended: the videos stop playing at once, the dashboard counts down
  ``settings.VIDEO_RETENTION_DAYS`` days, and renewing (annual) inside that time brings them back.
* Countdown over: ``purge_expired`` deletes them for good.

Extra storage (``StoragePack``) is its own yearly subscription. When a pack ends and the videos no
longer fit, everything keeps playing but nothing new can be uploaded, and the same countdown runs.
Then ``purge_overflow`` deletes the newest videos until the rest fits.
"""

import logging
import math
from datetime import timedelta

from django.conf import settings
from django.db.models import Max, Sum
from django.utils import timezone

from core import r2_video
from core.models import CustomUser, StoragePack, UserPayment, Video

logger = logging.getLogger('core')

#: An upload that has not finished after this long was abandoned (its signed links are dead too).
ABANDONED_AFTER = timedelta(hours=26)


def theme_plays_uploads(profile):
    """Every Video Editor theme plays uploads (core.test_r2_video checks their templates);
    developer and student themes have no video pages."""
    category = getattr(getattr(profile, 'theme', None), 'category', None)
    return bool(category) and category.name.lower().replace(' ', '_') == 'video_editor'


def attach_uploads(projects, owner, profile, show_paused=False):
    """Give each project its uploaded video (``project.r2_video``) and return the list to render.

    A project's upload wins over its link. Once the plan has ended the link plays again; a project
    with no link is left out for visitors, and ``show_paused`` (the owner) keeps it as "paused".
    """
    projects = list(projects)
    for p in projects:
        p.r2_video, p.r2_paused = None, False
    if not projects or not theme_plays_uploads(profile):
        return projects

    newest = {}
    for v in Video.objects.filter(project__in=projects, user=owner, storage='r2', status='ready').order_by('updated_at'):
        newest[v.project_id] = v
    if not newest:
        return projects

    playing = owner.has_active_annual_plan and r2_video.is_configured()
    kept = []
    for p in projects:
        v = newest.get(p.id)
        if v and playing:
            p.r2_video = {'src': r2_video.play_url(v.r2_key), 'poster': v.poster.url if v.poster else '',
                          'width': v.width, 'height': v.height}
            if v.poster and not p.image:
                p.image = v.poster.name   # for this page only: cards show the cover instead of a placeholder
        elif v and not p.url:
            if not show_paused:
                continue
            p.r2_paused = True
        kept.append(p)
    return kept


def deletion_countdown(user):
    """The "your videos will be deleted" label, or None when nothing is at risk.

    None too for someone whose annual payment was rejected: there is no end date to count from,
    so their files are kept until a person decides.
    """
    ends_at = user.annual_plan_ends_at
    now = timezone.now()
    if ends_at is None or ends_at > now:
        return None
    videos = Video.objects.filter(user=user, storage='r2', status='ready')
    count = videos.count()
    if not count:
        return None
    delete_at = ends_at + timedelta(days=settings.VIDEO_RETENTION_DAYS)
    days_left = max(0, math.ceil((delete_at - now) / timedelta(days=1)))
    total = settings.VIDEO_RETENTION_DAYS
    return {
        'days_left': days_left, 'total_days': total, 'delete_at': delete_at, 'count': count,
        'size': videos.aggregate(s=Sum('size_bytes'))['s'] or 0,
        'left_pct': min(100, round(100 * days_left / total)) if total else 0,
        'urgent': days_left <= 14,
    }


def _ended_packs(user):
    """(packs still in their grace period, packs past it), each with ``delete_at``.

    The grace period never starts before the latest annual payment: someone who comes back after
    months away gets the full warning, not a deletion the next night.
    """
    now = timezone.now()
    back_since = UserPayment.objects.filter(
        user=user, status='paid', subscription__days__gte=365).aggregate(d=Max('date'))['d']
    waiting, over = [], []
    for p in StoragePack.objects.filter(
            user=user, status__in=('paid', 'rejected'), starts_at__isnull=False, expires_at__lte=now):
        p.delete_at = max(p.expires_at, back_since or p.expires_at) + timedelta(days=settings.VIDEO_RETENTION_DAYS)
        (waiting if p.delete_at > now else over).append(p)
    return sorted(waiting, key=lambda p: p.delete_at), over


def _over(videos, allowed):
    """The newest videos that have to go for the rest to fit in ``allowed`` bytes."""
    used = sum(v.size_bytes or 0 for v in videos)
    extra = []
    for v in sorted(videos, key=lambda v: (v.created_at, v.pk), reverse=True):
        if used <= allowed:
            break
        extra.append(v)
        used -= v.size_bytes or 0
    return extra


def _ready_videos(user):
    return list(Video.objects.filter(user=user, storage='r2', status='ready'))


def storage_countdown(user):
    """The "renew your extra storage or lose these videos" label, or None."""
    if not user.has_active_annual_plan:
        return None   # the whole library is on deletion_countdown instead
    ended, _ = _ended_packs(user)
    if not ended:
        return None
    quota, videos = user.storage_quota_bytes, _ready_videos(user)
    extra = _over(videos, quota)
    if not extra:
        return None
    used = sum(v.size_bytes or 0 for v in videos)
    # Packs leave the grace period one by one; the first that no longer fits sets the date.
    allowed, pack = quota + sum(p.size_bytes for p in ended), ended[-1]
    for p in ended:
        allowed -= p.size_bytes
        if used > allowed:
            pack = p
            break
    delete_at = pack.delete_at
    total = settings.VIDEO_RETENTION_DAYS
    days_left = max(0, math.ceil((delete_at - timezone.now()) / timedelta(days=1)))
    return {
        'days_left': days_left, 'total_days': total, 'delete_at': delete_at, 'count': len(extra),
        'left_pct': min(100, round(100 * days_left / total)) if total else 0, 'urgent': days_left <= 14,
        'pack': pack, 'video_ids': {v.pk for v in extra}, 'over_bytes': used - quota,
    }


def renewable_pack(user, pack_id):
    """The pack a checkout link may renew: the user's own, ending within 30 days or already ended, not renewed yet."""
    if not str(pack_id or '').isdigit():
        return None
    pack = StoragePack.objects.filter(user=user, pk=pack_id, status='paid').first()
    if pack is None or pack.expires_at > timezone.now() + timedelta(days=30):
        return None
    return None if pack.renewals.filter(status='paid').exists() else pack


def purge_overflow(dry_run=False):
    """Delete videos over the limit for subscribers whose extra storage ended more than the retention period ago."""
    deleted = failed = 0
    for user in CustomUser.objects.filter(storage_packs__expires_at__lte=timezone.now()).distinct():
        waiting, over = _ended_packs(user)
        if not over or not user.has_active_annual_plan:
            continue
        allowed = user.storage_quota_bytes + sum(p.size_bytes for p in waiting)
        for video in _over(_ready_videos(user), allowed):
            if dry_run:
                deleted += 1
                continue
            try:
                r2_video.destroy(video)
                deleted += 1
                logger.info('video cleanup: user %s over the storage limit, video %s deleted', user.pk, video.cloudflare_uid)
            except r2_video.R2VideoError:
                failed += 1
    return {'deleted': deleted, 'failed': failed}


def purge_expired(dry_run=False):
    """Delete the uploads of everyone whose annual plan ended more than the retention period ago.

    Safe to repeat. A file R2 fails to delete keeps its row and is tried again next time.
    """
    cutoff = timezone.now() - timedelta(days=settings.VIDEO_RETENTION_DAYS)
    deleted = failed = 0
    for user in CustomUser.objects.filter(videos__storage='r2').distinct():
        ends_at = user.annual_plan_ends_at
        if ends_at is None or ends_at > cutoff:
            continue
        for video in Video.objects.filter(user=user, storage='r2'):
            if dry_run:
                deleted += 1
                continue
            try:
                r2_video.destroy(video)
                deleted += 1
            except r2_video.R2VideoError:
                failed += 1
        logger.info('video cleanup: user %s, plan ended %s', user.pk, ends_at.date())
    return {'deleted': deleted, 'failed': failed}


def purge_abandoned(dry_run=False):
    """Release uploads whose browser went away."""
    stale = Video.objects.filter(storage='r2', status='pending', created_at__lt=timezone.now() - ABANDONED_AFTER)
    deleted = failed = 0
    for video in stale:
        if dry_run:
            deleted += 1
            continue
        try:
            r2_video.destroy(video)
            deleted += 1
        except r2_video.R2VideoError:
            failed += 1
    return {'deleted': deleted, 'failed': failed}
