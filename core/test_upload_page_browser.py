"""
Real-browser look at the "Upload a video" page in each of its states (Playwright + Chromium).

Opt-in, like core.test_launch_browser (needs Chromium and network for the Tailwind CDN):

    $env:SKILLIFLY_BROWSER_TESTS = "1"
    manage.py test core.test_upload_page_browser

Screenshots go to $SKILLIFLY_SCREENSHOT_DIR (default: a temp folder, path printed). The upload itself
is run for real when $SKILLIFLY_SAMPLE_VIDEO names a video file: Edge (it has H.264) picks the file,
prepares it, PUTs the parts to a stand-in for R2 and plays the result.
"""
import os
import tempfile
from datetime import timedelta
from unittest import skipUnless

os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.files.base import ContentFile
from django.test import override_settings
from django.utils import timezone

from unittest import mock

from core import r2_video
from core.models import Project, StoragePack, Video
from core.test_onboarding_browser import LIVE_SETTINGS, RUN
from core.test_r2_video import GB, MB, R2, add_video, annual_user
from core.testing_helpers import TempMediaMixin, clear_cache, give_payment, make_editor, site_settings

SHOTS = os.environ.get('SKILLIFLY_SCREENSHOT_DIR') or os.path.join(tempfile.gettempdir(), 'skillifly-upload-shots')

