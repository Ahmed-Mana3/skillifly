"""Skillifly Rewards: points, "3 services, the 3rd on us", tiers, badges, claims and the manage tools."""
from django.test import TestCase
from django.urls import reverse

from core import activation, client_hub as ch, rewards
from core.models import ClientReview, ClientService, FreeEdit, Profile
from core.testing_helpers import make_editor


def editor(username):
    user = make_editor(username)
    Profile.objects.create(user=user, is_public=True)
    return user


def confirmed(client, n=1, who=None):
    for i in range(n):
        ClientService.objects.create(client=client, editor=who, title=f'Job {i}', status='confirmed')


class PointsTests(TestCase):
    def setUp(self):
        self.buyer = make_editor('buyer', account_type='client')
        self.ed = editor('ed_a')

    def test_points_add_up_and_reviews_are_capped(self):
        confirmed(self.buyer, 1, self.ed)
        ClientService.objects.create(client=self.buyer, title='Not yet', status='pending')
        for i in range(5):
            ClientReview.objects.create(user=editor(f'r{i}'), reviewer=self.buyer, user_name='B', content='ok', rating=5)
        ClientReview.objects.create(user=self.ed, reviewer=self.buyer, user_name='B', content='again', rating=5)
        activation.track(self.buyer, 'service_request_interest')
        expected = rewards.POINTS_PER_SERVICE + rewards.REVIEW_CAP * rewards.REVIEW_POINTS + rewards.WAITLIST_POINTS
        self.assertEqual(rewards.total_points(self.buyer), expected)

    def test_two_services_unlock_the_third_once(self):
        confirmed(self.buyer, 1)
        self.assertEqual(rewards.sync(self.buyer), 0)
        confirmed(self.buyer, 1)
        self.assertEqual(rewards.sync(self.buyer), 1)
        self.assertEqual(rewards.sync(self.buyer), 0)  # idempotent
        grant = FreeEdit.objects.get(client=self.buyer)
        self.assertEqual((grant.source, grant.status), ('loyalty', 'available'))
        self.assertEqual(list(ch.usable_free_edits(self.buyer)), [grant])  # spent like any free edit
        confirmed(self.buyer, 2)
        rewards.sync(self.buyer)
        self.assertEqual(FreeEdit.objects.filter(client=self.buyer, source='loyalty').count(), 2)

    def test_summary_tier_stamps_and_badges(self):
        confirmed(self.buyer, 3)
        rewards.sync(self.buyer)
        s = rewards.summary(self.buyer)
        self.assertEqual(s['points'], 300)
        self.assertEqual(s['tier']['key'], 'silver')
        self.assertEqual(s['tier']['next_name'], 'Gold')
        self.assertEqual(s['rewards_ready'], 1)
        self.assertTrue(all(st['filled'] for st in s['stamps']))
        unlocked = {b['key'] for b in s['badges'] if b['unlocked']}
        self.assertEqual(unlocked, {'first_service', 'reward', 'regular'})
        self.assertEqual(rewards.summary(self.buyer, arabic=True)['tier']['name'], 'فضي')

    def test_halfway_card(self):
        confirmed(self.buyer, 1)
        s = rewards.summary(self.buyer)
        self.assertEqual((s['in_cycle'], s['to_reward'], s['cycle_pct']), (100, 100, 50))
        self.assertEqual([st['filled'] for st in s['stamps']], [True, False, False])


