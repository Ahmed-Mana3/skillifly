import json
import threading
from datetime import timedelta
from urllib.parse import unquote, urlencode, urlparse

from django.conf import settings
from django.shortcuts import render, redirect
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.utils import timezone
from django.urls import reverse

from core.models import CustomUser, AnalyticsVisit, AnalyticsEvent, Project, UserPayment

BOT_UA_FRAGMENTS = (
    'bot', 'crawl', 'spider', 'slurp', 'curl', 'wget', 'python-requests',
    'headless', 'lighthouse', 'pagespeed', 'pingdom', 'uptime', 'monitor',
    'facebookexternalhit', 'embedly', 'whatsapp', 'telegrambot', 'preview',
)

MAX_DURATION_SECONDS = 6 * 3600  # cap absurd heartbeat values


def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0].strip()
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


def _is_bot_ua(user_agent):
    ua = (user_agent or '').lower()
    if not ua:
        return False
    return any(fragment in ua for fragment in BOT_UA_FRAGMENTS)


def _parse_device(user_agent):
    ua = (user_agent or '').lower()
    if not ua:
        return 'Unknown'
    if 'ipad' in ua or 'tablet' in ua or ('android' in ua and 'mobile' not in ua):
        return 'Tablet'
    if 'mobi' in ua or 'iphone' in ua or 'android' in ua:
        return 'Mobile'
    return 'Desktop'


def _parse_browser(user_agent):
    ua = (user_agent or '').lower()
    if not ua:
        return 'Unknown'
    if 'edg/' in ua or 'edga' in ua or 'edgios' in ua:
        return 'Edge'
    if 'samsungbrowser' in ua:
        return 'Samsung Internet'
    if 'opr/' in ua or 'opera' in ua:
        return 'Opera'
    if 'firefox' in ua or 'fxios' in ua:
        return 'Firefox'
    if 'chrome' in ua or 'crios' in ua:
        return 'Chrome'
    if 'safari' in ua:
        return 'Safari'
    return 'Other'


def _header_location(request):
    """(country, city) as told by Vercel, which knows where each request comes from. ('', '') elsewhere."""
    from core.countries import country_name
    country = country_name(request.META.get('HTTP_X_VERCEL_IP_COUNTRY'))
    city = unquote(request.META.get('HTTP_X_VERCEL_IP_CITY') or '').strip()[:100]
    return country, city if country else ''


def _enrich_location(visit_id, ip):
    """Resolve visitor country/city from IP without blocking the tracking request.

    Only used where the host does not tell us (the VPS): on Vercel the function is frozen as soon
    as the response is sent, so a background thread may never finish there.
    """
    import requests
    try:
        resp = requests.get(
            f"http://ip-api.com/json/{ip}",
            timeout=4,
            params={'fields': 'status,country,city'},
        )
        if resp.status_code == 200:
            geo = resp.json()
            if geo.get('status') == 'success':
                AnalyticsVisit.objects.filter(pk=visit_id).update(
                    country=geo.get('country') or 'Unknown',
                    city=geo.get('city') or 'Unknown',
                )
    except Exception:
        pass


def _track_response(payload, status=200):
    response = JsonResponse(payload, status=status)
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Content-Type"
    return response


def _outside_referrer(request, referrer, username):
    """The page the visitor came from, or '' when it is the portfolio itself."""
    try:
        parts = urlparse(referrer)
    except ValueError:
        return ''
    if parts.netloc and parts.netloc.lower() == request.get_host().lower():
        first = parts.path.strip('/').split('/')[0].lower()
        if first == username.lower() or _is_custom_host(request):
            return ''
    return referrer[:500]


def _is_custom_host(request):
    from core.models import CustomDomain
    host = request.get_host().split(':')[0].lower()
    return CustomDomain.objects.filter(domain__in=(host, host.removeprefix('www.'))).exists()


