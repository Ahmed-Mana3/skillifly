"""Uploaded videos on R2: annual plan only, 10 videos of up to 500 MB / 15 minutes, 1080p, signed links, countdown and deletion."""
import json
from datetime import datetime, timedelta, timezone as tz
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import r2_video, video_access
from core.models import Category, Profile, Project, Theme, UserPayment, Video
from core.testing_helpers import TempMediaMixin, give_payment, make_editor, png_bytes

MB = 1024 * 1024
GB = 1024 * MB

R2 = override_settings(
    R2_VIDEO_BUCKET='vids', R2_ACCOUNT_ID='acc', R2_ACCESS_KEY_ID='AKID', R2_SECRET_ACCESS_KEY='very-secret',
    R2_ENDPOINT_URL='https://acc.r2.cloudflarestorage.com',
)


class FakeR2:
    """Stands in for r2_video._call: records the calls and answers like R2."""

    def __init__(self, size=None, fail=()):
        self.size, self.fail, self.calls = size, fail, []

    def __call__(self, action, **kw):
        self.calls.append(action)
        if action in self.fail:
            raise r2_video.R2VideoError(self.fail[action] if isinstance(self.fail, dict) else 'down')
        return {'create_multipart_upload': {'UploadId': 'UP1'},
                'head_object': {'ContentLength': self.size}}.get(action, {})


VIDEO_THEMES = (
    'Minimal', 'Pro', 'Creative', 'Creative White', 'Animated', 'Animated Dark', 'Editorial Studio', 'Categories',
    'Categories White', 'Monochrome', 'Yellow', 'Cyan', 'Kinetic', 'Space', 'Minimal Gallery', 'Crimson',
)


def use_theme(user, name='Animated Dark', category_name='Video Editor'):
    category, _ = Category.objects.get_or_create(name=category_name)
    theme, _ = Theme.objects.get_or_create(category=category, name=name)
    profile, _ = Profile.objects.get_or_create(user=user)
    profile.theme, profile.is_public = theme, True
    profile.save()
    return profile


def annual_user(username='sara', ended_days_ago=None):
    user = make_editor(username)
    use_theme(user)
    give_payment(user, days_ago=0 if ended_days_ago is None else 365 + ended_days_ago, plan_days=365)
    return user


_n = 0


def add_video(user, project=None, **kw):
    global _n
    _n += 1
    return Video.objects.create(**{**dict(
        user=user, project=project, storage='r2', status='ready', cloudflare_uid=f'r2-{_n}',
        r2_key=f'u/{user.id}/{_n}.mp4', size_bytes=20 * MB, width=1080, height=1920, duration_seconds=12, title='Clip'), **kw})


@R2
class SignedLinkTests(SimpleTestCase):
    def test_matches_botocore(self):
        """Our hand-made signature must equal the AWS library's, for plain and multipart links."""
        import botocore.auth
        from botocore.awsrequest import AWSRequest
        from botocore.credentials import Credentials

        at = datetime(2026, 12, 17, 9, 30, tzinfo=tz.utc)
        cases = [('GET', None), ('PUT', {'partNumber': 12, 'uploadId': 'a/b+c=='})]
        for method, params in cases:
            url = 'https://acc.r2.cloudflarestorage.com/vids/u/7/abc.mp4'
            if params:
                from urllib.parse import urlencode
                url += '?' + urlencode(params)
            request = AWSRequest(method=method, url=url)
            with mock.patch('botocore.auth.get_current_datetime', return_value=at.replace(tzinfo=None), create=True), \
                    mock.patch('botocore.compat.get_current_datetime', return_value=at.replace(tzinfo=None), create=True):
                botocore.auth.S3SigV4QueryAuth(Credentials('AKID', 'very-secret'), 's3', 'auto', expires=3600).add_auth(request)
            theirs = request.url.rsplit('X-Amz-Signature=', 1)[1]
            ours = r2_video.sign_url(method, 'u/7/abc.mp4', 3600, params, at=at).rsplit('X-Amz-Signature=', 1)[1]
            self.assertEqual(ours, theirs, method)

    def test_play_link_is_stable_within_the_slot_so_browsers_can_cache(self):
        day = datetime(2026, 12, 17, tzinfo=tz.utc)
        self.assertEqual(r2_video.play_url('k', day.replace(hour=1)), r2_video.play_url('k', day.replace(hour=11, minute=59)))
        self.assertNotEqual(r2_video.play_url('k', day.replace(hour=11)), r2_video.play_url('k', day.replace(hour=12)))
        self.assertNotIn('very-secret', r2_video.play_url('k', day))

    def test_part_sizes(self):
        self.assertEqual(r2_video.part_size_for(3 * MB), 8 * MB)
        size = 2 * GB * 5
        self.assertLessEqual(size / r2_video.part_size_for(size), r2_video.MAX_PARTS)


