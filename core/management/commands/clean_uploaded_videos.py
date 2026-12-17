"""
Delete R2 uploads whose countdown is over (annual plan or extra storage ended VIDEO_RETENTION_DAYS
ago) and uploads that were never finished. On Vercel the daily cron calls /tasks/video-cleanup/ instead.

    python manage.py clean_uploaded_videos --dry-run
    python manage.py clean_uploaded_videos
"""

from django.core.management.base import BaseCommand

from core import video_access


class Command(BaseCommand):
    help = 'Delete uploaded videos of lapsed annual subscribers and abandoned uploads'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only count what would be deleted.')

    def handle(self, *args, dry_run=False, **options):
        verb = 'Would delete' if dry_run else 'Deleted'
        for label, run in (('expired', video_access.purge_expired), ('over-the-limit', video_access.purge_overflow),
                           ('abandoned', video_access.purge_abandoned)):
            result = run(dry_run=dry_run)
            self.stdout.write(f"{verb} {result['deleted']} {label} upload(s), {result['failed']} failed.")