def _record_event(visit, event_type, data):
    """Add what the visitor did, once per visit and video (or visit and contact)."""
    from analytics.sources import contact_kind
    if event_type == 'contact_click':
        kind = contact_kind(str(data.get('url') or '')[:500], visit.user)
        if kind and not visit.events.filter(event_type='contact_click', metadata__kind=kind).exists():
            AnalyticsEvent.objects.create(visit=visit, event_type='contact_click', metadata={'kind': kind})
        return
    try:
        project_id = int(data.get('project_id') or 0)
        pct = max(0, min(100, int(data.get('pct') or 0)))
    except (TypeError, ValueError):
        return
    if not project_id or not Project.objects.filter(pk=project_id, user_id=visit.user_id).exists():
        return
    event = visit.events.filter(event_type=event_type, project_id=project_id).first()
    if event is None:
        AnalyticsEvent.objects.create(visit=visit, event_type=event_type, project_id=project_id,
                                      metadata={'pct': pct} if event_type == 'video_watch' else {})
    elif event_type == 'video_watch' and pct > (event.metadata or {}).get('pct', 0):
        event.metadata = {'pct': pct}
        event.save(update_fields=['metadata'])


@csrf_exempt
def track_analytics(request):
    """Records portfolio visits and what visitors do (static/js/sf_analytics.js)."""
    if request.method == 'OPTIONS':
        return _track_response({})
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Only POST allowed'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8'))   # sendBeacon posts it as text/plain
    except ValueError:
        data = None
    if not isinstance(data, dict) or not data.get('username') or not data.get('session_id'):
        return _track_response({'status': 'error', 'message': 'Missing data'}, status=400)

    # Ignore bots / link-preview crawlers so human stats stay accurate
    user_agent = request.META.get('HTTP_USER_AGENT') or ''
    if _is_bot_ua(user_agent):
        return _track_response({'status': 'ignored', 'message': 'Bot traffic ignored'})

    user = CustomUser.objects.filter(username=str(data['username'])[:150]).first()
    if user is None:
        return _track_response({'status': 'error', 'message': 'Unknown portfolio'}, status=404)

    # The owner looking at their own portfolio, or our team checking it, is not a visit
    if request.user.is_authenticated and (request.user == user or request.user.is_staff or request.user.is_superuser):
        return _track_response({'status': 'ignored', 'message': 'Owner visit ignored'})

    referer = request.META.get('HTTP_REFERER') or ''
    page = str(data.get('page') or '')[:500]
    if 'embed=1' in page or 'embed=1' in referer:
        return _track_response({'status': 'ignored', 'message': 'Preview ignored'})

    now = timezone.now()
    event_type = data.get('event_type', 'view')
    session_id = str(data['session_id'])[:255]
    try:
        duration = max(0, min(int(data.get('duration', 0)), MAX_DURATION_SECONDS))
    except (TypeError, ValueError):
        duration = 0

    visit = AnalyticsVisit.objects.filter(user=user, session_id=session_id).order_by('id').first()
    if visit is None:
        country, city = _header_location(request)
        visit = AnalyticsVisit.objects.create(
            user=user, session_id=session_id, visitor_id=str(data.get('visitor_id') or '')[:64],
            ip_address=get_client_ip(request), user_agent=user_agent,
            # Browsers still holding the older script send no page: its address is then in the header
            referer=_outside_referrer(request, str(data.get('referrer') or ''), user.username) if page else referer,
            landing_page=page, country=country or 'Unknown', city=city or 'Unknown',
            duration_seconds=duration, last_seen_at=now,
        )
        _locate_later(visit)
    else:
        visit.last_seen_at = now
        fields = ['last_seen_at']
        if duration > visit.duration_seconds:
            visit.duration_seconds = duration
            fields.append('duration_seconds')
        if event_type == 'view':
            visit.page_views += 1
            fields.append('page_views')
        visit.save(update_fields=fields)

    if event_type in ('project_click', 'video_watch', 'contact_click'):
        _record_event(visit, event_type, data)
    elif event_type == 'view' and data.get('project_id'):   # a video's own page
        _record_event(visit, 'project_click', data)
    return _track_response({'status': 'success'})