class AllowanceTests(TestCase):
    def test_only_a_running_annual_plan_gets_videos(self):
        free, monthly = make_editor('free'), make_editor('monthly')
        give_payment(monthly, plan_days=30)
        self.assertEqual((free.video_quota, monthly.video_quota), (0, 0))
        self.assertEqual(annual_user('yearly').video_quota, 10)
        self.assertEqual(annual_user('lapsed', ended_days_ago=1).video_quota, 0)

    def test_videos_granted_by_hand_are_added_on_top(self):
        user = annual_user()
        user.profile.extra_videos = 3
        user.profile.save()
        self.assertEqual(user.video_quota, 13)

    def test_buying_a_month_later_does_not_hide_a_running_annual_plan(self):
        user = annual_user()
        give_payment(user, plan_days=30)
        self.assertTrue(user.has_active_annual_plan)

    def test_unpaid_annual_payment_does_not_count(self):
        user = make_editor()
        payment = give_payment(user, plan_days=365)
        UserPayment.objects.filter(pk=payment.pk).update(status='rejected')
        self.assertFalse(user.has_active_annual_plan)

    def test_the_count_includes_uploads_in_flight_but_not_failed_ones(self):
        user = annual_user()
        add_video(user, size_bytes=30 * MB)
        add_video(user, size_bytes=20 * MB, status='pending')
        add_video(user, size_bytes=90 * MB, status='error')
        add_video(user, storage='stream', size_bytes=MB)   # old Cloudflare Stream rows are not ours to count
        self.assertEqual((user.videos_used, user.videos_left), (2, 8))
        self.assertEqual(user.storage_used_bytes, 51 * MB)


@R2
class CreateUploadTests(TestCase):
    def post(self, user, **body):
        self.client.force_login(user)
        data = {'filename': 'reel', 'filesize': 20 * MB, 'width': 1080, 'height': 1920, 'duration': 15, **body}
        with mock.patch.object(r2_video, '_call', FakeR2()) as self.r2:
            return self.client.post(reverse('create_video_upload'), json.dumps(data), content_type='application/json')

    def test_annual_subscriber_gets_one_link_per_part(self):
        user = annual_user()
        response = self.post(user)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((len(body['urls']), body['partSize']), (3, 8 * MB))
        self.assertNotIn('very-secret', response.content.decode())
        video = Video.objects.get(pk=body['videoId'])
        self.assertEqual((video.storage, video.status, video.r2_upload_id, video.user), ('r2', 'pending', 'UP1', user))
        self.assertTrue(video.r2_key.startswith(f'u/{user.id}/'))

    def test_refusals_never_reach_r2(self):
        monthly = make_editor('monthly')
        give_payment(monthly, plan_days=30)
        yearly = annual_user('yearly')
        for user, body, status, code in [
            (make_editor('free'), {}, 403, 'annual_required'),
            (monthly, {}, 403, 'annual_required'),
            (annual_user('lapsed', ended_days_ago=1), {}, 403, 'annual_required'),
            (yearly, {'filesize': 0}, 400, 'empty'),
            (yearly, {'filesize': 'x'}, 400, 'bad_request'),
            (yearly, {'width': None}, 400, 'bad_request'),
            (yearly, {'duration': 'nan'}, 400, 'bad_request'),
            (yearly, {'filesize': 3 * GB}, 400, 'too_big'),
            (yearly, {'filesize': 501 * MB}, 400, 'too_big'),
            (yearly, {'duration': 4000}, 400, 'too_long'),
            (yearly, {'duration': 15 * 60 + 5}, 400, 'too_long'),
            (yearly, {'width': 2160, 'height': 3840}, 400, 'too_large_frame'),
            (yearly, {'width': 2560, 'height': 1080}, 400, 'too_large_frame'),
        ]:
            response = self.post(user, **body)
            self.assertEqual((response.status_code, response.json()['code']), (status, code), (user, body))
            self.assertEqual(self.r2.calls, [])
        self.assertEqual(Video.objects.count(), 0)

    def test_no_videos_left(self):
        user = annual_user()
        for _ in range(9):
            add_video(user)
        self.assertEqual(self.post(user).status_code, 200)   # the 10th
        response = self.post(user)
        self.assertEqual((response.status_code, response.json()['code']), (402, 'quota_exceeded'))
        self.assertEqual(self.r2.calls, [])

    def test_largest_and_longest_allowed(self):
        response = self.post(annual_user(), filesize=500 * MB, duration=15 * 60)
        self.assertEqual(response.status_code, 200)

    def test_errors_follow_the_page_language(self):
        self.client.force_login(make_editor())
        response = self.client.post(
            reverse('create_video_upload'), json.dumps({'filesize': 1, 'width': 1, 'height': 1, 'duration': 1}),
            content_type='application/json', headers={'Referer': 'http://testserver/ar/dashboard/videos/upload/'})
        self.assertIn('الباقة السنوية', response.json()['error'])

    def test_r2_failure_leaves_no_row(self):
        self.client.force_login(annual_user())
        with mock.patch.object(r2_video, '_call', FakeR2(fail=('create_multipart_upload',))):
            response = self.client.post(
                reverse('create_video_upload'),
                json.dumps({'filesize': MB, 'width': 1080, 'height': 1920, 'duration': 5}), content_type='application/json')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(Video.objects.count(), 0)

    def test_login_required(self):
        self.assertEqual(self.client.post(reverse('create_video_upload')).status_code, 302)


