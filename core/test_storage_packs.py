"""Extra videos (10 per pack): who can buy them, both checkouts, what they add, and what happens when a pack ends."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import r2_video, receipts, revenue_report, video_access
from core.models import ManualPayment, Profile, StoragePack, UserPayment, Video
from core.test_r2_video import R2, FakeR2, add_video, annual_user
from core.testing_helpers import TempMediaMixin, give_payment, make_editor, png_bytes
from payments import pricing


def days(n):
    return timedelta(days=n)


def give_pack(user, ended_days_ago=None, **kw):
    """A paid pack: running now, or ended that many days ago."""
    now = timezone.now()
    start = now - days(10) if ended_days_ago is None else now - days(365 + ended_days_ago)
    return StoragePack.objects.create(**{**dict(
        user=user, video_count=10, amount=250, status='paid', starts_at=start, expires_at=start + days(365)), **kw})


def clip(user, days_old, **kw):
    """One uploaded video, ``days_old`` days old."""
    v = add_video(user, **kw)
    Video.objects.filter(pk=v.pk).update(created_at=timezone.now() - days(days_old))
    v.refresh_from_db()
    return v


def long_annual(username='sara'):
    """Annual plan bought 300 days ago, so its date does not hold back an old pack's grace period."""
    user = annual_user(username)
    UserPayment.objects.filter(user=user).update(date=timezone.now() - days(300))
    return user


class PriceTests(TestCase):
    def test_prices(self):
        self.assertEqual(pricing.PLAN_CATALOGUE['pro_annual'][0], '799.00')
        self.assertEqual(pricing.STORAGE_CATALOGUE['storage_10gb'][0], '100.00')
        self.assertEqual(pricing.annual_saving(), Decimal('389'))

    def test_pages_show_them_with_the_storage_feature(self):
        for name, texts in {
            'payment': ('799', 'Save 389 EGP', 'Upload 10 videos', 'New', 'Add 10 more videos', '100 EGP a year'),
            'arabic_payment': ('799', 'وفّر 389 جنيهًا', 'ارفع 10 فيديوهات', 'جديد', 'زوّد 10 فيديوهات', '100 جنيه في السنة'),
            'index': ('799', 'Save 389 EGP', 'about 67 EGP a month', 'Upload 10 videos'),
            'arabic_landing': ('799', 'وفّر 389 جنيهًا', 'حوالي 67 جنيهًا', 'ارفع 10 فيديوهات'),
        }.items():
            self.client.cookies['skillifly_lang'] = 'ar' if name.startswith('arabic') else 'en'
            response = self.client.get(reverse(name))
            for text in texts:
                self.assertContains(response, text, msg_prefix=name)
            self.assertNotContains(response, '449', msg_prefix=name)

    def test_checkout_asks_for_the_new_price(self):
        self.client.force_login(make_editor())
        self.assertContains(self.client.get(reverse('manual_payment', args=['pro_annual'])), '799.00')

    def test_old_payments_are_not_reported_as_discounted(self):
        old, new = make_editor('old'), make_editor('new')
        for user, when in ((old, pricing.PAST_PRICES['pro_annual'][0][0] - days(3)), (new, pricing.PAST_PRICES['pro_annual'][0][0] + days(3))):
            p = give_payment(user, plan_days=365)
            UserPayment.objects.filter(pk=p.pk).update(amount=449, date=when)
        rows = {r['user'].username: r['discount'] for r in revenue_report._load(set())}
        self.assertEqual(rows, {'old': 0, 'new': Decimal('350')})


@R2
class QuotaTests(TestCase):
    def test_packs_stack_on_the_plan(self):
        user = annual_user()
        give_pack(user)
        give_pack(user)
        give_pack(user, ended_days_ago=1)
        give_pack(user, status='pending', starts_at=None, expires_at=None)
        give_pack(user, starts_at=timezone.now() + days(5), expires_at=timezone.now() + days(370))
        self.assertEqual(user.video_quota, 30)

    def test_nothing_without_the_annual_plan(self):
        user = annual_user(ended_days_ago=2)
        give_pack(user)
        self.assertEqual(user.video_quota, 0)

    def test_buying_storage_never_touches_the_plan_or_the_portfolio(self):
        user = annual_user()
        before = UserPayment.objects.count()
        give_pack(user)
        self.assertEqual(UserPayment.objects.count(), before)
        self.assertEqual(self.client.get('/sara/').status_code, 200)


