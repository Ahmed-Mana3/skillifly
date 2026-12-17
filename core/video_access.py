"""Who may upload and play R2 videos, and what happens after the annual plan ends.

* Annual plan running: the user uploads, and their videos play on the portfolio.
* Plan ended: the videos stop playing at once, the dashboard counts down
  ``settings.VIDEO_RETENTION_DAYS`` days, and renewing (annual) inside that time brings them back.
* Countdown over: ``purge_expired`` deletes them for good.
"""

import logging
import math
from datetime import timedelta

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from core import r2_video
from core.models import CustomUser, Video

logger = logging.getLogger('core')

#: Video-editor themes whose pages can play an uploaded file. Add a theme here once its
#: reels page includes portfolios/common/r2_player.html (the shared detail page already does).
THEMES_WITH_PLAYER = {'animated_dark'}

#: An upload that has not finished after this long was abandoned (its signed links are dead too).
ABANDONED_AFTER = timedelta(hours=26)


def theme_plays_uploads(profile):
    theme = getattr(profile, 'theme', None)
    category = getattr(theme, 'category', None)
    if not category or category.name.lower().replace(' ', '_') != 'video_editor':
        return False
    return theme.name.lower().replace(' ', '_') in THEMES_WITH_PLAYER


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
