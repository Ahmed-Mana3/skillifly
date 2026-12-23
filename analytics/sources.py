"""Where a visit came from, and which clicks on a portfolio are an attempt to reach its owner."""
from urllib.parse import parse_qs, urlparse

DIRECT = 'Direct'

# Domain (and its subdomains) -> source. Android apps send android-app://<package> instead of a site.
SOURCE_DOMAINS = {
    'instagram.com': 'Instagram', 'com.instagram.android': 'Instagram',
    'facebook.com': 'Facebook', 'fb.com': 'Facebook', 'fb.me': 'Facebook', 'fb.watch': 'Facebook',
    'com.facebook.katana': 'Facebook', 'messenger.com': 'Messenger', 'm.me': 'Messenger', 'com.facebook.orca': 'Messenger',
    'whatsapp.com': 'WhatsApp', 'wa.me': 'WhatsApp', 'com.whatsapp': 'WhatsApp',
    'tiktok.com': 'TikTok', 'snapchat.com': 'Snapchat', 'threads.net': 'Threads', 'threads.com': 'Threads',
    'telegram.org': 'Telegram', 't.me': 'Telegram', 'org.telegram.messenger': 'Telegram',
    'linkedin.com': 'LinkedIn', 'lnkd.in': 'LinkedIn', 'com.linkedin.android': 'LinkedIn',
    'twitter.com': 'X (Twitter)', 'x.com': 'X (Twitter)', 't.co': 'X (Twitter)',
    'youtube.com': 'YouTube', 'youtu.be': 'YouTube', 'vimeo.com': 'Vimeo', 'pinterest.com': 'Pinterest', 'pin.it': 'Pinterest',
    'reddit.com': 'Reddit', 'behance.net': 'Behance', 'dribbble.com': 'Dribbble', 'artstation.com': 'ArtStation',
    'upwork.com': 'Upwork', 'fiverr.com': 'Fiverr', 'mostaql.com': 'Mostaql', 'khamsat.com': 'Khamsat',
    'linktr.ee': 'Linktree', 'bing.com': 'Bing', 'duckduckgo.com': 'DuckDuckGo',
    'chatgpt.com': 'ChatGPT', 'openai.com': 'ChatGPT', 'perplexity.ai': 'Perplexity', 'gemini.google.com': 'Gemini',
    'mail.google.com': 'Email', 'com.google.android.gm': 'Email', 'outlook.live.com': 'Email', 'outlook.office.com': 'Email',
    'mail.yahoo.com': 'Email', 'yahoo.com': 'Yahoo', 'docs.google.com': 'Google Docs', 'drive.google.com': 'Google Drive',
    'skillifly.cloud': 'Skillifly',
}

# ?from=... or ?utm_source=... on the portfolio link
TAGS = {
    'ig': 'Instagram', 'instagram': 'Instagram', 'fb': 'Facebook', 'facebook': 'Facebook', 'whatsapp': 'WhatsApp', 'wa': 'WhatsApp',
    'tiktok': 'TikTok', 'linkedin': 'LinkedIn', 'youtube': 'YouTube', 'behance': 'Behance', 'x': 'X (Twitter)', 'twitter': 'X (Twitter)',
    'telegram': 'Telegram', 'snapchat': 'Snapchat', 'google': 'Google', 'email': 'Email', 'cv': 'CV', 'threads': 'Threads',
    'chatgpt.com': 'ChatGPT',
}

# Apps that open links in their own browser say so in the user agent, even when they send no referrer.
IN_APP = (
    ('instagram', 'Instagram'), ('fban/messenger', 'Messenger'), ('fb_iab/messenger', 'Messenger'), ('fban', 'Facebook'), ('fbav', 'Facebook'),
    ('linkedinapp', 'LinkedIn'), ('snapchat', 'Snapchat'), ('musical_ly', 'TikTok'), ('bytedance', 'TikTok'), ('tiktok', 'TikTok'),
)
CLICK_IDS = (('igsh', 'Instagram'), ('igshid', 'Instagram'), ('ttclid', 'TikTok'), ('gclid', 'Google'), ('li_fat_id', 'LinkedIn'), ('fbclid', 'Facebook'))