@R2
class FinishUploadTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.user = annual_user()
        self.client.force_login(self.user)
        self.video = add_video(self.user, status='pending', r2_upload_id='UP1')

    def finish(self, size=20 * MB, video=None, fail=(), **post):
        data = {'etags': '["e1","e2","e3"]', 'project': 'new', 'title': 'Nike ad',
                'poster': SimpleUploadedFile('c.png', png_bytes()), **post}
        with mock.patch.object(r2_video, '_call', FakeR2(size, fail)) as self.r2:
            response = self.client.post(reverse('finish_video_upload', args=[(video or self.video).pk]), data)
        self.video = Video.objects.filter(pk=self.video.pk).first()
        return response

    def test_new_project_goes_on_the_portfolio_with_a_cover(self):
        response = self.finish()
        self.assertEqual(response.status_code, 200)
        self.assertEqual((self.video.status, self.video.r2_upload_id), ('ready', ''))
        project = self.video.project
        self.assertEqual((project.title, project.video_type, project.url), ('Nike ad', 'reel', None))
        self.assertTrue(project.image)
        self.assertNotEqual(project.image.name, self.video.poster.name)
        self.assertIn('X-Amz-Signature', response.json()['src'])

    def test_wide_video_becomes_a_long_project(self):
        Video.objects.filter(pk=self.video.pk).update(width=1920, height=1080)
        self.finish()
        self.assertEqual(self.video.project.video_type, 'long')

    def test_existing_project_keeps_its_link_and_gives_up_its_old_upload(self):
        project = Project.objects.create(user=self.user, title='Old', url='https://youtu.be/dQw4w9WgXcQ')
        older = add_video(self.user, project)
        self.finish(project=str(project.pk))
        project.refresh_from_db()
        older.refresh_from_db()
        self.assertEqual(project.url, 'https://youtu.be/dQw4w9WgXcQ')
        self.assertEqual((self.video.project, older.project), (project, None))

    def test_only_own_projects_and_own_videos(self):
        other = annual_user('omar')
        theirs = Project.objects.create(user=other, title='Not yours')
        self.assertEqual(self.finish(project=str(theirs.pk)).status_code, 400)
        self.assertEqual(self.r2.calls, [])
        self.assertEqual(self.video.status, 'pending')
        self.assertEqual(self.finish(video=add_video(other, status='pending')).status_code, 404)

    def test_a_different_file_than_declared_is_deleted(self):
        self.assertEqual(self.finish(size=900 * MB).status_code, 400)
        self.assertIsNone(self.video)
        self.assertIn('delete_object', self.r2.calls)

    def test_new_project_needs_a_theme_that_can_play_it(self):
        use_theme(self.user, 'Classic', 'Developer')
        self.assertEqual(self.finish().json()['code'], 'theme_unsupported')
        self.assertEqual(self.finish(project='').status_code, 200)
        self.assertEqual(Project.objects.count(), 0)

    def test_retry_after_a_lost_answer(self):
        self.finish()
        again = self.finish()
        self.assertEqual((again.status_code, again.json()['project']), (200, 'Nike ad'))
        self.assertEqual((self.r2.calls, Project.objects.count()), ([], 1))

    def test_retry_when_r2_had_already_joined_the_parts(self):
        self.assertEqual(self.finish(fail={'complete_multipart_upload': 'NoSuchUpload'}).status_code, 200)

    def test_bad_part_list_and_bad_cover(self):
        for etags in ('', '{}', '[]', '[1]', 'nope'):
            self.assertEqual(self.finish(etags=etags).status_code, 400, etags)
        self.assertEqual(self.finish(poster=SimpleUploadedFile('c.jpg', b'not an image')).status_code, 200)
        self.assertFalse(self.video.poster)


