"""The numbers and sentences on a creator's Visitor Insights page (/dashboard/analytics/, EN + AR).

One visit is one browser tab. Everything here counts visits by real people: bots, the owner and the small
previews of a portfolio on Skillifly's own pages are left out.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from django.utils import timezone

from analytics.sources import CONTACT_KINDS, DIRECT, KIND_LABELS, SHARE_PLACES, source_label, visit_source
from core.countries import COUNTRY_NAMES
from core.models import AnalyticsEvent, AnalyticsVisit

PERIODS = ('7', '30', '90', 'all')
DEFAULT_ZONE = 'Africa/Cairo'
LEFT_QUICKLY_SECONDS = 10
LIVE_SECONDS = 60            # the tracker reports every 20 seconds
MIN_VISITS_FOR_ADVICE = 10   # below this, a share says nothing
MIN_VISITS_FOR_TIMES = 20
FEED_SIZE = 40

# ip-api, which older visits were looked up with, spells some countries its own way
COUNTRY_CODES = {name: code for code, name in COUNTRY_NAMES.items()} | {'Türkiye': 'TR', 'Netherlands': 'NL'}
MONTHS_AR = ('يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر')
DAYS = (('Sunday', 'الأحد'), ('Monday', 'الاثنين'), ('Tuesday', 'الثلاثاء'), ('Wednesday', 'الأربعاء'),
        ('Thursday', 'الخميس'), ('Friday', 'الجمعة'), ('Saturday', 'السبت'))
DEVICES = {'Mobile': ('Phone', 'هاتف'), 'Desktop': ('Computer', 'كمبيوتر'), 'Tablet': ('Tablet', 'جهاز لوحي'),
           'Unknown': ('Unknown', 'غير معروف')}


# ── Words ───────────────────────────────────────────────────────────────────

VISITS = ('visit', 'visits', 'زيارة واحدة', 'زيارتان', 'زيارات', 'زيارة')
PEOPLE = ('person', 'people', 'شخص واحد', 'شخصان', 'أشخاص', 'شخصًا')
VIDEOS = ('video', 'videos', 'فيديو واحد', 'فيديوهان', 'فيديوهات', 'فيديو')


def count_text(n, words, arabic):
    one, many, ar_one, ar_two, ar_few, ar_many = words
    if not arabic:
        return f'{n:,} {one if n == 1 else many}'
    if n in (1, 2):
        return ar_one if n == 1 else ar_two
    return f'{n:,} {ar_few if 3 <= n % 100 <= 10 else ar_many}'


def duration_text(seconds, arabic):
    seconds = int(seconds)
    if seconds >= 3600:
        hours, minutes = seconds // 3600, seconds % 3600 // 60
        return f'{hours} س {minutes} د' if arabic else f'{hours} h {minutes} min'
    if seconds >= 60:
        minutes, rest = divmod(seconds, 60)
        if arabic:
            return f'{minutes} د {rest} ث' if rest else f'{minutes} د'
        return f'{minutes} min {rest} s' if rest else f'{minutes} min'
    return f'{seconds} ث' if arabic else f'{seconds} s'


def day_text(day, arabic, year=False):
    text = f'{day.day} {MONTHS_AR[day.month - 1]}' if arabic else f'{day:%b} {day.day}'
    return f'{text} {day.year}' if year else text


def hour_text(hour, arabic):
    return f'{hour % 12 or 12} {("ص" if hour < 12 else "م") if arabic else ("am" if hour < 12 else "pm")}'


def when_text(at, now, arabic):
    """'today 2:05 pm' in the owner's own time."""
    clock = f'{at.hour % 12 or 12}:{at:%M} {("ص" if at.hour < 12 else "م") if arabic else ("am" if at.hour < 12 else "pm")}'
    days = (now.date() - at.date()).days
    if days == 0:
        return f'اليوم {clock}' if arabic else f'Today {clock}'
    if days == 1:
        return f'أمس {clock}' if arabic else f'Yesterday {clock}'
    return f'{day_text(at.date(), arabic, year=at.year != now.year)}{"، " if arabic else ", "}{clock}'


