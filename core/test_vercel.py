"""The site's own hosts on Vercel are never treated as a user's custom domain."""
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from core.middleware import CustomDomainMiddleware
from core.models import CustomDomain, CustomUser


class SocialLoginFailureLogTests(TestCase):
    """A failed Google sign-in leaves a log line saying why, without any secret in it."""

    def test_callback_without_a_known_state_is_logged(self):
        with self.assertLogs('core.social', level='ERROR') as logs:
            resp = self.client.get('/accounts/google/login/callback/',
                                   {'state': 'SECRETSTATE', 'code': 'SECRETCODE'})
        self.assertEqual(resp.status_code, 401)
        line = logs.output[0]
        self.assertIn('provider=google', line)
        self.assertIn('state_not_found=True', line)
        self.assertNotIn('SECRETSTATE', line)
        self.assertNotIn('SECRETCODE', line)


class SocialRequestsSessionTests(TestCase):
    def test_provider_calls_retry_and_wait_longer_than_the_default(self):
        from allauth.socialaccount import app_settings
        from allauth.socialaccount.adapter import get_adapter

        session = get_adapter().get_requests_session()
        retries = session.get_adapter('https://oauth2.googleapis.com/token').max_retries
        self.assertEqual(retries.total, 2)
        self.assertIsNone(retries.allowed_methods)  # POST (the code exchange) is retried too
        self.assertGreater(app_settings.REQUESTS_TIMEOUT, 5)


class PathDecodingTests(TestCase):
    """Vercel passes the path still percent-encoded; the handler must decode it like gunicorn does."""

    def _status(self, handler, path):
        from io import BytesIO
        seen = {}

        def start_response(status, headers):
            seen['status'] = status

        environ = {
            'REQUEST_METHOD': 'GET', 'PATH_INFO': path, 'QUERY_STRING': '', 'SERVER_NAME': 'testserver',
            'SERVER_PORT': '80', 'HTTP_HOST': 'testserver', 'wsgi.url_scheme': 'http',
            'wsgi.input': BytesIO(b''), 'wsgi.errors': BytesIO(),
        }
        b''.join(handler(environ, start_response))
        return int(seen['status'].split()[0])

    def test_plain_path_is_untouched(self):
        from skillifly.wsgi import decoded_path_info
        self.assertEqual(decoded_path_info('/signin/'), '/signin/')

    def test_arabic_name_becomes_the_wsgi_form(self):
        from skillifly.wsgi import decoded_path_info
        raw = '/image-thumb/reviews/%D9%8A%D8%A7%D8%B1%D8%A8.png/96/'
        decoded = decoded_path_info(raw)
        self.assertEqual(decoded.encode('iso-8859-1').decode('utf-8'), '/image-thumb/reviews/يارب.png/96/')

    def test_encoded_path_reaches_the_same_view(self):
        from django.core.handlers.wsgi import WSGIHandler
        from skillifly.wsgi import PathDecodingWSGIHandler
        # Undecoded, '/robots%2Etxt' is not a route (it falls through to the username catch-all).
        self.assertEqual(self._status(PathDecodingWSGIHandler(), '/robots%2Etxt'), 200)
        self.assertEqual(self._status(PathDecodingWSGIHandler(), '/robots.txt'), 200)
        self.assertNotEqual(self._status(WSGIHandler(), '/robots%2Etxt'), 200)


class MainHostTests(TestCase):
    def setUp(self):
        self.seen = []

        def view(request):
            self.seen.append(request.path_info)
            return HttpResponse('ok')

        self.middleware = CustomDomainMiddleware(view)
        self.factory = RequestFactory()

    def _get(self, host, path='/reels/'):
        return self.middleware(self.factory.get(path, HTTP_HOST=host))

    @override_settings(ON_VERCEL=True, EXTRA_MAIN_HOSTS=frozenset())
    def test_vercel_app_host_is_the_main_site_without_a_lookup(self):
        with self.assertNumQueries(0):
            self._get('skillifly-git-main.vercel.app')
        self.assertEqual(self.seen, ['/reels/'])

    @override_settings(ON_VERCEL=False, EXTRA_MAIN_HOSTS=frozenset(['app.example.com']))
    def test_extra_main_host_is_the_main_site_without_a_lookup(self):
        with self.assertNumQueries(0):
            self._get('app.example.com')
        self.assertEqual(self.seen, ['/reels/'])

    @override_settings(ON_VERCEL=False, EXTRA_MAIN_HOSTS=frozenset())
    def test_vercel_app_host_is_not_special_off_vercel(self):
        with self.assertNumQueries(1):
            self._get('someone.vercel.app')

    @override_settings(ON_VERCEL=True, EXTRA_MAIN_HOSTS=frozenset())
    def test_custom_domain_still_routes_to_its_owner_on_vercel(self):
        user = CustomUser.objects.create_user(username='sara', email='sara@example.com', password='x')
        CustomDomain.objects.create(user=user, domain='sara.film')
        self._get('sara.film')
        self.assertEqual(self.seen, ['/sara/reels/'])