@R2
class ManageVideoTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.user = annual_user()
        self.client.force_login(self.user)

    def test_delete_removes_the_file_and_keeps_the_project(self):
        project = Project.objects.create(user=self.user, title='P')
        video = add_video(self.user, project)
        with mock.patch.object(r2_video, '_call', FakeR2()) as r2, self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(reverse('delete_video', args=[video.pk])).status_code, 200)
        self.assertEqual(r2.calls, ['delete_object'])
        self.assertFalse(Video.objects.exists())
        self.assertTrue(Project.objects.filter(pk=project.pk).exists())

    def test_failed_delete_keeps_the_row(self):
        video = add_video(self.user)
        with mock.patch.object(r2_video, '_call', FakeR2(fail=('delete_object',))):
            self.assertEqual(self.client.post(reverse('delete_video', args=[video.pk])).status_code, 502)
        self.assertTrue(Video.objects.filter(pk=video.pk).exists())

    def test_other_users_cannot_touch_it(self):
        video = add_video(annual_user('omar'))
        for name in ('delete_video', 'attach_video', 'cancel_video_upload', 'finish_video_upload'):
            self.assertEqual(self.client.post(reverse(name, args=[video.pk])).status_code, 404, name)

    def test_cancel_frees_the_space(self):
        video = add_video(self.user, status='pending', r2_upload_id='UP')
        with mock.patch.object(r2_video, '_call', FakeR2()) as r2:
            self.assertEqual(self.client.post(reverse('cancel_video_upload', args=[video.pk])).status_code, 200)
        self.assertIn('abort_multipart_upload', r2.calls)
        self.assertEqual(self.user.storage_used_bytes, 0)

    def test_attach_and_detach(self):
        project = Project.objects.create(user=self.user, title='P')
        video = add_video(self.user)
        url = reverse('attach_video', args=[video.pk])
        self.client.post(url, {'project': project.pk})
        video.refresh_from_db()
        self.assertEqual(video.project, project)
        self.client.post(url, {'project': ''})
        video.refresh_from_db()
        self.assertIsNone(video.project)

    def test_deleting_the_account_deletes_the_files(self):
        add_video(self.user)
        with mock.patch.object(r2_video, '_call', FakeR2()) as r2, self.captureOnCommitCallbacks(execute=True):
            self.user.delete()
        self.assertEqual(r2.calls, ['delete_object'])


