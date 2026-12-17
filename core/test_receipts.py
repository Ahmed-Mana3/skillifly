"""Receipt review (/manage/receipts/): the queue, approve / reject / reopen and what each does to the plan."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import receipts as rc
from core.models import ManualPayment, Profile, Subscription, UserPayment
from core.testing_helpers import make_editor


def plan(user, amount=99, days=30, status='paid', at=None):
    sub, _ = Subscription.objects.get_or_create(name=f'Plan{days}', duration=1, days=days)
    p = UserPayment.objects.create(user=user, subscription=sub, amount=amount, status=status)
    if at:
        UserPayment.objects.filter(pk=p.pk).update(date=at)
        p.refresh_from_db()
    return p


def receipt(user, amount=99, sender='01012345678', status='verified', payment=None, **extra):
    return ManualPayment.objects.create(user=user, plan_type='monthly', amount_expected=amount, sender_identifier=sender,
                                        receipt_image='receipts/x.png', status=status, user_payment=payment, **extra)


class ReceiptLogicTests(TestCase):
    def setUp(self):
        self.admin = make_editor('boss', is_superuser=True, is_staff=True)
        self.user = make_editor('sara')
        Profile.objects.update_or_create(user=self.user, defaults={'is_public': True})

    def test_old_receipts_are_matched_to_the_plan_created_with_them(self):
        m = receipt(self.user)
        ManualPayment.objects.filter(pk=m.pk).update(created_at=timezone.now() - timedelta(days=5))
        m.refresh_from_db()
        plan(self.user, 449, at=m.created_at + timedelta(seconds=40))            # other amount
        right = plan(self.user, 99, at=m.created_at + timedelta(seconds=2))
        plan(self.user, 99, at=m.created_at + timedelta(hours=2))                # too late
        self.assertEqual(rc.link_payments([m])[0].payment, right)

    def test_two_receipts_never_claim_the_same_plan(self):
        a, b = receipt(self.user), receipt(self.user)
        p1, p2 = plan(self.user), plan(self.user)
        rc.link_payments([a, b])
        self.assertEqual({a.payment, b.payment}, {p1, p2})

    def test_reject_turns_the_plan_off_and_hides_the_portfolio(self):
        p = plan(self.user)
        m = receipt(self.user, payment=p)
        rc.reject(m, self.admin, rc.reason_text('fake', 'cropped date'))
        p.refresh_from_db()
        m.refresh_from_db()
        self.assertEqual(p.status, 'rejected')
        self.assertEqual((m.status, m.reviewed_by), ('rejected', self.admin))
        self.assertEqual(m.rejection_reason, 'Edited or fake screenshot: cropped date')
        self.assertFalse(Profile.objects.get(user=self.user).is_public)

    def test_reject_keeps_the_portfolio_up_when_another_plan_runs(self):
        plan(self.user, 449, days=365)
        m = receipt(self.user, payment=plan(self.user))
        rc.reject(m, self.admin, 'The money never arrived')
        self.assertTrue(Profile.objects.get(user=self.user).is_public)

    def test_approve_confirms_and_can_undo_a_rejection(self):
        p = plan(self.user)
        m = receipt(self.user, payment=p)
        rc.reject(m, self.admin, 'x')
        rc.approve(m, self.admin)
        p.refresh_from_db()
        self.assertEqual((p.status, m.status, m.rejection_reason), ('paid', 'verified', None))
        self.assertTrue(Profile.objects.get(user=self.user).is_public)
        self.assertFalse(rc.unreviewed().exists())

    def test_approve_switches_a_plan_on_when_none_was_made(self):
        Profile.objects.filter(user=self.user).update(is_public=False)
        m = receipt(self.user, status='pending')
        payment = rc.approve(m, self.admin)
        self.assertEqual((payment.status, payment.amount, payment.subscription.days), ('paid', Decimal('99'), 30))
        self.assertEqual(m.user_payment, payment)
        self.assertTrue(Profile.objects.get(user=self.user).is_public)

    def test_reopen_puts_it_back_in_the_queue(self):
        m = receipt(self.user, payment=plan(self.user))
        rc.approve(m, self.admin)
        rc.reopen(m)
        self.assertEqual(list(rc.unreviewed()), [m])

    def test_flags_catch_a_sender_shared_between_accounts_and_missing_plans(self):
        other = make_editor('omar')
        receipt(other, sender='+20 101 234 5678')
        m = receipt(self.user, sender='01012345678', amount=50)
        [m] = rc.annotate([ManualPayment.objects.select_related('user').get(pk=m.pk)])
        texts = [t for _, t in m.flags]
        self.assertIn('Same sender as @omar', texts)
        self.assertIn('No plan found for this receipt', texts)
        self.assertIn('49% under the 99 EGP price, no coupon', texts)
        self.assertTrue(m.flagged)

    def test_sender_key(self):
        self.assertEqual(rc.sender_key('+20 101-234-5678'), rc.sender_key('01012345678'))
        self.assertEqual(rc.sender_key('@Sara.Pay '), 'sara.pay')


class ReceiptPageTests(TestCase):
    def setUp(self):
        self.admin = make_editor('boss', is_superuser=True, is_staff=True)
        self.user = make_editor('sara', first_name='Sara')
        self.url = reverse('manage_receipts')

    def test_superusers_only(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_queue_lists_unchecked_receipts_and_tabs_count(self):
        receipt(self.user, payment=plan(self.user))
        done = receipt(make_editor('omar'), reviewed_at=timezone.now(), reviewed_by=self.admin)
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertEqual([m.user.username for m in r.context['rows']], ['sara'])
        self.assertEqual({t['key']: t['count'] for t in r.context['tabs']},
                         {'todo': 1, 'approved': 1, 'rejected': 0, 'all': 2})
        for text in ('Payment <em>receipts</em>', 'Live, unchecked', 'Reject and turn plan off', '01012345678'):
            self.assertContains(r, text)
        r = self.client.get(self.url, {'tab': 'approved'})
        self.assertEqual(r.context['rows'], [done])
        self.assertContains(r, 'Check again')

    def test_search(self):
        receipt(self.user)
        receipt(make_editor('omar'), sender='01155555555')
        self.client.force_login(self.admin)
        r = self.client.get(self.url, {'q': '0115'})
        self.assertEqual([m.user.username for m in r.context['rows']], ['omar'])

    def test_actions(self):
        p = plan(self.user)
        m = receipt(self.user, payment=p)
        self.client.force_login(self.admin)
        r = self.client.post(self.url + '?tab=todo', {'action': 'reject', 'id': m.pk})
        self.assertRedirects(r, self.url + '?tab=todo', fetch_redirect_response=False)
        m.refresh_from_db()
        self.assertIsNone(m.reviewed_at)                 # a reason is required
        self.client.post(self.url, {'action': 'reject', 'id': m.pk, 'reason': 'not_received'})
        m.refresh_from_db()
        p.refresh_from_db()
        self.assertEqual((m.status, p.status), ('rejected', 'rejected'))
        self.client.post(self.url, {'action': 'approve', 'id': m.pk})
        p.refresh_from_db()
        self.assertEqual(p.status, 'paid')

    def test_upload_links_the_receipt_to_its_plan(self):
        import io
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image

        buf = io.BytesIO()
        Image.new('RGB', (20, 20), 'white').save(buf, format='PNG')
        self.client.force_login(self.user)
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.client.post(reverse('manual_payment', args=['monthly']), {
                'payment_method': 'vodafone', 'sender_identifier': '01012345678',
                'receipt_image': SimpleUploadedFile('r.png', buf.getvalue(), content_type='image/png')})
        m = ManualPayment.objects.get(user=self.user)
        self.assertEqual((m.user_payment.status, m.user_payment.amount), ('paid', Decimal('99')))
        self.assertIsNone(m.reviewed_at)

    def test_hub_links_here(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('manage_dashboard')), f'href="{self.url}"')
