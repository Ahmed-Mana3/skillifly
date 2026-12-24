"""Landing pages (EN + AR) and the "claim your link" hand-off to signup."""
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse

from core import landing
from core.models import Category, Review, Theme


class LandingPageTests(TestCase):
    def test_english_landing_renders_conversion_paths(self):
        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'core/index.html')
        content = response.content.decode()
        # Claim form posts the handle to signup; pricing keeps the checkout hooks.
        self.assertIn('action="%s"' % reverse('signup'), content)
        self.assertIn('id="pro-cta"', content)
        self.assertIn(reverse('manual_payment', args=['pro_annual']), content)
        self.assertIn(reverse('manual_payment', args=['monthly']), content)
        self.assertIn('id="lp-pricing-i18n"', content)
        self.assertIn('id="theme-live-urls"', content)
        self.assertIn(reverse('hire_editors'), content)

    def test_arabic_landing_renders_rtl_with_arabic_links(self):
        response = self.client.get(reverse('arabic_landing'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'core/arabic_landing.html')
        content = response.content.decode()
        self.assertIn('<div class="lp" dir="rtl">', content)
        self.assertIn('action="%s"' % reverse('arabic_signup'), content)
        self.assertIn(reverse('arabic_manual_payment', args=['pro_annual']), content)
        self.assertIn(reverse('arabic_hire_editors'), content)


class LandingReviewsTests(TestCase):
    def make(self, name, content, order, featured=True):
        return Review.objects.create(user_name=name, content=content, order=order, is_featured=featured, rating=5)

    def test_hero_is_first_review_short_enough_to_feature(self):
        self.make('Long', 'x' * 500, 0)
        short = self.make('Short', 'A great platform for showing my edits to clients, fast and simple.', 1)
        self.make('Other', 'Also very good, I recommend it to every editor I know personally.', 2)
        self.make('Hidden', 'Not featured so it never shows on the landing page at all.', 3, featured=False)
        response = self.client.get(reverse('index'))
        self.assertEqual(response.context['review_hero'], short)
        self.assertEqual([r.user_name for r in response.context['review_rest']], ['Long', 'Other'])
        self.assertEqual(response.context['review_avg'], '5.0')
        self.assertEqual(response.context['review_count'], 3)
        self.assertContains(response, 'class="lp-hero-quote')
        self.assertContains(response, 'Average rating from 3 reviews')

    def test_no_reviews_hides_the_section(self):
        response = self.client.get(reverse('index'))
        self.assertIsNone(response.context['review_hero'])
        self.assertNotContains(response, 'class="lp-section lp-love"')

    def test_no_reviews_means_none_are_made_up(self):
        response = self.client.get(reverse('arabic_landing'))
        self.assertIsNone(response.context['review_hero'])
        self.assertNotContains(response, 'class="lp-section lp-love"')


class LandingThemesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        editors, _ = Category.objects.get_or_create(name='Video Editor')
        student, _ = Category.objects.get_or_create(name='Student')
        Theme.objects.all().delete()
        for name, category in (('Kinetic', editors), ('Minimal Gallery', editors), ('Brand New', editors), ('Space', student)):
            Theme.objects.create(name=name, category=category)

    def test_every_listed_theme_has_its_pictures(self):
        for slug in landing.THEME_SHOTS:
            for path in (f'img/landing/themes/{slug}.webp', f'img/landing/themes/{slug}-m.webp'):
                self.assertTrue(finders.find(path), path)
        self.assertLessEqual(set(landing.NAME_PREVIEW_THEMES), landing.THEME_SHOTS)

    def test_gallery_shows_only_video_themes_with_pictures(self):
        for url in ('index', 'arabic_landing'):
            response = self.client.get(reverse(url))
            self.assertEqual([t['slug'] for t in response.context['landing_themes']], ['kinetic', 'minimal_gallery'])
            # The hero's named preview keeps its own order, limited to themes that exist.
            self.assertEqual([t['slug'] for t in response.context['name_themes']], ['minimal_gallery', 'kinetic'])
            self.assertContains(response, 'data-you-theme="kinetic"')
            self.assertContains(response, '<div class="lp-looks-stage">')

    def test_page_still_renders_without_any_theme(self):
        Theme.objects.all().delete()
        for url in ('index', 'arabic_landing'):
            response = self.client.get(reverse(url))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, '<div class="lp-looks-stage">')