def _locate_later(visit):
    """Look the country up in the background when the host did not tell it, so tracking stays fast."""
    import ipaddress
    try:
        known = visit.country != 'Unknown' or ipaddress.ip_address(visit.ip_address or '').is_private
    except ValueError:
        return
    if not known:
        threading.Thread(target=_enrich_location, args=(visit.id, visit.ip_address), daemon=True).start()

@login_required
def analytics_dashboard(request):
    """Visitor Insights: who visits the portfolio, from where, and what they do there."""
    return _insights_page(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_analytics_dashboard(request):
    return _insights_page(request, arabic=True)


def _insights_page(request, arabic):
    from analytics import insights
    from core.models import CustomDomain
    user = request.user
    payment = UserPayment.objects.filter(user=user, status='paid').last()
    if not (payment and payment.is_active):
        messages.warning(request, "لوحة التحليلات من مزايا خطة Pro. قم بترقية خطتك لعرض إحصائيات زوارك." if arabic else
                         "Analytics Dashboard is a Pro feature. Upgrade to view your visitor insights.")
        return redirect('arabic_payment' if arabic else 'payment')

    period = insights.clean_period(request.GET.get('days', '7'))
    zone = insights.clean_zone(unquote(request.COOKIES.get('sf_tz', '')))
    if request.GET.get('export') == 'csv':
        return _insights_csv(user, period, zone, arabic)

    domain = CustomDomain.objects.filter(user=user, is_active=True).exclude(domain='').values_list('domain', flat=True).first()
    base = {
        'builder_url': reverse('arabic_builder' if arabic else 'builder'),
        'portfolio_url': f'https://{domain}/' if domain else request.build_absolute_uri(f'/{user.username}/'),
    }
    context = insights.build_insights(user, period, zone, arabic, base)
    words = {'7': ('7 days', '7 أيام'), '30': ('30 days', '30 يومًا'), '90': ('90 days', '90 يومًا'), 'all': ('All time', 'كل الوقت')}
    profile = getattr(user, 'profile', None)
    context.update({
        'is_arabic_page': arabic,
        'periods': [(key, words[key][arabic], key == period) for key in insights.PERIODS],
        'period_words': words[period][arabic],
        'custom_domain': domain,
        'portfolio_url': base['portfolio_url'],
        'is_live': bool(profile and profile.is_public),
    })
    return render(request, 'dashboard/analytics.html', context)


def _insights_csv(user, period, zone, arabic):
    import csv
    from analytics.insights import export_rows
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="skillifly-visits-{period}-{timezone.now():%Y%m%d}.csv"'
    response.write('\ufeff')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)
    for row in export_rows(user, period, zone, arabic):
        # Sources come from the visitor's link: never let a spreadsheet run one as a formula
        writer.writerow([f"'{x}" if isinstance(x, str) and x[:1] in '=+-@\t\r' and x else x for x in row])
    return response

