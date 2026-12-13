from django.conf import settings
from django.shortcuts import redirect
from .models import CustomDomain


class CustomDomainMiddleware:
    """
    Routes requests arriving on a custom domain to the correct user's
    portfolio by rewriting ``request.path_info``.

    Only portfolio-related paths are rewritten.  System paths like
    ``/static/``, ``/media/``, ``/api/``, ``/admin/`` etc. are left
    untouched so that Nginx (or WhiteNoise) can serve them normally.
    """

    # Paths that must NEVER be rewritten — they are served by Nginx or
    # handled by Django system views regardless of the Host header.
    SKIP_PREFIXES = (
        '/static/',
        '/media/',
        '/image-thumb/', 
        '/api/',
        '/admin/',
        '/accounts/',
        '/dashboard/',
        '/client_dashboard/',
        '/client_reviews/',
        '/hire/',
        '/builder/',
        '/launch/',
        '/payment/',
        '/pay/',
        '/manual-pay/',
        '/webhook/',
        '/export/',
        '/signup/',
        '/signin/',
        '/logout/',
        '/toggle-visibility/',
        '/sitemap.xml',
        '/robots.txt',
        '/llms.txt',
        '/sw.js',
        '/favicon.ico',
        '/terms/',
        '/privacy/',
        '/contact/',
        '/themes/',
        '/examples/',
        '/update_portfolio/',
        '/ar/',
        '/review-the-website/',
        '/submit-review-exclusive/',
        '/manage/',
        '/user-activity/',
        '/school_admin_dashboard/',
        '/my-school-stats/',
    )

    MAIN_DOMAINS = frozenset([
        'skillifly.cloud',
        'www.skillifly.cloud',
        'blog.skillifly.cloud',
        'localhost',
        'blog.localhost',
        'lvh.me',
        'blog.lvh.me',
        '127.0.0.1',
        'testserver',
    ])

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Capture the original URL before any path rewriting for canonical tags
        request.canonical_url = request.build_absolute_uri()

        host = request.get_host().split(':')[0].lower()

        is_main = (
            host in self.MAIN_DOMAINS
            or host in getattr(settings, 'EXTRA_MAIN_HOSTS', ())
            or (getattr(settings, 'ON_VERCEL', False) and host.endswith('.vercel.app'))
        )
        if not is_main:
            try:
                # Route any known custom domain — verified or not — to the
                # correct user's portfolio.  The is_active flag is used only
                # for SSL provisioning / canonical URL display; it should NOT
                # block routing, otherwise an unverified domain shows the
                # Skillifly homepage instead of the user's portfolio.
                cd = CustomDomain.objects.select_related('user').get(
                    domain=host,
                )
            except CustomDomain.DoesNotExist:
                # Completely unknown host — let Django handle it normally (may 404)
                return self.get_response(request)
            except Exception:
                return self.get_response(request)

            # Attach the custom-domain owner to the request so views/
            # templates can use it (e.g. for canonical URL generation).
            request.custom_domain_user = cd.user
            username = cd.user.username
            path = request.path_info

            # Skip system paths — they work the same on every domain.
            if not path.startswith(self.SKIP_PREFIXES):
                # Rewrite:  /           → /@username/
                #           /reels/     → /@username/reels/
                #           /long-videos/  → /@username/long-videos/
                if not path.startswith(f'/{username}') and not path.startswith(f'/@{username}'):
                    request.path_info = f'/{username}{path}'

        return self.get_response(request)