TAILWIND_COPY = os.path.join(tempfile.gettempdir(), 'skillifly-test-cache', 'tailwind.js')
def still(width, height, dark, light):
    """A stand-in video frame: a diagonal wash from one colour to another."""
    from io import BytesIO

    from PIL import Image
    image = Image.linear_gradient('L').resize((width, height)).rotate(18, expand=False, fillcolor=128)
    image = Image.merge('RGB', [image.point(lambda v, a=a, b=b: a + (b - a) * v // 255) for a, b in zip(dark, light)])
    buffer = BytesIO()
    image.save(buffer, 'JPEG', quality=88)
    return buffer.getvalue()


SAMPLE_VIDEO = os.environ.get('SKILLIFLY_SAMPLE_VIDEO', '')   # a real video file, for the end-to-end run

DRAG = """(type) => {
  const data = new DataTransfer();
  data.items.add(new File(['x'], 'clip.mp4', { type: 'video/mp4' }));
  window.dispatchEvent(new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true }));
}"""


class StandInR2:
    """Answers like R2 for core.r2_video._call: the joined file has the size that was announced."""

    def __call__(self, action, **kw):
        if action == 'create_multipart_upload':
            return {'UploadId': 'UP1'}
        if action == 'head_object':
            return {'ContentLength': Video.objects.get(r2_key=kw['Key']).size_bytes}
        return {}


@skipUnless(RUN, 'set SKILLIFLY_BROWSER_TESTS=1 to run the Playwright browser tests')
@R2
@override_settings(**LIVE_SETTINGS)
class UploadPageBrowserTests(TempMediaMixin, StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from playwright.sync_api import sync_playwright
        os.makedirs(SHOTS, exist_ok=True)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel='chromium')
        print(f'\n[browser tests] screenshots -> {SHOTS}')

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        super().tearDownClass()

    def setUp(self):
        clear_cache()
        site_settings()

    def subscriber(self):
        user = annual_user()
        user.first_name = 'Sara'
        user.save()
        films = [Project.objects.create(user=user, title=t, video_type=k, url='https://youtu.be/dQw4w9WgXcQ')
                 for t, k in (('Nike Spec Ad', 'long'), ('Wedding Teaser', 'long'), ('Coffee Reel', 'reel'))]
        for project, title, size, seconds, (w, h), colours in (
                (films[0], 'Nike Spec Ad', 180 * MB, 62, (1920, 1080), ((24, 28, 44), (226, 92, 54))),
                (films[2], 'Coffee Reel', 42 * MB, 18, (1080, 1920), ((58, 38, 24), (214, 170, 110))),
                (None, 'Showreel 2026', 310 * MB, 154, (1920, 1080), ((14, 40, 52), (94, 190, 180)))):
            video = add_video(user, project, title=title, size_bytes=size, duration_seconds=seconds, width=w, height=h)
            video.poster.save(f'{video.cloudflare_uid}.jpg', ContentFile(still(w // 4, h // 4, *colours)))
        now = timezone.now()
        StoragePack.objects.create(user=user, video_count=10, amount=250, status='paid',
                                   starts_at=now - timedelta(days=20), expires_at=now + timedelta(days=345))
        return user

    def open_page(self, user, path, width=1280, height=900):
        self.client.force_login(user)
        context = self.browser.new_context(viewport={'width': width, 'height': height}, has_touch=width < 500, is_mobile=width < 500,
                                           locale='ar-EG' if path.startswith('/ar/') else 'en-US')
        context.add_cookies([
            {'name': 'sessionid', 'value': self.client.cookies['sessionid'].value, 'url': self.live_server_url},
            {'name': 'skillifly_lang', 'value': 'ar' if path.startswith('/ar/') else 'en', 'url': self.live_server_url},
        ])
        page = context.new_page()
        page.set_default_timeout(20000)
        if os.path.exists(TAILWIND_COPY):   # the CDN can take half a minute; a saved copy keeps the run steady
            page.route('https://cdn.tailwindcss.com/**', lambda route: route.fulfill(path=TAILWIND_COPY, content_type='text/javascript'))
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        self.addCleanup(lambda: self.assertEqual(errors, [], 'uncaught JavaScript errors'))
        self.addCleanup(context.close)
        page.goto(self.live_server_url + path, wait_until='domcontentloaded')
        try:   # the Tailwind CDN and the fonts come from the network, which can be slow
            page.wait_for_load_state('networkidle', timeout=15000)
        except Exception:
            pass
        page.wait_for_function('window.tailwind && window.lucide', timeout=30000)
        page.wait_for_timeout(900)   # entrance animations
        return page

    def shot(self, page, name):
        page.screenshot(path=os.path.join(SHOTS, f'{name}.png'), full_page=True)

    def no_sideways_scroll(self, page, width):
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width + 1, 'no horizontal scroll')

    def test_subscriber_page(self):
        user = self.subscriber()
        for path, lang in (('/dashboard/videos/upload/', 'en'), ('/ar/dashboard/videos/upload/', 'ar')):
            for width, size in ((1280, 'desktop'), (390, 'phone')):
                page = self.open_page(user, path, width=width, height=900 if width > 500 else 844)
                self.no_sideways_scroll(page, width)
                self.shot(page, f'{lang}-{size}-1-idle')
                if size == 'desktop':
                    page.evaluate(f'({DRAG})("dragenter")')
                    page.wait_for_timeout(500)
                    self.assertTrue(page.evaluate("document.getElementById('vu-dropzone').classList.contains('is-dragover')"))
                    self.shot(page, f'{lang}-{size}-1b-dragging')
                    page.evaluate(f'({DRAG})("dragleave")')
                    self.assertFalse(page.evaluate("document.getElementById('vu-dropzone').classList.contains('is-dragover')"))

    def test_empty_library_and_no_videos_left(self):
        fresh = annual_user('fresh')
        page = self.open_page(fresh, '/dashboard/videos/upload/')
        self.shot(page, 'en-desktop-empty')
        full = annual_user('full')
        for n in range(10):
            add_video(full, title=f'Clip {n + 1}')
        page = self.open_page(full, '/ar/dashboard/videos/upload/', width=390, height=844)
        self.no_sideways_scroll(page, 390)
        self.shot(page, 'ar-phone-full')

    @skipUnless(SAMPLE_VIDEO, 'set SKILLIFLY_SAMPLE_VIDEO to a video file for the end-to-end upload')
    def test_real_upload_end_to_end(self):
        edge = self.pw.chromium.launch(channel='msedge')
        self.addCleanup(edge.close)
        self.browser, chromium = edge, self.browser
        self.addCleanup(lambda: setattr(self, 'browser', chromium))
        patcher = mock.patch.object(r2_video, '_call', StandInR2())
        patcher.start()
        self.addCleanup(patcher.stop)

        user = self.subscriber()
        for path, lang, width in (('/dashboard/videos/upload/', 'en', 1280), ('/ar/dashboard/videos/upload/', 'ar', 390)):
            page = self.open_page(user, path, width=width, height=900 if width > 500 else 844)
            cors = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'PUT, GET, OPTIONS',
                    'Access-Control-Allow-Headers': '*', 'Access-Control-Expose-Headers': 'ETag'}

            def r2(route):
                method = route.request.method
                if method == 'GET':
                    return route.fulfill(status=200, path=SAMPLE_VIDEO, content_type='video/mp4', headers=cors)
                page.wait_for_timeout(2600 if method == 'PUT' else 0)   # long enough to see the progress
                route.fulfill(status=200 if method == 'PUT' else 204, headers={**cors, 'ETag': '"part"'}, body='')
            page.route('**/*.r2.cloudflarestorage.com/**', r2)

            before = Video.objects.filter(status='ready').count()
            page.set_input_files('#vu-file-input', SAMPLE_VIDEO)
            page.wait_for_selector('[data-vu][data-state="selected"]', timeout=60000)
            page.wait_for_selector('#vu-monitor.has-frame', timeout=30000)
            page.wait_for_timeout(700)
            self.no_sideways_scroll(page, width)
            self.shot(page, f'{lang}-run-2-selected')

            page.click('#vu-start')
            page.wait_for_selector('#vu-uploading[data-stage="upload"]', timeout=600000)
            self.assertRegex(page.title(), r'^\d+% · ')
            page.wait_for_timeout(1200)
            self.shot(page, f'{lang}-run-3-uploading')

            page.wait_for_selector('[data-vu][data-state="ready"]', timeout=600000)
            page.wait_for_timeout(1500)
            self.no_sideways_scroll(page, width)
            self.shot(page, f'{lang}-run-4-ready')
            self.assertEqual(Video.objects.filter(status='ready').count(), before + 1)
            self.assertEqual(page.inner_text('#vu-used'), str(before + 1))
            self.assertNotRegex(page.title(), r'^\d+%')

            page.click('#vu-another')
            page.wait_for_load_state('networkidle')
            page.wait_for_timeout(600)
            self.shot(page, f'{lang}-run-5-library')
            page.locator('[data-vu-play]').first.click(force=True)
            page.wait_for_selector('#vu-lightbox[open] video')
            page.wait_for_timeout(1200)
            page.screenshot(path=os.path.join(SHOTS, f'{lang}-run-6-playing.png'))
            page.keyboard.press('Escape')
            self.assertEqual(page.locator('#vu-lightbox video').count(), 0)

    def test_monthly_sees_the_upgrade(self):
        monthly = make_editor('monthly')
        give_payment(monthly, plan_days=30)
        for path, lang in (('/dashboard/videos/upload/', 'en'), ('/ar/dashboard/videos/upload/', 'ar')):
            for width, size in ((1280, 'desktop'), (390, 'phone')):
                page = self.open_page(monthly, path, width=width, height=900 if width > 500 else 844)
                self.no_sideways_scroll(page, width)
                self.shot(page, f'{lang}-{size}-locked')