# ── Reading the visits ──────────────────────────────────────────────────────

def human_visits(user):
    return (AnalyticsVisit.objects.filter(user=user)
            .exclude(user_agent__icontains='bot')
            .exclude(referer__contains='embed=1').exclude(landing_page__contains='embed=1'))


def clean_period(value):
    return value if value in PERIODS else '7'


def clean_zone(name):
    try:
        return ZoneInfo(name or DEFAULT_ZONE)
    except Exception:   # a made-up cookie
        return ZoneInfo(DEFAULT_ZONE)


def _midnight(day, zone):
    return datetime(day.year, day.month, day.day, tzinfo=zone)


def load_visits(user, start, end, zone):
    """Every visit between two moments, newest first, with what the visitor did."""
    from analytics.views import _parse_browser, _parse_device
    rows = human_visits(user).filter(created_at__lt=end)
    if start:
        rows = rows.filter(created_at__gte=start)
    visits = {}
    for v in rows.order_by('-created_at', '-id').values(
            'id', 'session_id', 'visitor_id', 'country', 'city', 'user_agent', 'referer', 'landing_page',
            'duration_seconds', 'created_at'):
        visits[v['id']] = {
            'id': v['id'], 'person': v['visitor_id'] or v['session_id'], 'visitor_id': v['visitor_id'],
            'at': v['created_at'].astimezone(zone), 'seconds': v['duration_seconds'],
            'country': '' if v['country'] in (None, '', 'Unknown') else v['country'],
            'city': '' if v['city'] in (None, '', 'Unknown') else v['city'],
            'source': visit_source(v['referer'], v['landing_page'], v['user_agent']),
            'device': _parse_device(v['user_agent']), 'browser': _parse_browser(v['user_agent']),
            'opened': {}, 'contacts': [], 'socials': [],
        }
    events = (AnalyticsEvent.objects.filter(visit__user=user, visit__created_at__lt=end)
              .filter(**({'visit__created_at__gte': start} if start else {}))
              .order_by('created_at', 'id')
              .values_list('visit_id', 'event_type', 'project_id', 'project__title', 'metadata'))
    for visit_id, kind, project_id, title, metadata in events:
        visit = visits.get(visit_id)
        if visit is None:
            continue
        metadata = metadata or {}
        if kind in ('project_click', 'video_watch'):   # no project: the video was deleted since
            video = visit['opened'].setdefault(project_id, {'title': title or '', 'pct': None})
            if kind == 'video_watch':
                video['pct'] = max(video['pct'] or 0, metadata.get('pct', 0))
        elif kind == 'contact_click' and metadata.get('kind'):
            group = visit['contacts'] if metadata['kind'] in CONTACT_KINDS else visit['socials']
            if metadata['kind'] not in group:
                group.append(metadata['kind'])
    return list(visits.values())


def left_quickly(visit):
    return visit['seconds'] < LEFT_QUICKLY_SECONDS and not (visit['opened'] or visit['contacts'] or visit['socials'])


def interested(visit):
    return bool(visit['contacts']) or (len(visit['opened']) >= 2 and visit['seconds'] >= 60)


def _percent(part, whole):
    return round(part / whole * 100) if whole else 0


def _summary(visits):
    total = len(visits)
    return {
        'visits': total,
        'people': len({v['person'] for v in visits}),
        'opened': sum(1 for v in visits if v['opened']),
        'contacted': sum(1 for v in visits if v['contacts']),
        'seconds': int(median(v['seconds'] for v in visits)) if visits else 0,
        'left': sum(1 for v in visits if left_quickly(v)),
    }