@user_passes_test(lambda u: u.is_superuser)
def user_activity_report(request):
    """User activity & retention: who uses Skillifly, who is drifting away, and who to contact."""
    from django.core.paginator import Paginator
    from core import activity_report as ar

    include_team = request.GET.get('team') == '1'
    report = ar.build_report(request.GET.get('days', ar.DEFAULT_PERIOD),
                             request.GET.get('audience', ar.DEFAULT_AUDIENCE), include_team)
    period = report['period']

    status = request.GET.get('status', '')
    status = status if status in ar.RECENCY_LABELS else ''
    plan = request.GET.get('plan', '')
    plan = plan if plan in ar.PLAN_STATE_LABELS else ''
    sort = request.GET.get('sort', ar.DEFAULT_SORT)
    sort = sort if sort in ar.SORTS else ar.DEFAULT_SORT
    q = request.GET.get('q', '').strip()[:100]
    directory = ar.filter_people(report['people'], status, plan, q, sort)

    export = request.GET.get('export')
    if export == 'users':
        return _activity_csv('users', directory, report)
    if export in ar.CONTACT_KEYS:
        rows = next(c['rows'] for c in report['contact_lists'] if c['key'] == export)
        return _activity_csv(export, rows, report)

    base = {'days': period.key, 'audience': report['audience']}
    if include_team:
        base['team'] = '1'
    filters = {'status': status, 'plan': plan, 'q': q, 'sort': sort if sort != ar.DEFAULT_SORT else ''}

    def link(_anchor='', **changes):
        params = {**base, **filters, **changes}
        return '?' + urlencode({k: v for k, v in params.items() if v}) + _anchor

    for row in report['engagement']['rows']:
        row['href'] = link('#directory', status=row['key'], plan='', q='', page='')
        for cell in row['cells']:
            cell['href'] = link('#directory', status=row['key'], plan=cell['state'], q='', page='')
    for cell in report['engagement']['totals']:
        cell['href'] = link('#directory', status='', plan=cell['state'], q='', page='')
    for c in report['contact_lists']:
        c['export_href'] = link(export=c['key'])

    page = Paginator(directory, ar.PAGE_SIZE).get_page(request.GET.get('page'))
    context = {
        **report,
        'time_zone': settings.TIME_ZONE,
        'period_links': [(label, link(days=key), key == period.key)
                         for key, label in (('7', '7 days'), ('30', '30 days'), ('90', '90 days'), ('all', 'All time'))],
        'audience_links': [(label, link(audience=key, page=''), key == report['audience'])
                           for key, label in ar.AUDIENCES.items()],
        'team_toggle_href': link(team='' if include_team else '1', page=''),
        'export_users_href': link(export='users'),
        'base_params': base,
        'recency_options': ar.RECENCY,
        'plan_options': ar.PLAN_STATES,
        'sort_options': ar.SORTS.items(),
        'f_status': status, 'f_plan': plan, 'f_sort': sort, 'f_q': q,
        'filtered': bool(status or plan or q),
        'clear_filters_href': link('#directory', status='', plan='', q='', sort='', page=''),
        'page': page,
        'directory_count': len(directory),
        'prev_href': link('#directory', page=page.previous_page_number()) if page.has_previous() else None,
        'next_href': link('#directory', page=page.next_page_number()) if page.has_next() else None,
    }
    context.pop('people')
    return render(request, 'core/user_activity.html', context)


def _activity_csv(kind, rows, report):
    """CSV of the filtered user directory or one of the contact lists."""
    import csv

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="skillifly-users-{kind}-{report["period"].key}-{timezone.now():%Y%m%d}.csv"')
    response.write('﻿')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)

    def stamp(dt):
        return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M') if dt else ''

    header = ['Name', 'Username', 'Email', 'Account type', 'Joined', 'Last active', 'Activity',
              'Plan status', 'Plan', 'Plan ends', 'Total paid (EGP)', 'Setup XP', 'Videos',
              'Portfolio public', 'Portfolio live', f'Portfolio visits ({report["period"].label})',
              'Last portfolio visit']
    if kind != 'users':
        header.insert(3, 'Why')
    writer.writerow(header)
    for p in rows:
        row = [p['name'], p['username'], p['email'], p['account_type'], stamp(p['joined']),
               stamp(p['last_active']), p['recency_label'], p['plan_state_label'], p['plan_label'],
               stamp(p['plan_end']), f'{p["spent"]:.0f}', p['xp'], p['videos'],
               'yes' if p['public'] else 'no', 'yes' if p['live'] else 'no', p['visits'],
               stamp(p['last_visit'])]
        if kind != 'users':
            row.insert(3, p['reason'])
        writer.writerow(row)
    return response