@R2
class BuyTests(TempMediaMixin, TestCase):
    url = '/manual-pay/storage_10gb/'

    def receipt(self, url=None, **extra):
        return self.client.post(url or self.url, {
            'payment_method': 'vodafone', 'sender_identifier': '01012345678',
            'receipt_image': SimpleUploadedFile('r.png', png_bytes(), 'image/png'), **extra})

    def test_only_annual_subscribers(self):
        monthly = make_editor('monthly')
        give_payment(monthly, plan_days=30)
        for user in (make_editor('free'), monthly, annual_user('lapsed', ended_days_ago=3)):
            self.client.force_login(user)
            for url in (self.url, '/fawaterk/checkout/storage_10gb/'):
                self.assertRedirects(self.client.get(url), reverse('upload_video'), fetch_redirect_response=False)
            self.receipt()
        self.assertEqual((StoragePack.objects.count(), ManualPayment.objects.count()), (0, 0))

    def test_receipt_adds_ten_videos_for_a_year(self):
        user = annual_user()
        self.client.force_login(user)
        page = self.client.get(self.url)
        self.assertContains(page, '100.00')
        self.assertNotContains(page, 'manualCouponInput')
        self.assertRedirects(self.receipt(), reverse('upload_video'), fetch_redirect_response=False)
        pack = StoragePack.objects.get()
        self.assertEqual((pack.status, pack.amount, (pack.expires_at - pack.starts_at).days), ('paid', 100, 365))
        self.assertEqual(user.video_quota, 20)
        receipt = ManualPayment.objects.get()
        self.assertEqual((receipt.storage_pack, receipt.user_payment, receipt.amount_expected), (pack, None, 100))

    def test_coupons_do_not_work_on_storage(self):
        self.client.force_login(annual_user())
        self.receipt(self.url + '?coupon=SKILLIFLY2026', coupon='SKILLIFLY2026')
        self.assertEqual(StoragePack.objects.get().amount, 100)

    def test_renewing_early_starts_when_the_old_pack_ends(self):
        user = annual_user()
        old = give_pack(user, starts_at=timezone.now() - days(345), expires_at=timezone.now() + days(20))
        self.client.force_login(user)
        self.receipt(f'{self.url}?renew={old.pk}')
        new = StoragePack.objects.exclude(pk=old.pk).get()
        self.assertEqual((new.renews, new.starts_at, new.expires_at), (old, old.expires_at, old.expires_at + days(365)))
        self.assertEqual(user.video_quota, 20)   # not 30 while both are paid for
        self.assertIsNone(video_access.renewable_pack(user, old.pk))

    def test_cannot_renew_someone_elses_or_a_fresh_pack(self):
        user = annual_user()
        self.assertIsNone(video_access.renewable_pack(user, give_pack(annual_user('omar'), ended_days_ago=1).pk))
        self.assertIsNone(video_access.renewable_pack(user, give_pack(user).pk))
        self.assertIsNone(video_access.renewable_pack(user, 'x'))

    def test_card_checkout(self):
        user = annual_user()
        self.client.force_login(user)
        made = {'status': 'success', 'data': {'intent_key': 'KEY1', 'url': 'https://pay.example/1'}}
        with mock.patch('payments.views.fw_service.create_transaction', return_value=made) as create:
            self.assertEqual(self.client.get('/ar/fawaterk/checkout/storage_10gb/').status_code, 200)
        self.assertEqual(create.call_args.kwargs['cart_total'], '100.00')
        pack = StoragePack.objects.get()
        self.assertEqual((pack.status, pack.video_count, user.video_quota), ('pending', 10, 10))
        paid = {'data': {'payment_status': 'paid'}}
        with mock.patch('payments.views.fw_service.get_transaction_data', return_value=paid):
            self.assertRedirects(self.client.get('/ar/fawaterk/success/'), reverse('arabic_upload_video'), fetch_redirect_response=False)
        pack.refresh_from_db()
        first_end = pack.expires_at
        # The webhook arrives afterwards: nothing is added twice.
        with mock.patch('payments.views.fw_service.verify_paid_webhook', return_value=True):
            self.client.post('/webhooks/fawaterak_json/', {
                'payment_status': 'paid', 'invoice_key': 'KEY1', 'pay_load': {'user_id': user.id, 'plan_type': 'storage_10gb'},
            }, content_type='application/json')
        pack.refresh_from_db()
        self.assertEqual((pack.status, pack.expires_at, StoragePack.objects.count()), ('paid', first_end, 1))
        self.assertEqual((user.video_quota, UserPayment.objects.count()), (20, 1))