def _change(now, before, arabic, text=None):
    """How a number moved against the period before. Small numbers are shown as a difference, not a percentage."""
    if before is None:
        return None
    diff = now - before
    if text:
        words = text(abs(diff))
        shown = f'{"+" if diff > 0 else "−"}{words}' if diff else ''
    elif before >= 10:
        percent = round(diff / before * 100)
        shown = f'{"+" if percent > 0 else "−"}{abs(percent)}%' if percent else ''
    else:
        shown = f'{"+" if diff > 0 else "−"}{abs(diff)}' if diff else ''
    return {'text': shown or ('بلا تغيير' if arabic else 'No change'), 'tone': '' if not shown else ('up' if diff > 0 else 'down')}


def _bars(counter, limit=None, label=str):
    """[(name, count)] as rows whose bars compare with the longest one."""
    rows = counter.most_common(limit)
    top = rows[0][1] if rows else 0
    whole = sum(counter.values())
    return [{'key': key, 'name': label(key), 'count': n, 'width': _percent(n, top), 'percentage': _percent(n, whole)}
            for key, n in rows]


def _series(visits, first_day, last_day, arabic):
    """One point per day, or per week or month when there are too many days to read."""
    span = (last_day - first_day).days + 1
    step = 'day' if span <= 92 else 'week' if span <= 400 else 'month'
    with_year = first_day.year != last_day.year

    def bucket(day):
        if step == 'week':
            return day - timedelta(days=(day - first_day).days % 7)
        return day.replace(day=1) if step == 'month' else day

    buckets = {}
    for i in range(span):
        buckets.setdefault(bucket(first_day + timedelta(days=i)), [])
    for v in visits:
        buckets.setdefault(bucket(v['at'].date()), []).append(v)
    points = []
    for day in sorted(buckets):
        rows = _summary(buckets[day])
        if step == 'month':
            label = f'{MONTHS_AR[day.month - 1]} {day.year}' if arabic else f'{day:%b} {day.year}'
        else:
            label = day_text(day, arabic, year=with_year)
        points.append({
            'label': label, 'views': rows['visits'], 'visitors': rows['people'],
            'opened': rows['opened'], 'contacted': rows['contacted'],
        })
    return points, step


