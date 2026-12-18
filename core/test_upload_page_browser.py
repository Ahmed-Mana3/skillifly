"""
Real-browser look at the "Upload a video" page in each of its states (Playwright + Chromium).

Opt-in, like core.test_launch_browser (needs Chromium and network for the Tailwind CDN):

    $env:SKILLIFLY_BROWSER_TESTS = "1"
    manage.py test core.test_upload_page_browser

Screenshots go to $SKILLIFLY_SCREENSHOT_DIR (default: a temp folder, path printed). The upload itself
needs WebCodecs over HTTPS, so the "file chosen" and "uploading" panes are shown with sample text.
"""
import os
import tempfile
from datetime import timedelta
from unittest import skipUnless

os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.utils import timezone

from core.models import Project, StoragePack
from core.test_onboarding_browser import LIVE_SETTINGS, RUN
from core.test_r2_video import GB, MB, R2, add_video, annual_user
from core.testing_helpers import TempMediaMixin, clear_cache, give_payment, make_editor, site_settings

SHOTS = os.environ.get('SKILLIFLY_SCREENSHOT_DIR') or os.path.join(tempfile.gettempdir(), 'skillifly-upload-shots')

SAMPLE = """(ar) => {
  const show = (name) => document.querySelectorAll('[data-vu-state]').forEach(p => p.hidden = p.dataset.vuState !== name);
  return {
    selected() {
      show('selected');
      document.getElementById('vu-file-name').textContent = 'Nike_Spec_Ad_FINAL_v3.mov';
      document.getElementById('vu-file-meta').textContent = '1.4 GB · 3840×2160 · 1:02';
      document.getElementById('vu-plan').textContent = ar
        ? 'سنضغطه إلى 1080p على جهازك قبل الرفع (حوالي 180.0 MB).'
        : 'We will compress it to 1080p on your device before uploading (about 180.0 MB).';
      document.getElementById('vu-title').value = 'Nike Spec Ad FINAL v3';
    },
    uploading() {
      show('uploading');
      document.getElementById('vu-progress-label').textContent = ar ? 'جارٍ الرفع' : 'Uploading';
      document.getElementById('vu-progress-fill').style.width = '62%';
      document.getElementById('vu-progress-pct').textContent = '62%';
      document.getElementById('vu-progress-detail').textContent = '111.6 MB / 180.0 MB · ' + (ar ? 'متبقٍ 0:41' : '0:41 left');
      document.getElementById('vu-progress-hint').textContent = ar
        ? 'إذا انقطع اتصالك، سنكمل من حيث توقّف. لا تغلق هذه الصفحة.'
        : 'If your connection drops, we pick up where it left off. Do not close this page.';
    },
  };
}"""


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
        add_video(user, films[0], title='Nike Spec Ad', size_bytes=180 * MB, duration_seconds=62, width=1920, height=1080)
        add_video(user, films[2], title='Coffee Reel', size_bytes=42 * MB, duration_seconds=18)
        add_video(user, title='Showreel 2026 (raw)', size_bytes=1.2 * GB, duration_seconds=154, width=1920, height=1080)
        now = timezone.now()
        StoragePack.objects.create(user=user, size_bytes=10 * GB, amount=250, status='paid',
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
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        self.addCleanup(lambda: self.assertEqual(errors, [], 'uncaught JavaScript errors'))
        self.addCleanup(context.close)
        page.goto(self.live_server_url + path)
        page.wait_for_load_state('networkidle')
        page.wait_for_timeout(400)
        return page

    def shot(self, page, name):
        page.screenshot(path=os.path.join(SHOTS, f'{name}.png'), full_page=True)

    def no_sideways_scroll(self, page, width):
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width + 1, 'no horizontal scroll')

    def test_subscriber_states(self):
        user = self.subscriber()
        for path, lang in (('/dashboard/videos/upload/', 'en'), ('/ar/dashboard/videos/upload/', 'ar')):
            for width, size in ((1280, 'desktop'), (390, 'phone')):
                page = self.open_page(user, path, width=width, height=900 if width > 500 else 844)
                self.no_sideways_scroll(page, width)
                self.shot(page, f'{lang}-{size}-1-idle')
                page.evaluate(f'({SAMPLE})({str(lang == "ar").lower()}).selected()')
                self.shot(page, f'{lang}-{size}-2-selected')
                page.evaluate(f'({SAMPLE})({str(lang == "ar").lower()}).uploading()')
                self.shot(page, f'{lang}-{size}-3-uploading')

    def test_monthly_sees_the_upgrade(self):
        monthly = make_editor('monthly')
        give_payment(monthly, plan_days=30)
        for path, lang in (('/dashboard/videos/upload/', 'en'), ('/ar/dashboard/videos/upload/', 'ar')):
            for width, size in ((1280, 'desktop'), (390, 'phone')):
                page = self.open_page(monthly, path, width=width, height=900 if width > 500 else 844)
                self.no_sideways_scroll(page, width)
                self.shot(page, f'{lang}-{size}-locked')
