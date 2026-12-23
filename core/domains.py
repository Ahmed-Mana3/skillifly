"""A creator's own domain on Vercel: add it to our project, tell which DNS record it needs, check it works.

Two things must be true before a domain opens the portfolio: its DNS points at Vercel, and it is on our Vercel
project's list (Vercel then issues the certificate by itself). Adding needs VERCEL_API_TOKEN. Without it only the DNS
is checked, and somebody has to run `vercel domains add <domain> skillifly` and tick "is active" in the admin.
"""
import ipaddress
import logging
import re
import socket
import time

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger('core')

API = 'https://api.vercel.com'
TIMEOUT = 6
A_RECORD = '216.198.79.1'
CNAME_RECORD = 'cname.vercel-dns.com'
VERCEL_NETWORKS = [ipaddress.ip_network(n) for n in ('216.198.79.0/24', '64.29.17.0/24', '76.76.21.0/24', '66.33.60.0/24')]
# john.com.eg is a domain of its own, portfolio.john.com is not
SECOND_LEVEL = {'com', 'co', 'net', 'org', 'edu', 'gov', 'me', 'ac', 'info', 'name', 'eg'}
DOMAIN_RE = re.compile(r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9-]{2,59})')

# What check() answers
LIVE = 'live'            # opens the portfolio
DNS = 'dns'              # the DNS record is missing or points elsewhere
OWNERSHIP = 'ownership'  # used on another Vercel account: a TXT record must prove who owns it
TAKEN = 'taken'          # Vercel refuses it for our project
WAITING = 'waiting'      # DNS is right, our team still has to add it (no API token)
UNKNOWN = 'unknown'      # could not be checked right now


class VercelError(Exception):
    def __init__(self, status, code=''):
        super().__init__(f'Vercel answered {status} {code}'.strip())
        self.status = status


def enabled():
    return bool(settings.VERCEL_API_TOKEN and settings.VERCEL_PROJECT_ID)


def _call(method, path, **kwargs):
    try:
        response = requests.request(
            method, API + path, timeout=TIMEOUT, headers={'Authorization': f'Bearer {settings.VERCEL_API_TOKEN}'},
            params={'teamId': settings.VERCEL_TEAM_ID} if settings.VERCEL_TEAM_ID else None, **kwargs)
        data = response.json() if response.content else {}
    except (requests.RequestException, ValueError) as e:
        raise VercelError(0, type(e).__name__) from None
    if response.status_code >= 400:
        error = data.get('error') if isinstance(data, dict) else None
        raise VercelError(response.status_code, (error or {}).get('code', ''))
    return data


def _project_path(version, domain=''):
    path = f'/{version}/projects/{settings.VERCEL_PROJECT_ID}/domains'
    return f'{path}/{domain}' if domain else path


def host_label(domain, apex=''):
    """What to type in the "Host" box of the DNS record: '@' for the domain itself, else the part before it."""
    if not apex:
        parts = domain.split('.')
        size = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL else 2
        apex = '.'.join(parts[-size:])
    return '@' if domain == apex else domain.removesuffix('.' + apex)


def _record(domain, apex='', config=None):
    host, config = host_label(domain, apex), config or {}

    def best(key, default):
        ranked = sorted(config.get(key) or [], key=lambda r: r.get('rank', 9))
        value = ranked[0].get('value') if ranked else None
        value = value[0] if isinstance(value, list) and value else value
        return value.rstrip('.') if isinstance(value, str) and value else default
    if host == '@':
        return {'type': 'A', 'host': host, 'value': best('recommendedIPv4', A_RECORD)}
    return {'type': 'CNAME', 'host': host, 'value': best('recommendedCNAME', CNAME_RECORD)}


def _address(domain):
    try:
        return socket.gethostbyname(domain)
    except (OSError, UnicodeError):
        return ''


def _points_at_vercel(address):
    return bool(address) and any(ipaddress.ip_address(address) in network for network in VERCEL_NETWORKS)


def _project_domain(domain):
    """The domain on our Vercel project, added now if it was not there."""
    try:
        return _call('GET', _project_path('v9', domain))
    except VercelError as e:
        if e.status != 404:
            raise
    return _call('POST', _project_path('v10'), json={'name': domain})


def check(custom_domain):
    """{'state', 'record', 'ownership', 'address'} for a saved domain, and keep its is_active in step with it."""
    domain = custom_domain.domain
    result = {'state': UNKNOWN, 'record': _record(domain), 'ownership': [], 'address': ''}
    if enabled():
        try:
            _ask_vercel(domain, result)
        except VercelError as e:
            if e.status in (400, 403, 409):
                result['state'] = TAKEN
            logger.warning('Custom domain %s: %s', domain, e)
    else:
        result['address'] = _address(domain)
        if not _points_at_vercel(result['address']):
            result['state'] = DNS
        else:
            result['state'] = LIVE if custom_domain.is_active else WAITING

    live = result['state'] == LIVE
    if result['state'] != UNKNOWN and live != custom_domain.is_active:
        custom_domain.is_active = live
        if live:
            custom_domain.dns_verified_at = timezone.now()
        custom_domain.save()
    return result


def _ask_vercel(domain, result):
    try:
        info = _project_domain(domain)
    except VercelError as e:
        if e.status == 401:   # our token, not the domain
            raise VercelError(0, 'token refused') from None
        raise
    if not info.get('verified'):
        try:
            info = _call('POST', _project_path('v9', domain) + '/verify')
        except VercelError as e:
            if e.status not in (400, 403, 409):
                raise
    apex = info.get('apexName') or ''
    try:
        config = _call('GET', f'/v6/domains/{domain}/config')
    except VercelError as e:   # the domain is on our list by now: whatever this is, it is not a refusal
        raise VercelError(0, f'config {e.status}') from None
    result['record'] = _record(domain, apex, config)
    if not info.get('verified'):
        result['ownership'] = [{'type': v.get('type', 'TXT'), 'host': host_label(v.get('domain', ''), apex), 'value': v.get('value', '')}
                               for v in info.get('verification') or []]
        result['state'] = OWNERSHIP
    elif config.get('misconfigured', True):
        result['state'] = DNS
    else:
        result['state'] = LIVE
    if result['state'] != LIVE:
        result['address'] = _address(domain)


def release(domain):
    """Take a domain its owner no longer uses off our project, so it can be used elsewhere."""
    from core.middleware import CustomDomainMiddleware
    from core.models import CustomDomain
    ours = domain in CustomDomainMiddleware.MAIN_DOMAINS or domain.endswith('.skillifly.cloud')
    if not domain or ours or not enabled() or CustomDomain.objects.filter(domain=domain).exists():
        return
    try:
        _call('DELETE', _project_path('v9', domain))
    except VercelError as e:
        if e.status != 404:
            logger.warning('Custom domain %s was not released: %s', domain, e)


def refresh_all(seconds=30):
    """Daily: check every saved domain of a paying user. {'live': 2, 'dns': 1}"""
    from collections import Counter
    from core.models import CustomDomain, UserPayment
    counts, until = Counter(), time.monotonic() + seconds
    for custom_domain in CustomDomain.objects.exclude(domain='').order_by('-is_active', '-updated_at'):
        if time.monotonic() > until:
            counts['skipped'] += 1
            continue
        payment = UserPayment.objects.filter(user_id=custom_domain.user_id, status='paid').last()
        if payment and payment.is_active:
            counts[check(custom_domain)['state']] += 1
    return dict(counts)