class LanguagePreferenceMiddleware:
    """
    Remembers the user's language choice (Arabic / English) in a persistent
    ``skillifly_lang`` cookie and keeps them on the branch they picked.

    Pages that exist in both languages are listed in ``ROUTE_MAP``. When the
    stored preference disagrees with the branch implied by the current path,
    the request is redirected to the counterpart (query string preserved).
    Visiting any ``/ar/`` page also persists the Arabic choice, so picking
    Arabic from the toggle -- or arriving via a direct ``/ar/`` link -- sticks
    across visits. Pages with no counterpart (``/terms/`` etc.)
    are left untouched.
    """

    COOKIE_NAME = 'skillifly_lang'
    ROUTE_MAP = {
        '/': '/ar/',
        '/ar/': '/',
        '/signup/': '/ar/signup/',
        '/ar/signup/': '/signup/',
        '/signup/editor/': '/ar/signup/editor/',
        '/ar/signup/editor/': '/signup/editor/',
        '/signup/client/': '/ar/signup/client/',
        '/ar/signup/client/': '/signup/client/',
        '/signup/school-admin/': '/ar/signup/school-admin/',
        '/ar/signup/school-admin/': '/signup/school-admin/',
        '/signup/school-admin/choose-school/': '/ar/signup/school-admin/choose-school/',
        '/ar/signup/school-admin/choose-school/': '/signup/school-admin/choose-school/',
        '/signin/': '/ar/signin/',
        '/ar/signin/': '/signin/',
        '/dashboard/': '/ar/dashboard/',
        '/ar/dashboard/': '/dashboard/',
        '/welcome/': '/ar/welcome/',
        '/ar/welcome/': '/welcome/',
        '/launch/': '/ar/launch/',
        '/ar/launch/': '/launch/',
        '/launch/about-you/': '/ar/launch/about-you/',
        '/ar/launch/about-you/': '/launch/about-you/',
        '/launch/first-video/': '/ar/launch/first-video/',
        '/ar/launch/first-video/': '/launch/first-video/',
        '/launch/skills/': '/ar/launch/skills/',
        '/ar/launch/skills/': '/launch/skills/',
        '/dashboard/reviews/': '/ar/dashboard/reviews/',
        '/ar/dashboard/reviews/': '/dashboard/reviews/',
        '/client_reviews/': '/ar/client_reviews/',
        '/ar/client_reviews/': '/client_reviews/',
        '/client_dashboard/': '/ar/client_dashboard/',
        '/ar/client_dashboard/': '/client_dashboard/',
        '/client_dashboard/videos/': '/ar/client_dashboard/videos/',
        '/ar/client_dashboard/videos/': '/client_dashboard/videos/',
        '/client_dashboard/rewards/': '/ar/client_dashboard/rewards/',
        '/ar/client_dashboard/rewards/': '/client_dashboard/rewards/',
        '/client_dashboard/free-edit/': '/ar/client_dashboard/free-edit/',
        '/ar/client_dashboard/free-edit/': '/client_dashboard/free-edit/',
        '/hire/': '/ar/hire/',
        '/ar/hire/': '/hire/',
        '/school_admin_dashboard/': '/ar/school_admin_dashboard/',
        '/ar/school_admin_dashboard/': '/school_admin_dashboard/',
        '/my-school-stats/': '/ar/my-school-stats/',
        '/ar/my-school-stats/': '/my-school-stats/',
        '/profile/': '/ar/profile/',
        '/ar/profile/': '/profile/',
        '/themes/': '/ar/themes/',
        '/ar/themes/': '/themes/',
        '/builder/update/': '/ar/update/',
        '/ar/update/': '/builder/update/',
        '/builder/': '/ar/builder/',
        '/ar/builder/': '/builder/',
        '/examples/': '/ar/examples/',
        '/ar/examples/': '/examples/',
        '/dashboard/analytics/': '/ar/dashboard/analytics/',
        '/ar/dashboard/analytics/': '/dashboard/analytics/',
        '/dashboard/seo/': '/ar/dashboard/seo/',
        '/ar/dashboard/seo/': '/dashboard/seo/',
        '/dashboard/domain/': '/ar/dashboard/domain/',
        '/ar/dashboard/domain/': '/dashboard/domain/',
        '/payment/': '/ar/payment/',
        '/ar/payment/': '/payment/',
        '/payment/success/': '/ar/payment/success/',
        '/ar/payment/success/': '/payment/success/',
        '/payment/failure/': '/ar/payment/failure/',
        '/ar/payment/failure/': '/payment/failure/',
        '/dashboard/customize/': '/ar/dashboard/customize/',
        '/ar/dashboard/customize/': '/dashboard/customize/',
        '/dashboard/customize/experiences/': '/ar/dashboard/customize/experiences/',
        '/ar/dashboard/customize/experiences/': '/dashboard/customize/experiences/',
        '/dashboard/customize/projects/': '/ar/dashboard/customize/projects/',
        '/ar/dashboard/customize/projects/': '/dashboard/customize/projects/',
        '/dashboard/customize/sections-names/': '/ar/dashboard/customize/sections-names/',
        '/ar/dashboard/customize/sections-names/': '/dashboard/customize/sections-names/',
        '/dashboard/customize/background/': '/ar/dashboard/customize/background/',
        '/ar/dashboard/customize/background/': '/dashboard/customize/background/',
        '/dashboard/videos/upload/': '/ar/dashboard/videos/upload/',
        '/ar/dashboard/videos/upload/': '/dashboard/videos/upload/',
    }

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _review_twin(path):
        """Return the counterpart review URL, or None for non-review paths.

        Review URLs embed the owner's username (``/review/<username>/``), so
        they can't live in the static ``ROUTE_MAP`` — derive the twin by prefix.
        """
        if path.startswith('/ar/review/'):
            return '/' + path[4:]
        if path.startswith('/review/'):
            return '/ar' + path
        return None

    def __call__(self, request):
        pref = request.COOKIES.get(self.COOKIE_NAME, '')
        path = request.path_info

        if pref in ('ar', 'en'):
            review_twin = self._review_twin(path)
            if review_twin is not None:
                target = review_twin
            elif path in self.ROUTE_MAP:
                target = self.ROUTE_MAP[path]
            else:
                target = None

            if target is not None:
                wants_arabic = (pref == 'ar')
                if path.startswith('/ar/') != wants_arabic:
                    qs = request.META.get('QUERY_STRING', '')
                    url = target + (f'?{qs}' if qs else '')
                    response = redirect(url)
                    self._persist(response, pref)
                    return response

        response = self.get_response(request)

        # Visiting an Arabic page means choosing Arabic; remember it even when
        # the user arrived via a link rather than the language toggle.
        if path.startswith('/ar/') and pref != 'ar':
            self._persist(response, 'ar')

        return response

    def _persist(self, response, lang):
        response.set_cookie(
            self.COOKIE_NAME,
            lang,
            max_age=60 * 60 * 24 * 365,
            path='/',
            samesite='Lax',
        )


