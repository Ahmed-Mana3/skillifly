"""The card (Fawaterk) checkout charges the same discounted price as the receipt checkout."""
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from core.models import DiscountCode, School, SchoolStudent, SiteSettings, UserPayment
from core.testing_helpers import make_editor

MADE = {'status': 'success', 'data': {'intent_key': 'KEY1', 'url': 'https://pay.example/1'}}


class CardCouponTests(TestCase):
    def setUp(self):
        self.user = make_editor()
        self.client.force_login(self.user)
        SiteSettings.objects.create(banner_coupon_code='SKILLIFLY2026', banner_discount_percentage=25)

    def coupon(self, **kw):
        return DiscountCode.objects.create(owner=make_editor('affiliate'), **kw)

    def checkout(self, plan='pro_annual', coupon=None, arabic=False):
        url = reverse('arabic_fawaterk_checkout' if arabic else 'fawaterk_checkout', args=[plan])
        if coupon:
            url += f'?coupon={coupon}'
        with mock.patch('payments.views.fw_service.create_transaction', return_value=MADE) as create:
            response = self.client.get(url)
        return response, create

    def charged(self, create):
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs['cart_total'], kwargs['cart_items'][0]['price'])
        return kwargs['cart_total']

    def test_no_coupon_charges_full_price(self):
        _, create = self.checkout()
        self.assertEqual(self.charged(create), '799.00')
        self.assertIsNone(UserPayment.objects.get().discount_code_used)

    def test_banner_code_in_both_languages(self):
        for arabic in (False, True):
            UserPayment.objects.all().delete()
            response, create = self.checkout(coupon='skillifly2026', arabic=arabic)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.charged(create), '599.25')
            payment = UserPayment.objects.get()
            self.assertEqual((payment.amount, payment.discount_code_used, payment.status),
                             (599.25, 'SKILLIFLY2026', 'pending'))
            self.assertEqual(create.call_args.kwargs['pay_load']['coupon'], 'SKILLIFLY2026')

    def test_discount_code_counts_once_when_paid(self):
        code = self.coupon(code='HALF', discount_percentage=50, is_active=True)
        _, create = self.checkout(plan='monthly', coupon='HALF')
        self.assertEqual(self.charged(create), '49.50')
        code.refresh_from_db()
        self.assertEqual(code.usage_count, 0)   # not counted before payment
        paid = {'data': {'payment_status': 'paid'}}
        with mock.patch('payments.views.fw_service.get_transaction_data', return_value=paid):
            self.client.get(reverse('fawaterk_success'))
        with mock.patch('payments.views.fw_service.verify_paid_webhook', return_value=True):
            self.client.post('/webhooks/fawaterak_json/', {
                'payment_status': 'paid', 'invoice_key': 'KEY1',
                'pay_load': {'user_id': self.user.id, 'plan_type': 'monthly'},
            }, content_type='application/json')
        code.refresh_from_db()
        self.assertEqual((code.usage_count, UserPayment.objects.get().status), (1, 'paid'))

    def test_unknown_or_inactive_code_charges_full_price(self):
        self.coupon(code='OLD', discount_percentage=50, is_active=False)
        for coupon in ('NOPE', 'OLD'):
            UserPayment.objects.all().delete()
            _, create = self.checkout(coupon=coupon)
            self.assertEqual(self.charged(create), '799.00')
            self.assertIsNone(UserPayment.objects.get().discount_code_used)

    def test_free_code_goes_to_the_manual_page_without_a_card_payment(self):
        self.coupon(code='FREE', discount_percentage=100, is_active=True)
        response, create = self.checkout(coupon='FREE', arabic=True)
        self.assertRedirects(response, reverse('arabic_manual_payment', args=['pro_annual']) + '?coupon=FREE',
                             fetch_redirect_response=False)
        create.assert_not_called()
        self.assertFalse(UserPayment.objects.exists())

    def test_school_code(self):
        school = School.objects.create(name='Serb Skool', discount_code='SERB')
        response, create = self.checkout(coupon='SERB')   # not a student yet: free month on the manual page
        self.assertRedirects(response, reverse('manual_payment', args=['pro_annual']) + '?coupon=SERB',
                             fetch_redirect_response=False)
        create.assert_not_called()
        SchoolStudent.objects.create(school=school, user=self.user)
        _, create = self.checkout(coupon='SERB')
        self.assertEqual(self.charged(create), '599.25')

    def test_storage_takes_no_coupon(self):
        with mock.patch('core.models.CustomUser.has_active_annual_plan', new_callable=mock.PropertyMock,
                        return_value=True):
            _, create = self.checkout(plan='storage_10gb', coupon='SKILLIFLY2026')
        self.assertEqual(self.charged(create), '100.00')
