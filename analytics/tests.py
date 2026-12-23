from datetime import timedelta
from unittest import mock

from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from analytics.views import _enrich_location
from core.countries import country_name
from core.models import CustomUser, Profile, AnalyticsVisit, AnalyticsEvent
from core.testing_helpers import FakeResp


class OwnerVisitExclusionTests(TestCase):
    def setUp(self):
        self.owner = CustomUser.objects.create_user(
            username='john_editor',
            email='john@example.com',
            password='Password123!'
        )
        self.other_user = CustomUser.objects.create_user(
            username='jane_visitor',
            email='jane@example.com',
            password='Password123!'
        )
        # Ensure owner profile exists and has an active payment so portfolio is public
        self.owner_profile, _ = Profile.objects.get_or_create(user=self.owner, is_public=True, visits=0)
        from core.models import UserPayment, Subscription
        subscription = Subscription.objects.create(name='Pro', duration=30, days=30)
        UserPayment.objects.create(user=self.owner, subscription=subscription, status='paid')
        self.client = Client()

    def test_anonymous_visit_increments_visits(self):
        initial_visits = self.owner_profile.visits
        response = self.client.get(reverse('preview', kwargs={'username': self.owner.username}))
        self.owner_profile.refresh_from_db()
        self.assertEqual(self.owner_profile.visits, initial_visits + 1)

    def test_other_logged_in_user_visit_increments_visits(self):
        self.client.login(username='jane_visitor', password='Password123!')
        initial_visits = self.owner_profile.visits
        response = self.client.get(reverse('preview', kwargs={'username': self.owner.username}))
        self.owner_profile.refresh_from_db()
        self.assertEqual(self.owner_profile.visits, initial_visits + 1)

    def test_owner_self_visit_does_not_increment_visits(self):
        self.client.login(username='john_editor', password='Password123!')
        initial_visits = self.owner_profile.visits
        response = self.client.get(reverse('preview', kwargs={'username': self.owner.username}))
        self.owner_profile.refresh_from_db()
        self.assertEqual(self.owner_profile.visits, initial_visits)

    def test_analytics_api_ignores_owner_self_visit(self):
        self.client.login(username='john_editor', password='Password123!')
        payload = {
            'username': 'john_editor',
            'session_id': 'sess_123456789',
            'event_type': 'view'
        }
        response = self.client.post(
            reverse('track_analytics'),
            data=payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get('status'), 'ignored')
        self.assertFalse(AnalyticsVisit.objects.filter(user=self.owner, session_id='sess_123456789').exists())

    def test_analytics_api_tracks_external_visit(self):
        self.client.login(username='jane_visitor', password='Password123!')
        payload = {
            'username': 'john_editor',
            'session_id': 'sess_ext_987654',
            'event_type': 'view'
        }
        response = self.client.post(
            reverse('track_analytics'),
            data=payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get('status'), 'success')
        self.assertTrue(AnalyticsVisit.objects.filter(user=self.owner, session_id='sess_ext_987654').exists())

    def test_analytics_api_ignores_bot_traffic(self):
        payload = {
            'username': 'john_editor',
            'session_id': 'sess_bot_crawler',
            'event_type': 'view'
        }
        response = self.client.post(
            reverse('track_analytics'),
            data=payload,
            content_type='application/json',
            HTTP_USER_AGENT='Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json().get('status'), 'ignored')
        self.assertFalse(AnalyticsVisit.objects.filter(session_id='sess_bot_crawler').exists())

    def test_analytics_dashboard_avg_duration_excludes_owner_time(self):
        # Create external visit with 120 seconds duration
        AnalyticsVisit.objects.create(
            user=self.owner,
            session_id='external_sess_1',
            duration_seconds=120,
            ip_address='1.2.3.4'
        )

        # Owner attempts to track heartbeat duration of 600 seconds for themselves
        self.client.login(username='john_editor', password='Password123!')
        self.client.post(
            reverse('track_analytics'),
            data={'username': 'john_editor', 'session_id': 'owner_sess', 'event_type': 'heartbeat', 'duration': 600},
            content_type='application/json'
        )

        # Check Visitor Insights dashboard
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.status_code, 200)
        # The owner's own 600 seconds are not in it
        self.assertEqual(response.context['typical_seconds'], 120)