class DynamicCsrfTrustedOriginsMiddleware:
    """
    Dynamically adds active custom domains to Django's
    ``CSRF_TRUSTED_ORIGINS`` so that form POSTs (and AJAX with CSRF
    tokens) from custom domains are not rejected with 403 Forbidden.

    Must be placed in MIDDLEWARE **before** Django's CsrfViewMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings

        # Build the set of custom-domain origins on every request.
        # The DB query is lightweight (SELECT domain FROM … WHERE is_active)
        # and can be cached later if traffic demands it.
        try:
            active_domains = CustomDomain.objects.filter(
                is_active=True,
            ).values_list('domain', flat=True)

            extra_origins = []
            for d in active_domains:
                extra_origins.append(f'https://{d}')
                extra_origins.append(f'http://{d}')

            # Only add origins that aren't already present
            existing = set(settings.CSRF_TRUSTED_ORIGINS)
            for origin in extra_origins:
                if origin not in existing:
                    settings.CSRF_TRUSTED_ORIGINS.append(origin)
        except Exception:
            # Never break the request pipeline over this
            pass


        return self.get_response(request)


class UpdateLastSeenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            from .models import Profile
            from django.utils import timezone
            # Update last_seen timestamp
            Profile.objects.filter(user=request.user).update(last_seen=timezone.now())
        
        response = self.get_response(request)
        return response


class SubdomainRoutingMiddleware:
    """
    Routes requests arriving on the blog subdomain to the blog_urls configuration.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(':')[0].lower()

        if host in ('blog.skillifly.cloud', 'blog.localhost', 'blog.lvh.me'):
            request.urlconf = 'skillifly.blog_urls'

        return self.get_response(request)


class LocalhostRedirectMiddleware:
    """
    In local development (DEBUG=True), redirect requests on 'localhost' or '127.0.0.1'
    to 'lvh.me' so that session/CSRF cookies (which are configured for '.lvh.me' to
    support subdomains) are correctly set by the browser.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.DEBUG:
            host_port = request.get_host()
            host = host_port.split(':')[0].lower()
            if host in ('localhost', '127.0.0.1'):
                # Replace host with lvh.me, keeping the port if present
                new_host_port = host_port.replace(host, 'lvh.me')
                # Reconstruct absolute URI
                scheme = 'https' if request.is_secure() else 'http'
                new_url = f"{scheme}://{new_host_port}{request.get_full_path()}"
                return redirect(new_url)
        return self.get_response(request)