@R2
@override_settings(VIDEO_ANNUAL_VIDEOS=2)
class ReceiptReviewTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.user = annual_user()
        self.admin = make_editor('boss', is_superuser=True, is_staff=True)
        self.pack = give_pack(self.user, video_count=2)
        self.receipt = ManualPayment.objects.create(
            user=self.user, plan_type='storage_10gb', amount_expected=250, sender_identifier='010', status='verified',
            receipt_image='receipts/x.png', storage_pack=self.pack)

    def test_queue_shows_it_as_storage(self):
        row = receipts.annotate([self.receipt])[0]
        self.assertEqual((row.plan_label, row.is_storage, row.plan_live), ('Extra 10 videos', True, True))
        self.assertNotIn('No plan found for this receipt', [t for _, t in row.flags])
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('manage_receipts')), 'Reject and remove the extra videos')

    def test_reject_takes_the_videos_but_not_the_plan(self):
        receipts.reject(self.receipt, self.admin, 'fake')
        self.assertEqual(self.user.video_quota, 2)
        self.assertTrue(Profile.objects.get(user=self.user).is_public)
        self.assertTrue(self.user.has_active_annual_plan)
        receipts.approve(self.receipt, self.admin)
        self.assertEqual(self.user.video_quota, 4)
        self.assertEqual(StoragePack.objects.count(), 1)

    def test_rejecting_gives_the_videos_the_full_grace_period(self):
        for age in (5, 4, 1):
            clip(self.user, age)
        receipts.reject(self.receipt, self.admin, 'fake')
        self.assertEqual(video_access.storage_countdown(self.user)['days_left'], 60)
        self.assertEqual(video_access.purge_overflow(), {'deleted': 0, 'failed': 0})