@R2
class PortfolioTests(TestCase):
    def setUp(self):
        self.user = annual_user()
        self.reel = Project.objects.create(user=self.user, title='My reel', video_type='reel')
        self.film = Project.objects.create(user=self.user, title='My film', video_type='long', url='https://youtu.be/dQw4w9WgXcQ')
        add_video(self.user, self.reel)
        self.film_video = add_video(self.user, self.film, width=1920, height=1080)

    def pages(self):
        return (self.client.get('/sara/reels/').content.decode(), self.client.get('/sara/long-videos/').content.decode(),
                self.client.get(f'/sara/long-videos/{self.film.slug}/').content.decode())

    def lapse(self, days=1):
        UserPayment.objects.filter(user=self.user).update(date=timezone.now() - timedelta(days=365 + days))

    def test_uploads_play_in_every_video_editor_theme(self):
        for name in VIDEO_THEMES:
            with self.subTest(theme=name):
                use_theme(self.user, name)
                reels, gallery, detail = self.pages()
                self.assertIn('data-sfp=', reels)
                self.assertIn('X-Amz-Signature', reels)
                self.assertNotIn(f'id="player-{self.reel.pk}"', reels)  # the theme's own player stays out
                self.assertIn('My film', gallery)
                self.assertIn('data-sfp="film"', detail)
                self.assertNotRegex(detail, r'id="main-?player"|id="mainPlayer"|youtube\.com/embed/dQw')   # the upload wins over the link
                self.assertEqual(self.client.get('/sara/').status_code, 200)

    def test_links_still_play_next_to_uploads(self):
        linked = Project.objects.create(user=self.user, title='Linked', video_type='reel', url='https://youtu.be/dQw4w9WgXcQ')
        for name in VIDEO_THEMES:
            use_theme(self.user, name)
            marker = 'data-embed="https://www.youtube.com/embed/' if name == 'Space' else f'id="player-{linked.pk}"'
            self.assertIn(marker, self.pages()[0], name)

    def test_every_video_editor_template_knows_the_player(self):
        """A new theme's reels or detail page without the player would silently show nothing."""
        folder = Path(settings.BASE_DIR) / 'templates/portfolios/video_editor'
        pages = [*folder.glob('*_reels.html'), *folder.glob('*_detail.html')]
        self.assertGreater(len(pages), 25)
        missing = [p.name for p in pages if 'common/r2_player.html' not in p.read_text(encoding='utf-8')]
        self.assertEqual(missing, [])

    def test_cards_show_the_cover_when_the_project_has_no_image(self):
        Video.objects.filter(project=self.film).update(poster='video_posters/cover.jpg')
        for name in VIDEO_THEMES:
            use_theme(self.user, name)
            self.assertIn('video_posters/cover.jpg', self.pages()[1], name)
        self.film.refresh_from_db()
        self.assertFalse(self.film.image)   # only for display, never saved

    def test_other_categories_are_unchanged(self):
        use_theme(self.user, 'Classic', 'Developer')
        reels, _, detail = self.pages()
        self.assertNotIn('data-sfp', reels + detail)
        self.assertIn('My reel', reels)

    def test_visitor_of_a_monthly_subscriber_sees_links_only(self):
        self.lapse()
        give_payment(self.user, plan_days=30)   # public again, but no longer annual
        reels, _, detail = self.pages()
        self.assertNotIn('X-Amz-Signature', reels + detail)
        self.assertNotIn('My reel', reels)      # nothing to play: not shown
        self.assertIn('id="mainPlayer"', detail)  # the YouTube link is back

    def test_owner_sees_paused_videos(self):
        self.lapse()
        self.client.force_login(self.user)
        self.assertIn('This video is paused', self.pages()[0])

    def test_renewing_brings_them_back(self):
        self.lapse(days=30)
        give_payment(self.user, plan_days=365)
        Profile.objects.filter(user=self.user).update(is_public=True)
        self.assertIn('X-Amz-Signature', self.pages()[0])


@R2
class CountdownTests(TestCase):
    def test_days_left(self):
        for ended, left in ((0.5, 60), (1.5, 59), (30.5, 30), (59.5, 1), (61, 0)):
            user = make_editor(f'u{str(ended).replace(".", "_")}')
            payment = give_payment(user, plan_days=365)
            UserPayment.objects.filter(pk=payment.pk).update(date=timezone.now() - timedelta(days=365 + ended))
            add_video(user)
            self.assertEqual(video_access.deletion_countdown(user)['days_left'], left, ended)

    def test_nothing_to_warn_about(self):
        active, no_videos, never = annual_user('a'), annual_user('b', ended_days_ago=5), make_editor('c')
        add_video(active)
        add_video(never)
        for user in (active, no_videos, never):
            self.assertIsNone(video_access.deletion_countdown(user))

    def test_label_on_both_dashboards_and_upload_pages(self):
        user = annual_user(ended_days_ago=18)
        add_video(user)
        self.client.force_login(user)
        for name in ('dashboard', 'upload_video'):
            self.assertContains(self.client.get(reverse(name)), 'Your videos will be deleted in 42 days')
        self.client.cookies['skillifly_lang'] = 'ar'
        for name in ('arabic_dashboard', 'arabic_upload_video'):
            self.assertContains(self.client.get(reverse(name)), 'سيتم حذف فيديوهاتك خلال 42 يومًا')

    def test_no_label_while_the_plan_runs(self):
        user = annual_user()
        add_video(user)
        self.client.force_login(user)
        self.assertNotContains(self.client.get(reverse('dashboard')), 'video-countdown')


