"""Client dashboard rebuild: video explorer, free edits (client side + /manage/free-edits/)."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import client_hub as ch
from core.models import ClientReview, FreeEdit, PersonalInfo, Profile, Project, Showcase
from core.testing_helpers import make_editor

YT = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'


def showcased(username, name, projects=(), rating=None):
    """An editor listed in /hire/ (published showcase) with the given (title, video_type, url) projects."""
    user = make_editor(username, first_name=name, last_name='')
    profile = Profile.objects.create(user=user, is_public=True)
    PersonalInfo.objects.create(user=user, full_name=name, title='Editor', email=f'{username}@example.com',
                                phone='', bio='', booking_url=f'https://cal.example.com/{username}')
    Showcase.objects.create(profile=profile)
    for i, (title, kind, url) in enumerate(projects):
        Project.objects.create(user=user, title=title, video_type=kind, url=url, order=i)
    if rating:
        ClientReview.objects.create(user=user, user_name='A client', content='Great', rating=rating)
    return user


class StyleDetectionTests(TestCase):
    def test_english_and_arabic_keywords(self):
        self.assertEqual(ch.detect_styles('Product ad for a dental clinic'), ['ads'])
        self.assertEqual(ch.detect_styles('إعلان لمصنع أثاث'), ['ads'])
        self.assertEqual(ch.detect_styles('Professional PodCast'), ['podcast'])
        self.assertEqual(ch.detect_styles('بودكاست مع ضيف'), ['podcast'])
        self.assertIn('motion', ch.detect_styles('Motion Graphics Showreel'))

    def test_short_words_match_whole_words_only(self):
        self.assertEqual(ch.detect_styles('Shadow play in a said moment'), [])
        self.assertEqual(ch.detect_styles('AI generated trailer'), ['story', 'ai'])

    def test_nothing_to_read(self):
        self.assertEqual(ch.detect_styles('', None), [])


class VideoFeedTests(TestCase):
    def setUp(self):
        self.a = showcased('ed_a', 'Ali', [('Ad one', 'reel', YT), ('Ad two', 'reel', YT), ('Ad three', 'long', YT)], rating=5)
        self.b = showcased('ed_b', 'Bea', [('Podcast cut', 'long', YT)])

    def cards(self):
        from core import views
        return views._client_editor_cards()

    def test_editors_take_turns_best_rated_first(self):
        feed = ch.video_feed(self.cards())
        self.assertEqual([v['title'] for v in feed], ['Ad one', 'Podcast cut', 'Ad two', 'Ad three'])

    def test_youtube_video_gets_player_and_thumbnail(self):
        v = ch.video_feed(self.cards())[0]
        self.assertEqual(v['embed'], 'https://www.youtube.com/embed/dQw4w9WgXcQ')
        self.assertEqual(v['thumb'], 'https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg')
        self.assertEqual(v['format'], 'reel')

    def test_unsafe_links_never_reach_the_page(self):
        Project.objects.create(user=self.b, title='Sneaky', video_type='long',
                               url='javascript:alert(1)//cloudflarestream.com/watch', order=9)
        titles = [v['title'] for v in ch.video_feed(self.cards())]
        self.assertNotIn('Sneaky', titles)  # no safe player, thumbnail or link: dropped

    def test_client_accounts_and_hidden_profiles_are_not_listed(self):
        Profile.objects.filter(user=self.b).update(is_public=False)
        self.assertEqual({v['editor']['username'] for v in ch.video_feed(self.cards())}, {'ed_a'})


class ClientDashboardTests(TestCase):
    def setUp(self):
        showcased('ed_a', 'Ali', [('Brand ad', 'reel', YT), ('Long podcast', 'long', YT)], rating=5)
        self.client_user = make_editor('buyer', first_name='Mona', account_type='client')
        self.client.force_login(self.client_user)

    def test_dashboard_leads_with_videos_and_goals(self):
        r = self.client.get(reverse('client_dashboard'))
        self.assertContains(r, 'Welcome back, Mona')
        self.assertContains(r, 'What are you making?')
        self.assertContains(r, 'Request a service')
        self.assertContains(r, 'Coming soon')
        self.assertContains(r, reverse('client_videos') + '?format=reel')
        self.assertContains(r, 'data-video=')
        self.assertContains(r, 'id="ch-videos-data"')
        self.assertContains(r, 'Top-rated editors')
        self.assertContains(r, reverse('client_reviews'))
        self.assertNotContains(r, 'You have a free edit')

    def test_free_edit_banner_shows_when_granted(self):
        FreeEdit.objects.create(client=self.client_user)
        r = self.client.get(reverse('client_dashboard'))
        self.assertContains(r, 'You have a <em>free edit.</em>')
        self.assertContains(r, reverse('client_free_edit'))
        self.assertContains(r, '"free_edit": "%s?editor=ed_a"' % reverse('client_free_edit'))

    def test_expired_free_edit_is_not_offered(self):
        FreeEdit.objects.create(client=self.client_user, expires_at=timezone.now() - timedelta(days=1))
        self.assertNotContains(self.client.get(reverse('client_dashboard')), 'You have a free edit')

    def test_running_job_shows_progress(self):
        editor = PersonalInfo.objects.get(full_name='Ali').user
        FreeEdit.objects.create(client=self.client_user, editor=editor, status='in_progress',
                                video_format='reel', requested_at=timezone.now())
        r = self.client.get(reverse('client_dashboard'))
        self.assertContains(r, 'With Ali')
        self.assertContains(r, 'class="is-done">Request sent')

    def test_request_service_waitlist_is_recorded_once(self):
        from core.models import ActivationEvent
        url = reverse('client_request_service_notify')
        self.assertContains(self.client.get(reverse('client_dashboard')), "Notify me when it's live")
        r = self.client.post(url, {'lang': 'en'})
        self.assertRedirects(r, reverse('client_dashboard') + '#request-service', fetch_redirect_response=False)
        self.client.post(url, {'lang': 'ar'})
        self.assertEqual(ActivationEvent.objects.filter(user=self.client_user, name='service_request_interest').count(), 1)
        self.assertContains(self.client.get(reverse('client_dashboard')), "on the list")
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_arabic_dashboard(self):
        r = self.client.get(reverse('arabic_client_dashboard'))
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, 'ما الذي تريد صناعته؟')
        self.assertContains(r, reverse('arabic_client_videos'))

    def test_editors_are_sent_to_their_own_dashboard(self):
        self.client.force_login(make_editor('someone'))
        self.assertRedirects(self.client.get(reverse('client_videos')), reverse('dashboard'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('client_free_edit')), reverse('dashboard'), fetch_redirect_response=False)


class VideoExplorerTests(TestCase):
    def setUp(self):
        showcased('ed_a', 'Ali', [('Brand ad', 'reel', YT), ('Motion explainer', 'long', YT)], rating=4)
        showcased('ed_b', 'Bea', [('Podcast episode', 'long', YT)])
        self.client.force_login(make_editor('buyer', account_type='client'))

    def titles(self, **params):
        r = self.client.get(reverse('client_videos'), params)
        self.assertEqual(r.status_code, 200)
        return [v['title'] for v in r.context['videos']]

    def test_filters(self):
        self.assertEqual(len(self.titles()), 3)
        self.assertEqual(self.titles(format='reel'), ['Brand ad'])
        self.assertEqual(self.titles(style='podcast'), ['Podcast episode'])
        self.assertEqual(sorted(self.titles(editor='ed_a')), ['Brand ad', 'Motion explainer'])
        self.assertEqual(self.titles(format='long', style='motion'), ['Motion explainer'])

    def test_unknown_values_are_ignored(self):
        self.assertEqual(len(self.titles(format='square', style='nope', editor='ghost', page='99')), 3)

    def test_editor_bar_and_reel_layout(self):
        r = self.client.get(reverse('client_videos'), {'editor': 'ed_a', 'format': 'reel'})
        self.assertContains(r, 'Only showing videos by')
        self.assertContains(r, 'ch-vgrid--reels')

    def test_arabic_twin_uses_arabic_style_names(self):
        r = self.client.get(reverse('arabic_client_videos'))
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, 'بودكاست ومقابلات')

    def test_language_cookie_switches_to_arabic_twin(self):
        self.client.cookies['skillifly_lang'] = 'ar'
        r = self.client.get(reverse('client_videos') + '?format=reel')
        self.assertEqual(r.url, reverse('arabic_client_videos') + '?format=reel')


class FreeEditClientTests(TestCase):
    def setUp(self):
        self.editor = showcased('ed_a', 'Ali', [('Brand ad', 'reel', YT)])
        self.buyer = make_editor('buyer', account_type='client')
        self.client.force_login(self.buyer)
        self.url = reverse('client_free_edit')

    def post(self, **data):
        body = {'editor': 'ed_a', 'video_format': 'reel', 'brief': 'A 30 second ad for our new coffee shop opening.'}
        body.update(data)
        return self.client.post(self.url, body)

    def test_no_free_edit_shows_explanation(self):
        r = self.client.get(self.url)
        self.assertContains(r, "You don't have a free edit right now")
        self.assertNotContains(r, 'name="brief"')

    def test_spending_it_on_a_listed_editor(self):
        older = FreeEdit.objects.create(client=self.buyer)
        newer = FreeEdit.objects.create(client=self.buyer)
        r = self.post(footage_url='https://drive.google.com/drive/folders/abc')
        self.assertRedirects(r, self.url + '#requests', fetch_redirect_response=False)
        older.refresh_from_db()
        self.assertEqual((older.status, older.editor, older.video_format), ('requested', self.editor, 'reel'))
        self.assertEqual(older.footage_url, 'https://drive.google.com/drive/folders/abc')
        self.assertIsNotNone(older.requested_at)
        self.assertEqual(FreeEdit.objects.get(pk=newer.pk).status, 'available')

    def test_any_editor_by_username_even_outside_the_directory(self):
        FreeEdit.objects.create(client=self.buyer)
        outsider = make_editor('quiet_one')
        Profile.objects.create(user=outsider)
        self.post(editor='', editor_handle='@Quiet_One')
        self.assertEqual(FreeEdit.objects.get(client=self.buyer).editor, outsider)

    def test_bad_input_spends_nothing(self):
        FreeEdit.objects.create(client=self.buyer)
        other_client = make_editor('other_buyer', account_type='client')
        Profile.objects.create(user=other_client)
        for data in ({'editor': '', 'editor_handle': 'other_buyer'}, {'video_format': 'square'},
                     {'brief': 'too short'}, {'footage_url': 'javascript:alert(1)'}):
            r = self.post(**data)
            self.assertEqual(r.status_code, 400, data)
        self.assertEqual(FreeEdit.objects.get(client=self.buyer).status, 'available')

    def test_expired_edit_cannot_be_spent(self):
        FreeEdit.objects.create(client=self.buyer, expires_at=timezone.now() - timedelta(hours=1))
        self.post()
        self.assertEqual(FreeEdit.objects.get(client=self.buyer).status, 'available')

    def test_withdraw_gives_it_back(self):
        grant = FreeEdit.objects.create(client=self.buyer)
        self.post()
        self.client.post(self.url, {'action': 'withdraw', 'id': grant.pk})
        grant.refresh_from_db()
        self.assertEqual((grant.status, grant.editor, grant.brief), ('available', None, ''))

    def test_cannot_withdraw_someone_elses_request(self):
        other = make_editor('other_buyer', account_type='client')
        grant = FreeEdit.objects.create(client=other, editor=self.editor, status='requested')
        self.client.post(self.url, {'action': 'withdraw', 'id': grant.pk})
        self.assertEqual(FreeEdit.objects.get(pk=grant.pk).status, 'requested')

    def test_preselected_editor_from_the_player(self):
        FreeEdit.objects.create(client=self.buyer)
        r = self.client.get(self.url, {'editor': 'ed_a'})
        self.assertContains(r, 'value="ed_a" checked')

    def test_arabic_page(self):
        FreeEdit.objects.create(client=self.buyer)
        r = self.client.get(reverse('arabic_client_free_edit'))
        self.assertContains(r, 'تعديل واحد على حسابنا.')
        self.assertContains(r, 'dir="rtl"')


class ManageFreeEditsTests(TestCase):
    def setUp(self):
        self.admin = make_editor('boss', is_superuser=True, is_staff=True)
        self.buyer = make_editor('buyer', account_type='client')
        self.editor = showcased('ed_a', 'Ali')
        self.client.force_login(self.admin)
        self.url = reverse('manage_free_edits')

    def test_only_superusers(self):
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, {'action': 'grant', 'client': 'buyer'})
        self.assertFalse(FreeEdit.objects.exists())

    def test_grant_by_username_or_email(self):
        self.client.post(self.url, {'action': 'grant', 'client': '@Buyer', 'count': '2', 'days': '30', 'note': 'Winner'})
        self.client.post(self.url, {'action': 'grant', 'client': 'buyer@example.com'})
        grants = FreeEdit.objects.filter(client=self.buyer)
        self.assertEqual(grants.count(), 3)
        self.assertEqual(grants.filter(expires_at__isnull=False, note='Winner', granted_by=self.admin).count(), 2)

    def test_grant_refuses_non_clients_and_caps_the_count(self):
        self.client.post(self.url, {'action': 'grant', 'client': 'ed_a'})
        self.assertFalse(FreeEdit.objects.exists())
        self.client.post(self.url, {'action': 'grant', 'client': 'buyer', 'count': '50'})
        self.assertEqual(FreeEdit.objects.count(), ch.MAX_GRANT)

    def test_request_lifecycle(self):
        grant = FreeEdit.objects.create(client=self.buyer, editor=self.editor, status='requested',
                                        video_format='long', brief='Make it pop', requested_at=timezone.now())
        page = self.client.get(self.url)
        self.assertContains(page, 'Needs action')
        self.assertContains(page, 'Make it pop')

        self.client.post(self.url, {'action': 'start', 'id': grant.pk})
        grant.refresh_from_db()
        self.assertEqual(grant.status, 'in_progress')

        self.client.post(self.url, {'action': 'deliver', 'id': grant.pk, 'delivered_url': 'javascript:alert(1)'})
        self.assertEqual(FreeEdit.objects.get(pk=grant.pk).status, 'in_progress')

        self.client.post(self.url, {'action': 'deliver', 'id': grant.pk, 'delivered_url': 'https://youtu.be/x'})
        grant.refresh_from_db()
        self.assertEqual((grant.status, grant.delivered_url), ('delivered', 'https://youtu.be/x'))

        self.client.post(self.url, {'action': 'cancel', 'id': grant.pk})  # not allowed once delivered
        self.assertEqual(FreeEdit.objects.get(pk=grant.pk).status, 'delivered')

    def test_send_back_lets_the_client_choose_again(self):
        grant = FreeEdit.objects.create(client=self.buyer, editor=self.editor, status='requested', brief='x' * 30)
        self.client.post(self.url, {'action': 'return', 'id': grant.pk})
        grant.refresh_from_db()
        self.assertEqual((grant.status, grant.editor, grant.brief), ('available', None, ''))

    def test_status_tabs_and_hub_card(self):
        FreeEdit.objects.create(client=self.buyer, status='requested', editor=self.editor)
        FreeEdit.objects.create(client=self.buyer)
        r = self.client.get(self.url, {'status': 'available'})
        self.assertEqual(len(r.context['rows']), 1)
        hub = self.client.get(reverse('manage_dashboard'))
        self.assertContains(hub, reverse('manage_free_edits'))
        self.assertContains(hub, '1 waiting')

    def test_journey_timeline_shows_free_edits(self):
        FreeEdit.objects.create(client=self.buyer, editor=self.editor, status='requested',
                                requested_at=timezone.now(), brief='Coffee ad')
        r = self.client.get(reverse('manage_user_journey', args=[self.buyer.pk]))
        self.assertContains(r, 'Was given a free edit by the team')
        self.assertContains(r, 'Asked to use their free edit with @ed_a')