class ClientRewardsPageTests(TestCase):
    def setUp(self):
        self.buyer = make_editor('buyer', first_name='Mona', account_type='client')
        self.ed = editor('ed_a')
        self.client.force_login(self.buyer)
        self.url = reverse('client_rewards')

    def test_page_renders_card_punch_badges(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'Skillifly Rewards')
        self.assertContains(r, '3 services, the 3rd')
        self.assertContains(r, 'Achievements')
        self.assertContains(r, '200 points to your free service')

    def test_claim_waits_for_confirmation(self):
        r = self.client.post(self.url, {'editor_handle': '@ed_a', 'title': 'Four reels for launch', 'amount': '1,500'})
        self.assertRedirects(r, self.url + '#history', fetch_redirect_response=False)
        claim = ClientService.objects.get(client=self.buyer)
        self.assertEqual((claim.status, claim.editor, claim.amount), ('pending', self.ed, 1500))
        self.assertEqual(rewards.total_points(self.buyer), 0)
        self.assertContains(self.client.get(self.url), 'Waiting for confirmation')

    def test_bad_claims_are_refused(self):
        for data in ({'editor_handle': 'nobody', 'title': 'Four reels'}, {'editor_handle': 'ed_a', 'title': 'x'},
                     {'editor_handle': 'ed_a', 'title': 'Four reels', 'amount': 'lots'}):
            self.assertEqual(self.client.post(self.url, data).status_code, 400, data)
        for i in range(3):
            ClientService.objects.create(client=self.buyer, title=f'c{i}')
        self.assertEqual(self.client.post(self.url, {'editor_handle': 'ed_a', 'title': 'Four reels'}).status_code, 400)
        self.assertEqual(ClientService.objects.filter(client=self.buyer).count(), 3)

    def test_dashboard_shows_rewards_and_free_service(self):
        confirmed(self.buyer, 2)
        r = self.client.get(reverse('client_dashboard'))
        self.assertContains(r, 'Every project <em>pays you back.</em>', html=False)
        self.assertContains(r, 'Your next service is <em>on us.</em>', html=False)
        self.assertContains(r, 'Use your free service')
        self.assertContains(r, 'Member · 200 pts')

    def test_arabic_pages(self):
        r = self.client.get(reverse('arabic_client_rewards'))
        self.assertContains(r, 'مكافآت سكيليفلاي')
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(self.client.get(reverse('arabic_client_dashboard')), '3 خدمات، والثالثة')

    def test_editors_cannot_open_it(self):
        self.client.force_login(self.ed)
        self.assertRedirects(self.client.get(self.url), reverse('dashboard'), fetch_redirect_response=False)


class ManageRewardsTests(TestCase):
    def setUp(self):
        self.admin = make_editor('boss', is_superuser=True, is_staff=True)
        self.buyer = make_editor('buyer', account_type='client')
        self.ed = editor('ed_a')
        self.client.force_login(self.admin)
        self.url = reverse('manage_free_edits')

    def test_confirm_claim_adds_points_and_unlocks_reward(self):
        confirmed(self.buyer, 1)
        claim = ClientService.objects.create(client=self.buyer, editor=self.ed, title='Reels', logged_by=self.buyer)
        self.assertContains(self.client.get(self.url), 'Rewards: claims to confirm')
        self.client.post(self.url, {'action': 'confirm_service', 'id': claim.pk})
        claim.refresh_from_db()
        self.assertEqual(claim.status, 'confirmed')
        self.assertEqual(claim.logged_by, self.buyer)  # the client claimed it; confirming keeps that
        self.assertTrue(FreeEdit.objects.filter(client=self.buyer, source='loyalty').exists())

    def test_reject_claim(self):
        claim = ClientService.objects.create(client=self.buyer, title='Reels')
        self.client.post(self.url, {'action': 'reject_service', 'id': claim.pk})
        self.assertEqual(ClientService.objects.get(pk=claim.pk).status, 'rejected')
        self.assertEqual(rewards.total_points(self.buyer), 0)

    def test_log_service(self):
        self.client.post(self.url, {'action': 'log_service', 'client': 'buyer', 'editor': 'ed_a', 'title': 'Brand film', 'amount': '9000'})
        s = ClientService.objects.get(client=self.buyer)
        self.assertEqual((s.status, s.editor, s.amount, s.logged_by), ('confirmed', self.ed, 9000, self.admin))
        self.client.post(self.url, {'action': 'log_service', 'client': 'ed_a', 'title': 'Brand film'})
        self.client.post(self.url, {'action': 'log_service', 'client': 'buyer', 'editor': 'ghost', 'title': 'Brand film'})
        self.assertEqual(ClientService.objects.count(), 1)

    def test_journey_shows_services(self):
        ClientService.objects.create(client=self.buyer, editor=self.ed, title='Reels')
        r = self.client.get(reverse('manage_user_journey', args=[self.buyer.pk]))
        self.assertContains(r, 'Claimed rewards points for a service with @ed_a')