@R2
@override_settings(VIDEO_ANNUAL_VIDEOS=2)
class EndOfPackTests(TestCase):
    def test_countdown_names_the_newest_videos_over_the_limit(self):
        user = long_annual()
        give_pack(user, ended_days_ago=18, video_count=2)
        keep = [clip(user, 200), clip(user, 100)]
        go = [clip(user, 50), clip(user, 20)]
        c = video_access.storage_countdown(user)
        self.assertEqual((c['days_left'], c['count'], c['video_ids'], c['over_count']), (42, 2, {v.pk for v in go}, 2))
        self.assertFalse(c['video_ids'] & {v.pk for v in keep})
        self.assertEqual(user.videos_left, 0)

    def test_no_countdown_when_everything_fits_or_the_pack_was_renewed(self):
        small, renewed = long_annual('small'), long_annual('renewed')
        give_pack(small, ended_days_ago=5, video_count=2)
        clip(small, 3), clip(small, 2)
        old = give_pack(renewed, ended_days_ago=5, video_count=2)
        give_pack(renewed, renews=old, video_count=2)
        for age in (4, 3, 2, 1):
            clip(renewed, age)
        for user in (small, renewed):
            self.assertIsNone(video_access.storage_countdown(user))
            self.assertEqual(video_access.purge_overflow(), {'deleted': 0, 'failed': 0})

    def test_after_sixty_days_only_the_excess_is_deleted(self):
        user = long_annual()
        give_pack(user, ended_days_ago=61, video_count=2)
        old, middle, new = clip(user, 200), clip(user, 100), clip(user, 20)
        with mock.patch.object(r2_video, '_call', FakeR2()):
            self.assertEqual(video_access.purge_overflow(), {'deleted': 1, 'failed': 0})
            self.assertEqual(video_access.purge_overflow(), {'deleted': 0, 'failed': 0})
        self.assertEqual(set(Video.objects.values_list('pk', flat=True)), {old.pk, middle.pk})

    def test_a_second_pack_still_in_its_grace_period_protects_its_share(self):
        user = long_annual()
        give_pack(user, ended_days_ago=70, video_count=2)
        give_pack(user, ended_days_ago=10, video_count=2)
        kept = [clip(user, age) for age in (200, 150, 100, 50)]   # the plan's 2 + the pack still in grace
        clip(user, 20)
        with mock.patch.object(r2_video, '_call', FakeR2()):
            self.assertEqual(video_access.purge_overflow()['deleted'], 1)
        self.assertEqual(set(Video.objects.values_list('pk', flat=True)), {v.pk for v in kept})
        self.assertEqual(video_access.storage_countdown(user)['days_left'], 50)

    def test_someone_back_after_months_gets_the_full_warning(self):
        user = annual_user(ended_days_ago=40)   # plan and storage both ended long ago
        give_pack(user, ended_days_ago=80, video_count=2)
        for age in (100, 95, 90):
            clip(user, age)
        give_payment(user, plan_days=365)       # renews the plan today
        self.assertEqual(video_access.purge_overflow(), {'deleted': 0, 'failed': 0})
        self.assertEqual(video_access.storage_countdown(user)['days_left'], 60)

    def test_videos_taken_back_by_hand_never_delete_anything(self):
        user = long_annual()
        for age in (12, 11, 10):
            clip(user, age)
        self.assertIsNone(video_access.storage_countdown(user))
        self.assertEqual(video_access.purge_overflow(), {'deleted': 0, 'failed': 0})

    def test_videos_keep_playing_during_the_countdown(self):
        from core.models import Project
        user = long_annual()
        give_pack(user, ended_days_ago=5, video_count=2)
        project = Project.objects.create(user=user, title='P', video_type='reel')
        clip(user, 4), clip(user, 3)
        clip(user, 2, project=project)
        self.assertContains(self.client.get('/sara/reels/'), 'X-Amz-Signature')


@R2
class PageTests(TestCase):
    def page(self, user, name, arabic=False):
        self.client.force_login(user)
        self.client.cookies['skillifly_lang'] = 'ar' if arabic else 'en'
        return self.client.get(reverse(('arabic_' if arabic else '') + name))

    def test_monthly_subscriber_is_asked_to_upgrade(self):
        user = make_editor()
        give_payment(user, plan_days=30)
        self.assertContains(self.page(user, 'dashboard'), 'id="annual-upsell"')
        self.assertContains(self.page(user, 'dashboard', True), 'رقِّ إلى السنوي · 799 جنيه')
        self.assertContains(self.page(user, 'upload_video'), 'Upgrade to annual to upload your videos')
        self.assertContains(self.page(user, 'upload_video', True), 'أنت على الباقة الشهرية')

    def test_annual_subscriber_sees_the_count_and_the_new_label(self):
        user = annual_user()
        page = self.page(user, 'dashboard')
        self.assertContains(page, '0 of 10 videos uploaded')
        self.assertContains(page, '>New</span>')
        self.assertNotContains(page, 'id="annual-upsell"')
        self.assertContains(self.page(user, 'dashboard', True), '>جديد</span>')
        upload = self.page(user, 'upload_video', True)
        self.assertContains(upload, 'id="vu-buy-storage"')
        self.assertContains(upload, '100 جنيه في السنة')

    def test_free_user_is_not_shown_the_monthly_message(self):
        page = self.page(make_editor(), 'dashboard')
        self.assertNotContains(page, 'id="annual-upsell"')

    def test_countdown_and_renew_link(self):
        user = long_annual()
        pack = give_pack(user, ended_days_ago=18)
        for age in range(100, 89, -1):   # 11 videos, one over the plan's 10
            clip(user, age)
        for name in ('dashboard', 'upload_video'):
            for arabic in (False, True):
                page = self.page(user, name, arabic)
                self.assertContains(page, 'id="storage-countdown"')
                self.assertContains(page, f'/manual-pay/storage_10gb/?renew={pack.pk}')
        self.assertContains(self.page(user, 'upload_video', True), 'سيُحذف')
