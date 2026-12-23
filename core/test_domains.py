"""Custom domains on Vercel (core/domains.py and /dashboard/domain/)."""
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.urls import reverse

from core import domains
from core.forms import CustomDomainForm
from core.models import CustomDomain
from core.testing_helpers import FakeResp, give_payment, make_editor

ON = override_settings(VERCEL_API_TOKEN='test-token', VERCEL_PROJECT_ID='prj_x', VERCEL_TEAM_ID='team_x')
OFF = override_settings(VERCEL_API_TOKEN='')
GOOD = {'misconfigured': False}
BAD = {'misconfigured': True, 'recommendedIPv4': [{'rank': 2, 'value': ['76.76.21.21']}, {'rank': 1, 'value': ['216.198.79.1', '64.29.17.1']}],
       'recommendedCNAME': [{'rank': 1, 'value': 'abc.vercel-dns-017.com.'}]}


class FakeVercel:
    """Answers like api.vercel.com and remembers the calls."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def __call__(self, method, url, **kwargs):
        name = ('config' if url.endswith('/config') else 'verify' if url.endswith('/verify') else
                {'GET': 'get', 'POST': 'add', 'DELETE': 'delete'}[method])
        self.calls.append(name)
        answer = self.answers.get(name, (404, {'error': {'code': 'not_found'}}))
        if isinstance(answer, Exception):
            raise answer
        status, data = answer if isinstance(answer, tuple) else (200, answer)
        response = FakeResp(json_data=data)
        response.status_code, response.content = status, b'x'
        return response


class DomainCase(TestCase):
    def setUp(self):
        self.user = make_editor('omar')
        give_payment(self.user, plan_days=365)
        self.client.force_login(self.user)
        patcher = mock.patch('core.domains.socket.gethostbyname', return_value='156.67.217.227')
        self.dns = patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, name='omar.com', **fields):
        return CustomDomain.objects.create(user=self.user, domain=name, **fields)

    def vercel(self, **answers):
        fake = FakeVercel(**answers)
        patcher = mock.patch('core.domains.requests.request', side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


@ON
class CheckTests(DomainCase):
    def test_new_domain_is_added_and_goes_live(self):
        fake = self.vercel(add={'verified': True, 'apexName': 'omar.com'}, config=GOOD)
        row = self.save()
        self.assertEqual(domains.check(row)['state'], 'live')
        self.assertEqual(fake.calls, ['get', 'add', 'config'])
        row.refresh_from_db()
        self.assertTrue(row.is_active and row.dns_verified_at)

    def test_wrong_dns_shows_the_record_and_turns_the_domain_off(self):
        self.vercel(get={'verified': True, 'apexName': 'omar.com'}, config=BAD)
        row = self.save(is_active=True)
        result = domains.check(row)
        self.assertEqual((result['state'], result['address']), ('dns', '156.67.217.227'))
        self.assertEqual(result['record'], {'type': 'A', 'host': '@', 'value': '216.198.79.1'})
        row.refresh_from_db()
        self.assertFalse(row.is_active)

    def test_subdomain_gets_a_cname(self):
        self.vercel(get={'verified': True, 'apexName': 'omar.com'}, config=BAD)
        self.assertEqual(domains.check(self.save('work.omar.com'))['record'],
                         {'type': 'CNAME', 'host': 'work', 'value': 'abc.vercel-dns-017.com'})

    def test_domain_of_another_account_needs_a_txt_record(self):
        waiting = {'verified': False, 'apexName': 'omar.com', 'verification': [
            {'type': 'TXT', 'domain': '_vercel.omar.com', 'value': 'vc-domain-verify=omar.com,1', 'reason': 'x'}]}
        self.vercel(get=waiting, verify=(400, {'error': {'code': 'missing_txt_record'}}), config=GOOD)
        result = domains.check(self.save())
        self.assertEqual((result['state'], result['ownership']), (
            'ownership', [{'type': 'TXT', 'host': '_vercel', 'value': 'vc-domain-verify=omar.com,1'}]))

    def test_refused_domain(self):
        self.vercel(add=(409, {'error': {'code': 'domain_already_in_use'}}))
        self.assertEqual(domains.check(self.save())['state'], 'taken')

    def test_trouble_at_vercel_changes_nothing(self):
        row = self.save(is_active=True)
        ok = {'verified': True, 'apexName': 'omar.com'}
        for answers in ({'get': requests.Timeout('t')}, {'get': (500, {})}, {'get': (401, {})}, {'get': ok, 'config': (403, {})}):
            with self.subTest(answers=answers):
                with mock.patch('core.domains.requests.request', side_effect=FakeVercel(**answers)), self.assertLogs('core', 'WARNING') as logs:
                    self.assertEqual(domains.check(row)['state'], 'unknown')
                self.assertNotIn('test-token', ''.join(logs.output))
                row.refresh_from_db()
                self.assertTrue(row.is_active)

    def test_release_never_touches_our_own_or_a_used_domain(self):
        fake = self.vercel(delete={})
        self.save('used.com')
        for name in ('', 'skillifly.cloud', 'www.skillifly.cloud', 'x.skillifly.cloud', 'used.com'):
            domains.release(name)
        self.assertEqual(fake.calls, [])
        domains.release('old.com')
        self.assertEqual(fake.calls, ['delete'])

    @override_settings(CRON_SECRET='s3cret')
    def test_daily_job_checks_paying_users_only(self):
        self.save(is_active=True)
        CustomDomain.objects.create(user=make_editor('free'), domain='free.com', is_active=True)
        self.vercel(get={'verified': True, 'apexName': 'omar.com'}, config=BAD)
        response = self.client.get(reverse('video_cleanup_task'), headers={'Authorization': 'Bearer s3cret'})
        self.assertEqual(response.json()['domains'], {'dns': 1})
        self.assertEqual(list(CustomDomain.objects.filter(is_active=True).values_list('domain', flat=True)), ['free.com'])


@OFF
class WithoutTokenTests(DomainCase):
    def test_only_the_dns_is_checked(self):
        row = self.save()
        with mock.patch('core.domains.requests.request') as request:
            self.assertEqual(domains.check(row)['state'], 'dns')
            self.dns.return_value = '216.198.79.65'
            self.assertEqual(domains.check(row)['state'], 'waiting')   # nobody added it to the project yet
            row.is_active = True
            self.assertEqual(domains.check(row)['state'], 'live')
            self.dns.side_effect = OSError
            self.assertEqual(domains.check(row)['state'], 'dns')
        request.assert_not_called()

    def test_host_label(self):
        for name, host in (('a.com', '@'), ('w.a.com', 'w'), ('a.com.eg', '@'), ('w.a.com.eg', 'w'), ('x.y.a.film', 'x.y'), ('a.co', '@')):
            self.assertEqual(domains.host_label(name), host, name)


class PageTests(DomainCase):
    @ON
    def test_every_state_in_both_languages(self):
        self.save()
        record = {'type': 'A', 'host': '@', 'value': '216.198.79.1'}
        states = ('live', 'dns', 'ownership', 'taken', 'waiting', 'unknown')
        for name, state in [(n, s) for n in ('custom_domain', 'arabic_custom_domain') for s in states]:
            result = {'state': state, 'record': record, 'address': '1.2.3.4',
                      'ownership': [{'type': 'TXT', 'host': '_vercel', 'value': 'vc=1'}] if state == 'ownership' else []}
            with self.subTest(state=state, page=name), mock.patch('core.domains.check', return_value=result):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, '156.67.217.227')   # the server that is gone
                self.assertEqual(b'216.198.79.1' in response.content, state in ('dns', 'ownership', 'unknown'))

    @ON
    def test_save_change_and_disconnect(self):
        fake = self.vercel(add={'verified': True, 'apexName': 'omar.com'}, config=BAD, delete={})
        url = reverse('custom_domain')
        self.assertContains(self.client.get(url), 'Enter your domain')
        self.assertRedirects(self.client.post(url, {'domain': 'https://Omar.com/work'}), url)
        row = CustomDomain.objects.get(user=self.user)
        self.assertEqual(row.domain, 'omar.com')
        fake.calls.clear()
        self.client.post(url, {'domain': 'omar.film'})
        self.assertEqual(fake.calls, ['delete'])
        CustomDomain.objects.update(is_active=True)
        self.client.post(url, {'domain': 'omar.film'})   # saved again unchanged: still live, still ours
        self.assertEqual(fake.calls, ['delete'])
        self.assertTrue(CustomDomain.objects.get().is_active)
        self.client.post(url, {'action': 'remove'})
        row.refresh_from_db()
        self.assertEqual((row.domain, row.is_active, row.dns_verified_at), ('', False, None))
        self.assertEqual(fake.calls, ['delete', 'delete'])

    def test_a_refused_name_keeps_the_saved_domain(self):
        self.save()
        response = self.client.post(reverse('arabic_custom_domain'), {'domain': 'not a domain'})
        self.assertContains(response, 'اكتب نطاقًا صحيحًا')
        self.assertContains(response, '<bdi class="name" dir="ltr">omar.com</bdi>', html=True)

    def test_page_needs_a_paid_plan(self):
        from core.models import UserPayment
        UserPayment.objects.all().delete()
        self.assertRedirects(self.client.get(reverse('custom_domain')), reverse('payment'), fetch_redirect_response=False)

    def test_accepted_names(self):
        self.save('taken.com')
        mine = CustomDomain(user=make_editor('mona'))
        cases = {' WWW.Mona.com ': 'www.mona.com', 'http://mona.com:80/x?y': 'mona.com', 'موقع.com': 'xn--4gbrim.com', 'mona.com.': 'mona.com',
                 '1.2.3.4': None, 'mona': None, 'a b.com': None, 'x.skillifly.cloud': None, 'x.vercel.app': None, 'taken.com': None,
                 '-a.com': None, '': None, 'lvh.me': None}
        for typed, expected in cases.items():
            with self.subTest(typed=typed):
                form = CustomDomainForm({'domain': typed}, instance=mine)
                self.assertEqual(form.cleaned_data['domain'] if form.is_valid() else None, expected, form.errors)