def _times(visits, arabic):
    """When people visit: a grid of 7 days by 8 three-hour blocks, or None when there is too little to go on."""
    if len(visits) < MIN_VISITS_FOR_TIMES:
        return None
    counts = Counter((v['at'].isoweekday() % 7, v['at'].hour // 3) for v in visits)
    top = max(counts.values())
    blocks = [f'{hour_text(h, arabic)} – {hour_text((h + 3) % 24, arabic)}' for h in range(0, 24, 3)]
    rows = [{'day': names[arabic], 'cells': [
        {'count': counts[(d, b)], 'level': -(-counts[(d, b)] * 5 // top), 'block': blocks[b]} for b in range(8)]}
        for d, names in enumerate(DAYS)]
    (day, block), best = counts.most_common(1)[0]
    return {'rows': rows, 'hours': [hour_text(h, arabic) for h in range(0, 24, 3)],
            'best_day': DAYS[day][arabic], 'best_block': blocks[block], 'best_count': best}


def _videos(user, visits):
    """Every video on the portfolio with who opened it, the ones nobody opened included."""
    opened, watched = Counter(), defaultdict(list)
    for v in visits:
        for project_id, video in v['opened'].items():
            if project_id is None:
                continue
            opened[project_id] += 1
            if video['pct'] is not None:
                watched[project_id].append(video['pct'])
    top = max(opened.values(), default=0)
    total = sum(opened.values())
    rows = [{
        'id': p['id'], 'title': p['title'], 'is_reel': p['video_type'] == 'reel', 'clicks': opened[p['id']],
        'width': _percent(opened[p['id']], top), 'percentage': _percent(opened[p['id']], total),
        'watched': round(sum(watched[p['id']]) / len(watched[p['id']])) if watched[p['id']] else None,
    } for p in user.projects.values('id', 'title', 'video_type')]
    rows.sort(key=lambda r: -r['clicks'])
    return [r for r in rows if r['clicks']], [r for r in rows if not r['clicks']]


def _advice(user, now_, visits, sources, unopened, times, arabic, base):
    """Up to three things worth knowing, most useful first, each with what to do about it."""
    def say(en, ar):
        return ar if arabic else en
    n, out = now_['visits'], []
    info = getattr(user, 'personal_info', None)
    builder = base['builder_url']
    if not n:
        return out

    reachable = info and (info.booking_url or info.phone)
    if not reachable:
        out.append({'icon': 'phone-off', 'title': say('Visitors can only email you', 'لا يجد الزوار سوى بريدك للتواصل'),
                    'text': say('Add a phone number or a WhatsApp link so a client can reach you in one tap.',
                                'أضف رقم هاتف أو رابط واتساب ليصل إليك العميل بضغطة واحدة.'),
                    'href': builder, 'action': say('Add it', 'أضِفه')})
    if now_['contacted']:
        out.append({'icon': 'message-circle', 'title': say(
            f'{count_text(now_["contacted"], VISITS, False)} ended with a click to contact you',
            f'{count_text(now_["contacted"], VISITS, True)} انتهت بمحاولة التواصل معك'),
            'text': say('Check your messages. The visits marked "Contacted you" below show what they watched first.',
                        'راجع رسائلك. الزيارات المميزة بعلامة «تواصل معك» بالأسفل توضح ما شاهدوه أولًا.'),
            'href': '#visits', 'action': say('See them', 'اعرضها')})
    if n >= MIN_VISITS_FOR_ADVICE:
        if now_['left'] / n >= .5:
            out.append({'icon': 'timer', 'title': say(f'{_percent(now_["left"], n)}% left within {LEFT_QUICKLY_SECONDS} seconds',
                                                      f'{_percent(now_["left"], n)}% غادروا خلال {LEFT_QUICKLY_SECONDS} ثوانٍ'),
                        'text': say('Put your strongest video first, so it is the first thing people see.',
                                    'ضع أقوى فيديو لديك في البداية ليكون أول ما يراه الزائر.'),
                        'href': builder, 'action': say('Reorder videos', 'رتّب الفيديوهات')})
        elif reachable and not now_['contacted'] and sum(1 for v in visits if v['opened'] and v['visitor_id']) >= MIN_VISITS_FOR_ADVICE:
            out.append({'icon': 'mouse-pointer-click', 'title': say('People watch, but nobody contacted you', 'يشاهدون أعمالك، لكن لم يتواصل أحد'),
                        'text': say('Say what you offer and how to start in your intro, and check that your contact links work.',
                                    'وضّح في مقدمتك ما تقدمه وكيف يبدأ العميل معك، وتأكد من أن روابط التواصل تعمل.'),
                        'href': builder, 'action': say('Edit your intro', 'عدّل مقدمتك')})
        direct = sources.get(DIRECT, 0)
        named = next(((s, c) for s, c in sources.most_common() if s != DIRECT), None)
        if direct / n >= .5:
            out.append({'icon': 'link', 'title': say(f'{_percent(direct, n)}% of visits have no known source',
                                                     f'{_percent(direct, n)}% من الزيارات بلا مصدر معروف'),
                        'text': say('WhatsApp and many apps hide where a click came from. Share a marked link and you will see it here.',
                                    'واتساب وتطبيقات كثيرة تخفي مصدر الضغطة. شارك رابطًا مخصصًا لكل مكان ليظهر هنا.'),
                        'href': '#share', 'action': say('Get the links', 'احصل على الروابط')})
        elif named:
            out.append({'icon': 'trending-up', 'title': say(f'Most known visits come from {source_label(named[0], False)}',
                                                            f'أكثر الزيارات المعروفة من {source_label(named[0], True)}'),
                        'text': say(f'It brought {count_text(named[1], VISITS, False)} in this period, so new work is worth posting there first.',
                                    f'جاء منه {count_text(named[1], VISITS, True)} في هذه الفترة، فانشر جديدك هناك أولًا.'),
                        'href': '#sources', 'action': say('See sources', 'اعرض المصادر')})
        if now_['opened'] >= MIN_VISITS_FOR_ADVICE and len(unopened) >= 3:
            out.append({'icon': 'eye-off', 'title': say(f'Nobody opened {count_text(len(unopened), VIDEOS, False)}',
                                                        f'لم يفتح أحد {count_text(len(unopened), VIDEOS, True)}'),
                        'text': say('Change their covers and titles, or remove the weaker ones.', 'غيّر صورها وعناوينها، أو احذف الأضعف منها.'),
                        'href': '#videos', 'action': say('See which', 'اعرف أيها')})
    return out[:3]


def _feed(visits, history, now, arabic):
    """The latest visits, one line of life each."""
    rows = []
    for v in visits[:FEED_SIZE]:
        nth = history.get(v['visitor_id'], []).index(v['id']) + 1 if v['id'] in history.get(v['visitor_id'], []) else 1
        rows.append({
            'country': v['country'], 'code': COUNTRY_CODES.get(v['country'], ''), 'city': v['city'],
            'source': source_label(v['source'], arabic), 'known_source': v['source'] != DIRECT,
            'device': DEVICES[v['device']][arabic], 'when': when_text(v['at'], now, arabic),
            'seconds': v['seconds'], 'duration': duration_text(v['seconds'], arabic),
            'videos': [{'title': x['title'] or ('فيديو محذوف' if arabic else 'a deleted video'), 'pct': x['pct']} for x in list(v['opened'].values())[:3]],
            'more_videos': max(0, len(v['opened']) - 3),
            'contacts': [KIND_LABELS[k][arabic] for k in v['contacts']], 'socials': v['socials'],
            'nth': nth, 'interested': interested(v),
        })
    return rows


def build_insights(user, period='7', zone=None, arabic=False, base=None):
    """Template context for one creator and one period."""
    arabic = bool(arabic)
    zone = zone or clean_zone(None)
    period = clean_period(period)
    base = base or {'builder_url': '#', 'portfolio_url': f'/{user.username}/'}
    now = timezone.now().astimezone(zone)

    everyone = human_visits(user)
    all_time = everyone.count()
    first = everyone.order_by('created_at').values_list('created_at', flat=True).first()
    if period == 'all':
        start = before = None
        first_day = first.astimezone(zone).date() if first else now.date()
    else:
        days = int(period)
        first_day = now.date() - timedelta(days=days - 1)
        start = _midnight(first_day, zone)
        # The same stretch of the period before, up to this time of day, so today's half day compares fairly
        before = load_visits(user, _midnight(first_day - timedelta(days=days), zone), now - timedelta(days=days), zone)

    visits = load_visits(user, start, now + timedelta(minutes=1), zone)
    current = _summary(visits)
    # Only compare when tracking already covered the period before
    comparable = start is not None and first is not None and first < start
    previous = _summary(before) if comparable else None

    history = defaultdict(list)
    ids = {v['visitor_id'] for v in visits if v['visitor_id']}
    if ids:
        for visitor_id, pk in (everyone.exclude(visitor_id='').order_by('created_at', 'id').values_list('visitor_id', 'id')):
            if visitor_id in ids:
                history[visitor_id].append(pk)
    returning = sum(1 for rows in history.values() if len(rows) > 1)

    sources = Counter(v['source'] for v in visits)
    contacts = Counter(k for v in visits for k in v['contacts'])
    socials = Counter(k for v in visits for k in v['socials'])
    countries = Counter(v['country'] for v in visits if v['country'])
    cities = Counter((v['city'], v['country']) for v in visits if v['city'])
    devices = Counter(v['device'] for v in visits)
    videos, unopened = _videos(user, visits)
    times = _times(visits, arabic)
    points, step = _series(visits, first_day, now.date(), arabic)
    best = max(points, key=lambda p: p['views'], default=None)

    def change(key, text=None):
        return _change(current[key], previous[key], arabic, text) if previous else None

    separator = '&' if '?' in base['portfolio_url'] else '?'
    return {
        'period': period,
        'has_data': all_time > 0,
        'all_time_views': all_time,
        'first_day': day_text(first.astimezone(zone).date(), arabic, year=True) if first else '',
        'time_zone': zone.key,
        'live_now': everyone.filter(last_seen_at__gte=now - timedelta(seconds=LIVE_SECONDS)).values('session_id').distinct().count(),

        'total_views': current['visits'], 'unique_visitors': current['people'], 'returning': returning,
        'people_text': count_text(current['people'], PEOPLE, arabic),
        'opened': current['opened'], 'opened_share': _percent(current['opened'], current['visits']),
        'contacted': current['contacted'], 'contacted_share': _percent(current['contacted'], current['visits']),
        'typical_seconds': current['seconds'], 'typical_time': duration_text(current['seconds'], arabic),
        'left_quickly': current['left'], 'bounce_rate': _percent(current['left'], current['visits']),
        'views_change': change('visits'), 'opened_change': change('opened'), 'contacted_change': change('contacted'),
        'time_change': change('seconds', lambda s: duration_text(s, arabic)),

        'advice': _advice(user, current, visits, sources, unopened, times, arabic, base),
        'points': points, 'chart_data': json.dumps(points, ensure_ascii=False), 'step': step,
        'best_point': best if best and best['views'] else None,

        'traffic_sources': _bars(sources, 8, lambda s: source_label(s, arabic)),
        'share_links': [{'key': tag, 'name': source_label(name, arabic), 'url': f'{base["portfolio_url"]}{separator}from={tag}'}
                        for tag, name in SHARE_PLACES],
        'top_projects': videos, 'unopened_projects': unopened,
        'contact_rows': _bars(contacts, None, lambda k: KIND_LABELS[k][arabic]),
        'social_rows': _bars(socials, 6),
        'top_locations': [{**row, 'country': row['key'], 'code': COUNTRY_CODES.get(row['key'], '')} for row in _bars(countries, 6)],
        'unknown_locations': sum(1 for v in visits if not v['country']),
        'top_cities': [city for (city, _), _n in cities.most_common(5)],
        'devices': _bars(devices, None, lambda d: DEVICES[d][arabic]),
        'browsers': Counter(v['browser'] for v in visits).most_common(4),
        'times': times, 'min_visits_for_times': MIN_VISITS_FOR_TIMES,
        'feed': _feed(visits, history, now, arabic),
    }


def export_rows(user, period, zone, arabic=False):
    """The visits of a period as spreadsheet rows, header first."""
    start = None if period == 'all' else _midnight(timezone.now().astimezone(zone).date() - timedelta(days=int(period) - 1), zone)
    yield (['التاريخ', 'الدولة', 'المدينة', 'المصدر', 'الجهاز', 'المتصفح', 'المدة بالثواني', 'الفيديوهات المفتوحة', 'التواصل'] if arabic else
           ['Date', 'Country', 'City', 'Source', 'Device', 'Browser', 'Seconds', 'Videos opened', 'Contacted by'])
    for v in load_visits(user, start, timezone.now() + timedelta(minutes=1), zone):
        yield [f'{v["at"]:%Y-%m-%d %H:%M}', v['country'], v['city'], source_label(v['source'], arabic), DEVICES[v['device']][arabic],
               v['browser'], v['seconds'],
               ' | '.join(x['title'] + (f' ({x["pct"]}%)' if x['pct'] is not None else '') for x in v['opened'].values()),
               ' | '.join([KIND_LABELS[k][arabic] for k in v['contacts']] + v['socials'])]