@override_settings(SITE_BASE_URL='https://skillifly.test')
class LandingHeadTests(TestCase):
    def test_search_and_share_addresses_are_absolute(self):
        for url, lang, path in (('index', 'en', '/'), ('arabic_landing', 'ar', '/ar/')):
            response = self.client.get(reverse(url))
            self.assertContains(response, f'<link rel="canonical" href="https://skillifly.test{path}" />')
            self.assertContains(response, 'hreflang="ar" href="https://skillifly.test/ar/"')
            self.assertContains(response, f'content="https://skillifly.test/static/img/landing/og-{lang}.jpg"', count=2)

    def test_search_and_share_tags(self):
        for url, lang in (('index', 'en'), ('arabic_landing', 'ar')):
            content = self.client.get(reverse(url)).content.decode()
            for tag in ('rel="canonical"', 'hreflang="en"', 'hreflang="ar"', 'hreflang="x-default"', f'img/landing/og-{lang}.jpg'):
                self.assertIn(tag, content, f'{url}: {tag}')
            self.assertEqual(content.count('rel="canonical"'), 1)
            self.assertTrue(finders.find(f'img/landing/og-{lang}.jpg'))

    def test_landing_skips_the_tailwind_runtime_but_other_pages_keep_it(self):
        for url in ('index', 'arabic_landing'):
            self.assertNotContains(self.client.get(reverse(url)), 'cdn.tailwindcss.com')
        self.assertContains(self.client.get(reverse('contact')), 'cdn.tailwindcss.com')


class ClaimedUsernamePrefillTests(TestCase):
    def test_signup_prefills_sanitised_handle(self):
        response = self.client.get(reverse('signup'), {'username': ' Ahmed  Kamel!<b>- '})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].initial.get('username'), 'ahmed-kamelb')
        self.assertContains(response, 'value="ahmed-kamelb"')

    def test_arabic_signup_prefills_handle(self):
        response = self.client.get(reverse('arabic_signup'), {'username': 'sara_edits'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].initial.get('username'), 'sara_edits')

    def test_signup_without_handle_has_no_initial(self):
        response = self.client.get(reverse('signup'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('username', response.context['form'].initial)

    def test_handle_with_only_invalid_characters_is_ignored(self):
        response = self.client.get(reverse('signup'), {'username': 'أحمد'})
        self.assertNotIn('username', response.context['form'].initial)


class CheckUsernameTests(TestCase):
    def check(self, value):
        response = self.client.get(reverse('check_username'), {'username': value})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        return response.json()

    def test_free_handle_is_available(self):
        data = self.check('Night Owl Edits')
        self.assertEqual(data, {'username': 'night-owl-edits', 'status': 'available', 'suggestions': []})

    def test_taken_handle_is_case_insensitive_and_offers_free_suggestions(self):
        User = get_user_model()
        User.objects.create(username='Sara_Edits', email='sara@example.com')
        User.objects.create(username='sara_edits-edits', email='sara2@example.com')
        data = self.check('sara_edits')
        self.assertEqual(data['status'], 'taken')
        self.assertTrue(data['suggestions'])
        self.assertNotIn('sara_edits-edits', data['suggestions'])
        for suggestion in data['suggestions']:
            self.assertFalse(User.objects.filter(username__iexact=suggestion).exists())

    def test_reserved_route_name_is_rejected(self):
        data = self.check('Launch')
        self.assertEqual(data['status'], 'reserved')
        self.assertTrue(data['suggestions'])

    def test_too_short_after_cleaning(self):
        self.assertEqual(self.check('a!').get('status'), 'short')
        self.assertEqual(self.check('أحمد')['status'], 'short')

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post(reverse('check_username'), {'username': 'x'}).status_code, 405)