class DashboardMetricsTests(TestCase):
    """Accurate, period-scoped metrics for the Visitor Insights dashboard."""

    def setUp(self):
        self.owner = CustomUser.objects.create_user(
            username='stats_owner',
            email='stats@example.com',
            password='Password123!'
        )
        Profile.objects.get_or_create(user=self.owner, is_public=True, visits=0)
        from core.models import UserPayment, Subscription
        subscription = Subscription.objects.create(name='Pro Stats', duration=30, days=30)
        UserPayment.objects.create(user=self.owner, subscription=subscription, status='paid')
        self.client = Client()
        self.client.login(username='stats_owner', password='Password123!')
        self.now = timezone.now()

    def _visit(self, session_id, minutes_ago=1, duration=60, ip=None,
               user_agent='Mozilla/5.0 (Windows NT 10.0) Chrome/120.0', referer=None):
        # created_at uses auto_now_add, so set it explicitly after creation.
        visit = AnalyticsVisit.objects.create(
            user=self.owner,
            session_id=session_id,
            duration_seconds=duration,
            ip_address=ip,
            user_agent=user_agent,
            referer=referer,
        )
        AnalyticsVisit.objects.filter(pk=visit.pk).update(
            created_at=self.now - timedelta(minutes=minutes_ago)
        )
        return visit

    def test_unique_visitors_counted_by_session_not_ip(self):
        # Two sessions sharing the same IP are still two unique visitors.
        self._visit('sess_a', ip='1.2.3.4')
        self._visit('sess_b', ip='1.2.3.4')
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['unique_visitors'], 2)

    def test_period_filter_applies_to_all_stats(self):
        self._visit('recent_sess', minutes_ago=60)          # inside last 7 days
        self._visit('old_sess', minutes_ago=60 * 24 * 20)   # ~20 days ago
        response = self.client.get(reverse('analytics') + '?days=7')
        self.assertEqual(response.context['total_views'], 1)
        # All-time figures stay visible separately for transparency.
        self.assertEqual(response.context['all_time_views'], 2)

    def test_left_quickly_and_opened_share(self):
        self._visit('bounce_sess', duration=5)
        engaged = self._visit('engaged_sess', duration=180)
        AnalyticsEvent.objects.create(visit=engaged, event_type='project_click')
        AnalyticsEvent.objects.create(visit=engaged, event_type='project_click')
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.context['bounce_rate'], 50)
        self.assertEqual((response.context['opened'], response.context['opened_share']), (1, 50))

    def test_videos_count_visits_and_list_the_ones_nobody_opened(self):
        from core.models import Project
        film = Project.objects.create(user=self.owner, title='Film', video_type='long', url='https://youtu.be/dQw4w9WgXcQ')
        quiet = Project.objects.create(user=self.owner, title='Quiet', video_type='reel', url='https://youtu.be/dQw4w9WgXcQ')
        for n in range(2):
            visit = self._visit(f'proj_{n}', duration=200)
            AnalyticsEvent.objects.create(visit=visit, event_type='project_click', project=film)
            AnalyticsEvent.objects.create(visit=visit, event_type='project_click', project=film)  # an old double count
            AnalyticsEvent.objects.create(visit=visit, event_type='video_watch', project=film, metadata={'pct': 40 + n * 40})
        context = self.client.get(reverse('analytics')).context
        self.assertEqual([(v['title'], v['clicks'], v['watched']) for v in context['top_projects']], [('Film', 2, 60)])
        self.assertEqual([v['id'] for v in context['unopened_projects']], [quiet.pk])
    def test_device_and_browser_detection(self):
        self._visit('mobile_sess', user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1')
        self._visit('desktop_sess', user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        response = self.client.get(reverse('analytics'))
        device_names = [d['key'] for d in response.context['devices']]
        self.assertIn('Mobile', device_names)
        self.assertIn('Desktop', device_names)
        browser_names = [b[0] for b in response.context['browsers']]
        self.assertIn('Safari', browser_names)
        self.assertIn('Chrome', browser_names)

    def test_traffic_source_grouping(self):
        self._visit('ig_sess', referer='https://www.instagram.com/p/Cxyz/')
        self._visit('google_sess', referer='https://www.google.com/search?q=video+editor')
        self._visit('direct_sess', referer=None)
        response = self.client.get(reverse('analytics'))
        sources = {s['key']: s['count'] for s in response.context['traffic_sources']}
        self.assertEqual(sources.get('Instagram'), 1)
        self.assertEqual(sources.get('Google'), 1)
        self.assertEqual(sources.get('Direct'), 1)

    def test_bots_excluded_from_dashboard_numbers(self):
        self._visit('human_sess', user_agent='Mozilla/5.0 Chrome/120.0')
        AnalyticsVisit.objects.create(
            user=self.owner,
            session_id='crawler_sess',
            user_agent='Mozilla/5.0 (compatible; bingbot/2.0)',
        )
        AnalyticsVisit.objects.filter(session_id='crawler_sess').update(
            created_at=self.now - timedelta(minutes=30)
        )
        response = self.client.get(reverse('analytics'))
        self.assertEqual(response.context['total_views'], 1)

    def test_change_against_the_period_before(self):
        self._visit('first_sess', minutes_ago=60 * 24 * 30)
        self._visit('prev_week_sess', minutes_ago=60 * 24 * 8)
        self._visit('today_sess', minutes_ago=0)
        change = self.client.get(reverse('analytics') + '?days=7').context['views_change']
        self.assertEqual(change, {'text': 'No change', 'tone': ''})
        self._visit('today_sess_2', minutes_ago=0)
        change = self.client.get(reverse('analytics') + '?days=7').context['views_change']
        self.assertEqual(change, {'text': '+1', 'tone': 'up'})   # small numbers are not shown as "+100%"

    def test_no_comparison_when_tracking_is_younger_than_the_period_before(self):
        self._visit('today_sess')
        self.assertIsNone(self.client.get(reverse('analytics')).context['views_change'])
    def test_chart_series_includes_zero_days_and_both_metrics(self):
        self._visit('chart_sess', minutes_ago=30)
        response = self.client.get(reverse('analytics'))
        import json as jsonlib
        chart_data = jsonlib.loads(response.context['chart_data'])
        self.assertEqual(len(chart_data), 7)
        self.assertTrue(all(set(entry) >= {'label', 'views', 'visitors'} for entry in chart_data))
        total_views_in_series = sum(entry['views'] for entry in chart_data)
        self.assertEqual(total_views_in_series, 1)

    def test_arabic_dashboard_provides_same_data(self):
        self._visit('ar_sess', referer='https://t.co/abc123')
        response = self.client.get(reverse('arabic_analytics'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_views'], 1)
        self.assertTrue(response.context['is_arabic_page'])


class VisitorCountryTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user(username='sara', email='sara@example.com', password=None)

    def test_country_comes_from_the_vercel_header(self):
        with mock.patch('analytics.views.threading.Thread') as thread:
            self.client.post(
                reverse('track_analytics'), {'username': 'sara', 'session_id': 's1'}, content_type='application/json',
                HTTP_USER_AGENT='Mozilla/5.0 Chrome/131.0', HTTP_X_FORWARDED_FOR='41.33.1.1',
                HTTP_X_VERCEL_IP_COUNTRY='EG', HTTP_X_VERCEL_IP_CITY='Kafr%20El-Sheikh')
        visit = AnalyticsVisit.objects.get()
        self.assertEqual((visit.country, visit.city), ('Egypt', 'Kafr El-Sheikh'))
        thread.assert_not_called()

    def test_lookup_result_is_saved(self):
        """ip-api answers "success"; the code used to wait for "ok" and threw every answer away."""
        visit = AnalyticsVisit.objects.create(user=self.user, session_id='x')
        answer = FakeResp(json_data={'status': 'success', 'country': 'Egypt', 'city': 'Cairo'})
        with mock.patch('requests.get', return_value=answer):
            _enrich_location(visit.pk, '41.33.1.1')
        visit.refresh_from_db()
        self.assertEqual((visit.country, visit.city), ('Egypt', 'Cairo'))

    def test_country_names(self):
        self.assertEqual([country_name(c) for c in ('sa', 'US', '', None, 'XX', 'ZZ')],
                         ['Saudi Arabia', 'United States', '', '', '', 'ZZ'])


class InsightsPageTests(TestCase):
    CHROME = 'Mozilla/5.0 (Windows NT 10.0) Chrome/131.0'

    def setUp(self):
        from core.models import Link, PersonalInfo, Project
        from core.testing_helpers import give_payment, make_editor
        self.owner = make_editor('nour')
        give_payment(self.owner, plan_days=365)
        Profile.objects.update_or_create(user=self.owner, defaults={'is_public': True})
        PersonalInfo.objects.update_or_create(user=self.owner, defaults={
            'full_name': 'Nour', 'title': 'Editor', 'email': 'n@example.com', 'phone': '010', 'bio': 'x',
            'booking_url': 'https://calendly.com/nour/'})
        Link.objects.create(user=self.owner, platform='Instagram', url='https://www.instagram.com/nour')
        self.film = Project.objects.create(user=self.owner, title='Film', video_type='long', url='https://youtu.be/dQw4w9WgXcQ')
        self.reel = Project.objects.create(user=self.owner, title='Reel', video_type='reel', url='https://youtu.be/dQw4w9WgXcQ')

    def track(self, event_type='view', session='s1', **data):
        data = {'username': 'nour', 'session_id': session, 'visitor_id': 'v1', 'event_type': event_type, 'page': '/nour/', **data}
        return Client().post(reverse('track_analytics'), data, content_type='application/json', HTTP_USER_AGENT=self.CHROME)

    def events(self, kind):
        return list(AnalyticsEvent.objects.filter(event_type=kind).values_list('project_id', 'metadata'))

    def page(self, query='', arabic=False, **cookies):
        client = Client()
        client.force_login(self.owner)
        for name, value in cookies.items():
            client.cookies[name] = value
        return client.get(reverse('arabic_analytics' if arabic else 'analytics') + query)

    # ── recording ──

    def test_source_and_page_are_stored(self):
        self.track(referrer='https://l.instagram.com/', page='/nour/?from=cv')
        self.track(session='s2', referrer='http://testserver/nour/')   # from the portfolio itself
        first, second = AnalyticsVisit.objects.order_by('id')
        self.assertEqual((first.referer, first.landing_page, first.visitor_id), ('https://l.instagram.com/', '/nour/?from=cv', 'v1'))
        self.assertEqual(second.referer, '')

    def test_small_previews_are_not_visits(self):
        self.assertEqual(self.track(page='/nour/?embed=1').json()['status'], 'ignored')
        self.assertFalse(AnalyticsVisit.objects.exists())

    def test_a_videos_own_page_counts_as_opening_it_once(self):
        self.track(project_id=str(self.film.pk))
        self.track('project_click', project_id=str(self.film.pk))
        self.track()
        self.assertEqual(self.events('project_click'), [(self.film.pk, {})])
        self.assertEqual(AnalyticsVisit.objects.get().page_views, 2)

    def test_someone_elses_video_is_not_recorded(self):
        from core.models import Project
        from core.testing_helpers import make_editor
        other = Project.objects.create(user=make_editor('other'), title='X', video_type='long', url='https://youtu.be/dQw4w9WgXcQ')
        for bad in (other.pk, 'abc', None, [1]):
            self.assertEqual(self.track('project_click', project_id=bad).status_code, 200)
        self.assertFalse(AnalyticsEvent.objects.exists())

    def test_watched_share_keeps_the_highest(self):
        for pct in (25, 75, 50, 'x'):
            self.track('video_watch', project_id=self.reel.pk, pct=pct)
        self.assertEqual(self.events('video_watch'), [(self.reel.pk, {'pct': 75})])

    def test_contact_clicks(self):
        for url in ('mailto:n@example.com', 'mailto:n@example.com', 'https://wa.me/2010', 'tel:010', 'http://calendly.com/nour',
                    'https://instagram.com/nour/', 'https://a-client.com/', 'http://[bad', ''):
            self.assertEqual(self.track('contact_click', url=url).status_code, 200)
        self.assertEqual([m['kind'] for _, m in self.events('contact_click')], ['email', 'whatsapp', 'phone', 'booking', 'Instagram'])

    def test_broken_posts_are_refused_quietly(self):
        for body in ('', '[]', '"x"', '{"username": "nour"}', '\xff'):
            response = Client().post(reverse('track_analytics'), body, content_type='text/plain', HTTP_USER_AGENT=self.CHROME)
            self.assertEqual(response.status_code, 400)

    def test_every_portfolio_page_loads_with_one_tracker(self):
        """All themes: the tracker must be there once, and must not break the page."""
        import re
        from core.models import ProjectCategory, Theme
        group = ProjectCategory.objects.create(user=self.owner, name='Ads')
        self.film.category = group
        self.film.save()
        paths = ('/nour/', '/nour/reels/', '/nour/long-videos/', f'/nour/long-videos/{self.film.slug}/', f'/nour/category/{group.pk}/')
        from pathlib import Path
        from django.conf import settings
        from core.models import Category
        folder = Path(settings.BASE_DIR) / 'templates/portfolios/video_editor'
        stems = {f.stem.removeprefix('video_editor_') for f in folder.glob('video_editor_*.html')}
        names = sorted(s for s in stems if any(f'{s}_{page}' in stems for page in ('reels', 'long', 'detail', 'category')))
        self.assertGreaterEqual(len(names), 14)
        category, _ = Category.objects.get_or_create(name='Video Editor')
        for name in names:
            theme, _ = Theme.objects.get_or_create(name=name, category=category)
            Profile.objects.filter(user=self.owner).update(theme=theme)
            for path in paths:
                with self.subTest(theme=name, path=path):
                    response = Client().get(path)
                    self.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    self.assertEqual(len(re.findall(r'<script[^>]+sf_analytics\.js', html)), 1)
                    self.assertIn('username: "nour"', html)

    # ── the page ──

    def test_old_visits_get_their_real_source_back(self):
        from analytics.sources import visit_source
        own = 'https://skillifly.cloud/nour/'
        cases = [
            (own + '?utm_source=ig&utm_medium=social', '', '', 'Instagram'), (own + '?fbclid=1', '', '', 'Facebook'),
            (own + '?fbclid=1', '', 'Mozilla Instagram 300', 'Facebook'), (own, '', 'Mozilla Instagram 300', 'Instagram'), (own, '', '', 'Direct'),
            ('https://my-domain.com/', '', '', 'Direct'), (None, '', '', 'Direct'),
            ('https://www.google.com.eg/', '/nour/', '', 'Google'), ('android-app://com.whatsapp/', '/nour/', '', 'WhatsApp'),
            ('https://some-blog.com/x', '/nour/', '', 'some-blog.com'), ('https://skillifly.cloud/examples/', '/nour/', '', 'Skillifly'),
            ('http://[bad', '/nour/', '', 'Direct'),
        ]
        for referer, landing, ua, source in cases:
            with self.subTest(referer=referer, ua=ua):
                self.assertEqual(visit_source(referer, landing, ua), source)

    def test_returning_visitors_contacts_and_feed(self):
        self.track(referrer='https://l.instagram.com/')
        self.track('project_click', project_id=self.film.pk)
        self.track('contact_click', url='https://wa.me/2010')
        self.track(session='s2')
        self.track(session='s3', visitor_id='v2')
        context = self.page().context
        self.assertEqual([context[k] for k in ('total_views', 'unique_visitors', 'returning', 'opened', 'contacted', 'live_now')], [3, 2, 1, 1, 1, 3])
        first = context['feed'][-1]
        self.assertEqual((first['source'], first['contacts'], first['nth'], first['interested']), ('Instagram', ['WhatsApp'], 1, True))
        self.assertEqual(sorted(v['nth'] for v in context['feed']), [1, 1, 2])

    def test_previews_in_old_rows_are_left_out(self):
        AnalyticsVisit.objects.create(user=self.owner, session_id='old', user_agent=self.CHROME, referer='https://skillifly.cloud/nour/?embed=1')
        self.assertFalse(self.page().context['has_data'])

    def test_both_languages_every_period_with_and_without_visits(self):
        for filled in (False, True):
            if filled:
                for n in range(25):
                    self.track(session=f's{n}', visitor_id=f'v{n}')
                AnalyticsVisit.objects.filter(session_id='s0').update(created_at=timezone.now() - timedelta(days=500))
            for arabic in (False, True):
                for period in ('7', '30', '90', 'all', 'junk'):
                    response = self.page(f'?days={period}', arabic)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, 'زوار معرضك' if arabic else 'Visitor Insights')
        self.assertIsNotNone(response.context['times'])

    def test_days_follow_the_readers_clock(self):
        self.track()
        AnalyticsVisit.objects.update(created_at=timezone.now().replace(hour=23, minute=30) - timedelta(days=3))
        utc_day = (timezone.now() - timedelta(days=3)).date()
        for zone, day in (('UTC', utc_day), ('Asia%2FRiyadh', utc_day + timedelta(days=1)), ('Not%2FReal', utc_day + timedelta(days=1))):
            points = [p for p in self.page('?days=30', sf_tz=zone).context['points'] if p['views']]
            self.assertEqual([p['label'] for p in points], [f'{day:%b} {day.day}'])

    def test_excel_file(self):
        self.track(page='/nour/?from=%3DHYPERLINK(1)')
        response = self.page('?export=csv', arabic=True)
        text = response.content.decode('utf-8')
        self.assertTrue(text.startswith('\ufeffالتاريخ'))
        self.assertIn("'=hyperlink(1)", text)   # never a formula

    def test_page_needs_a_paid_plan(self):
        from core.models import UserPayment
        UserPayment.objects.filter(user=self.owner).delete()
        for query in ('', '?export=csv'):
            self.assertRedirects(self.page(query), reverse('payment'), fetch_redirect_response=False)