@R2
class CleanupTests(TestCase):
    def setUp(self):
        self.expired = add_video(annual_user('gone', ended_days_ago=61))
        self.waiting = add_video(annual_user('waiting', ended_days_ago=59))
        self.active = add_video(annual_user('active'))
        self.never_annual = add_video(make_editor('never'))
        self.abandoned = add_video(self.active.user, status='pending', r2_upload_id='UP')
        self.running = add_video(self.active.user, status='pending', r2_upload_id='UP')
        Video.objects.filter(pk=self.abandoned.pk).update(created_at=timezone.now() - timedelta(hours=30))

    def left(self):
        return set(Video.objects.values_list('pk', flat=True))

    def keep(self):
        return {v.pk for v in (self.waiting, self.active, self.never_annual, self.running)}

    @override_settings(CRON_SECRET='s3cret')
    def test_cron_deletes_only_what_is_due(self):
        with mock.patch.object(r2_video, '_call', FakeR2()):
            response = self.client.get(reverse('video_cleanup_task'), headers={'Authorization': 'Bearer s3cret'})
        self.assertEqual(response.json(), {'expired': {'deleted': 1, 'failed': 0}, 'overflow': {'deleted': 0, 'failed': 0},
                                           'abandoned': {'deleted': 1, 'failed': 0}, 'domains': {}})
        self.assertEqual(self.left(), self.keep())

    def test_cron_url_is_closed_to_everyone_else(self):
        url = reverse('video_cleanup_task')
        for secret, header in (('', 'Bearer '), ('', ''), ('s3cret', ''), ('s3cret', 'Bearer wrong')):
            with override_settings(CRON_SECRET=secret):
                self.assertEqual(self.client.get(url, headers={'Authorization': header}).status_code, 403)
        self.assertEqual(len(self.left()), 6)

    def test_r2_failure_is_retried_next_time(self):
        with mock.patch.object(r2_video, '_call', FakeR2(fail=('delete_object',))):
            self.assertEqual(video_access.purge_expired(), {'deleted': 0, 'failed': 1})
        self.assertIn(self.expired.pk, self.left())

    def test_dry_run(self):
        out = StringIO()
        call_command('clean_uploaded_videos', '--dry-run', stdout=out)
        self.assertIn('Would delete 1 expired', out.getvalue())
        self.assertEqual(len(self.left()), 6)


@R2
class UploadPageTests(TestCase):
    def page(self, user, name='upload_video'):
        self.client.force_login(user)
        return self.client.get(reverse(name))

    def test_login_required(self):
        self.assertEqual(self.client.get(reverse('upload_video')).status_code, 302)

    def test_annual_subscriber_sees_the_uploader(self):
        response = self.page(annual_user())
        self.assertContains(response, 'id="vu-dropzone"')
        self.assertContains(response, '<span class="sf-num" id="vu-used">0</span> of <span class="sf-num">10</span> videos')
        self.assertEqual(response.content.decode().count('class="vu-slot '), 10)
        self.assertContains(response, 'data-videos-left="10"')
        self.assertContains(response, 'data-max-bytes="524288000"')
        self.assertContains(response, 'Up to 15 minutes')
        self.assertNotContains(response, 'id="vu-full"')

    def test_says_so_when_every_video_is_used(self):
        user = annual_user()
        for _ in range(10):
            add_video(user)
        response = self.page(user)
        self.assertContains(response, 'id="vu-full"')
        self.assertContains(response, 'data-videos-left="0"')
        self.assertContains(response, 'value="new"')
        self.assertNotContains(response, 'very-secret')
        json.loads(response.content.decode().split('id="vu-text">')[1].split('</script>')[0])

    def test_arabic_texts_are_valid_json(self):
        self.client.cookies['skillifly_lang'] = 'ar'
        response = self.page(annual_user(), 'arabic_upload_video')
        texts = json.loads(response.content.decode().split('id="vu-text">')[1].split('</script>')[0])
        self.assertEqual(texts['uploading'], 'جارٍ الرفع')

    def test_everyone_else_sees_the_annual_plan_offer(self):
        monthly = make_editor('monthly')
        give_payment(monthly, plan_days=30)
        for user in (make_editor('free'), monthly):
            response = self.page(user)
            self.assertContains(response, 'id="vu-locked"')
            self.assertNotContains(response, 'id="vu-dropzone"')

    def test_unsupported_theme_is_told(self):
        user = annual_user()
        use_theme(user, 'Classic', 'Developer')
        response = self.page(user)
        self.assertContains(response, 'id="vu-theme-note"')
        self.assertNotContains(response, 'value="new"')

    @override_settings(R2_VIDEO_BUCKET='')
    def test_switched_off_until_the_bucket_is_configured(self):
        response = self.page(annual_user())
        self.assertContains(response, 'not available right now')
        self.assertNotContains(response, 'id="vu-dropzone"')