# Places people paste their portfolio link, for the "a link for each place" picker: (?from= value, source)
SHARE_PLACES = [(tag, TAGS[tag]) for tag in ('instagram', 'whatsapp', 'tiktok', 'facebook', 'linkedin', 'behance', 'youtube', 'email', 'cv')]

ARABIC = {DIRECT: 'مباشر أو غير معروف', 'Email': 'البريد الإلكتروني', 'CV': 'السيرة الذاتية'}
ENGLISH = {DIRECT: 'Direct or unknown', 'CV': 'Your CV'}


def source_label(source, arabic):
    return (ARABIC if arabic else ENGLISH).get(source, source)


def _host(url):
    try:
        host = (urlparse(url).hostname or '').lower()
    except ValueError:
        return ''
    return host[4:] if host.startswith('www.') else host


def _known_domain(host):
    parts = host.split('.')
    for i in range(len(parts) - 1):
        name = SOURCE_DOMAINS.get('.'.join(parts[i:]))
        if name:
            return name
    # google.com, google.com.eg, news.google.co.uk
    return 'Google' if 'google' in parts else None


def _from_address(url):
    """The source told by the portfolio link itself: our own tag, a campaign tag or an app's click id."""
    try:
        query = parse_qs(urlparse(url or '').query)
    except ValueError:
        return None
    for key in ('from', 'utm_source'):
        tag = (query.get(key) or [''])[0].strip().lower()
        if tag:
            return TAGS.get(tag) or tag[:28]
    for key, name in CLICK_IDS:
        if key in query:
            return name
    return None


def visit_source(referer, landing_page='', user_agent=''):
    """'Instagram', 'Google', a domain, or DIRECT when nothing says where the visitor was before."""
    ua = (user_agent or '').lower()
    in_app = next((name for mark, name in IN_APP if mark in ua), None)
    if landing_page:
        host = _host(referer or '')
        return _from_address(landing_page) or _known_domain(host) or in_app or host[:40] or DIRECT
    # Older visits: the referer is normally the portfolio's own address, on Skillifly or on a custom domain
    known = _known_domain(_host(referer or ''))
    return _from_address(referer) or (known if known != 'Skillifly' else None) or in_app or DIRECT


CONTACT_KINDS = ('whatsapp', 'email', 'phone', 'booking')   # the ones that mean "I want to talk to you"
KIND_LABELS = {   # kind: (English, Arabic)
    'whatsapp': ('WhatsApp', 'واتساب'), 'email': ('Email', 'البريد الإلكتروني'), 'phone': ('Phone call', 'اتصال هاتفي'),
    'booking': ('Booking link', 'رابط الحجز'),
}


def _same_link(a, b):
    def clean(url):
        url = (url or '').strip()
        parts = urlparse(url if '//' in url else '//' + url)
        return _host('//' + parts.netloc), parts.path.rstrip('/').lower()
    return clean(a) == clean(b)


def contact_kind(url, user):
    """What the visitor clicked to reach the owner, or None for any other link (a client's site, a credit...)."""
    from core.models import Link, PersonalInfo
    url = (url or '').strip()
    scheme = url.split(':', 1)[0].lower()
    if scheme in ('mailto', 'tel', 'sms', 'whatsapp'):
        return {'mailto': 'email', 'whatsapp': 'whatsapp'}.get(scheme, 'phone')
    host = _host(url)
    source = _known_domain(host)
    if source == 'WhatsApp':
        return 'whatsapp'
    try:
        booking = PersonalInfo.objects.filter(user=user).values_list('booking_url', flat=True).first()
        if booking and _same_link(booking, url):
            return 'booking'
        if any(_same_link(link, url) for link in Link.objects.filter(user=user).values_list('url', flat=True)):
            return source or host[:40]
    except ValueError:   # a link nobody can parse
        pass
    return None
