"""Skillifly Rewards for clients: points, "3 services, the 3rd on us", tiers and badges.

Points are never stored: they are recomputed from what happened, so the dashboard,
the rewards page and the manage page always agree.

- A confirmed paid service (ClientService) earns POINTS_PER_SERVICE.
- Rating an editor earns REVIEW_POINTS, for up to REVIEW_CAP different editors
  (capped so nobody can farm a free service out of reviews alone).
- Joining the "Request a service" waiting list earns WAITLIST_POINTS once.

Every REWARD_AT points (two services) unlock a free service: ``sync`` grants it as a
FreeEdit with source='loyalty', which the client spends from the free-edit page like
any other free edit. Free services earn no points.
"""
from django.db import transaction
from django.utils import timezone

from core.models import ActivationEvent, ClientReview, ClientService, CustomUser, FreeEdit

POINTS_PER_SERVICE = 100
REWARD_AT = 200
REVIEW_POINTS = 20
REVIEW_CAP = 3
WAITLIST_POINTS = 10

# (key, English, Arabic, lifetime points needed)
TIERS = [
    ('member', 'Member', 'عضو', 0),
    ('silver', 'Silver', 'فضي', 300),
    ('gold', 'Gold', 'ذهبي', 700),
    ('platinum', 'Platinum', 'بلاتيني', 1500),
]

# (key, icon, English name, English hint, Arabic name, Arabic hint)
BADGES = [
    ('first_service', 'clapperboard', 'First service', 'Complete a service with any editor',
     'أول خدمة', 'أكمل خدمة مع أي محرر'),
    ('first_review', 'star', 'First review', 'Rate an editor you worked with',
     'أول تقييم', 'قيّم محررًا عملت معه'),
    ('reward', 'gift', 'On the house', 'Unlock your first free service',
     'على حسابنا', 'افتح أول خدمة مجانية'),
    ('regular', 'repeat', 'Regular', 'Complete 3 services',
     'عميل دائم', 'أكمل 3 خدمات'),
    ('critic', 'badge-check', 'Trusted critic', 'Rate 3 different editors',
     'مقيّم موثوق', 'قيّم 3 محررين مختلفين'),
    ('insider', 'bell-ring', 'Insider', 'Join the "Request a service" list',
     'من الأوائل', 'انضم لقائمة "اطلب خدمة"'),
]


def _review_events(user):
    """The first review per editor, oldest first, capped at REVIEW_CAP editors."""
    seen, out = set(), []
    for r in ClientReview.objects.filter(reviewer=user).order_by('created_at'):
        if r.user_id not in seen:
            seen.add(r.user_id)
            out.append(r)
    return out[:REVIEW_CAP], len(seen)


def ledger(user, arabic=False):
    """Every points event, newest first: [{at, label, detail, points, kind}]."""
    rows = []
    for s in ClientService.objects.filter(client=user, status='confirmed').select_related('editor'):
        who = f'@{s.editor.username}' if s.editor else ''
        rows.append({'at': s.confirmed_at or s.created_at, 'kind': 'service', 'points': POINTS_PER_SERVICE,
                     'label': 'خدمة مكتملة' if arabic else 'Service completed',
                     'detail': ' · '.join(filter(None, [s.title, who]))})
    reviews, _ = _review_events(user)
    for r in reviews:
        rows.append({'at': r.created_at, 'kind': 'review', 'points': REVIEW_POINTS,
                     'label': 'قيّمت محررًا' if arabic else 'Rated an editor', 'detail': f'@{r.user.username}'})
    joined = ActivationEvent.objects.filter(user=user, name='service_request_interest').order_by('created_at').first()
    if joined:
        rows.append({'at': joined.created_at, 'kind': 'waitlist', 'points': WAITLIST_POINTS,
                     'label': 'انضممت لقائمة "اطلب خدمة"' if arabic else 'Joined the "Request a service" list',
                     'detail': ''})
    for g in FreeEdit.objects.filter(client=user, source='loyalty'):
        rows.append({'at': g.created_at, 'kind': 'reward', 'points': 0,
                     'label': 'فتحت خدمة مجانية' if arabic else 'Free service unlocked',
                     'detail': 'خدمتك الثالثة على حسابنا' if arabic else 'Your 3rd service is on us'})
    rows.sort(key=lambda r: r['at'], reverse=True)
    return rows


def total_points(user):
    services = ClientService.objects.filter(client=user, status='confirmed').count()
    reviews, _ = _review_events(user)
    joined = ActivationEvent.objects.filter(user=user, name='service_request_interest').exists()
    return services * POINTS_PER_SERVICE + len(reviews) * REVIEW_POINTS + (WAITLIST_POINTS if joined else 0)


def sync(user):
    """Grant the free services the client has earned and not received yet. Returns how many were added."""
    with transaction.atomic():
        CustomUser.objects.select_for_update().filter(pk=user.pk).first()  # one sync per client at a time
        earned = total_points(user) // REWARD_AT
        granted = FreeEdit.objects.filter(client=user, source='loyalty').count()
        for _ in range(max(0, earned - granted)):
            FreeEdit.objects.create(client=user, source='loyalty', note='Rewards: 3rd service on us')
        return max(0, earned - granted)


def _tier(points, arabic):
    current = TIERS[0]
    for t in TIERS:
        if points >= t[3]:
            current = t
    idx = TIERS.index(current)
    nxt = TIERS[idx + 1] if idx + 1 < len(TIERS) else None
    span = (nxt[3] - current[3]) if nxt else 1
    return {
        'key': current[0], 'name': current[2] if arabic else current[1], 'level': idx + 1,
        'next_name': (nxt[2] if arabic else nxt[1]) if nxt else '',
        'to_next': (nxt[3] - points) if nxt else 0,
        'pct': min(100, round((points - current[3]) * 100 / span)) if nxt else 100,
        'ladder': [{'key': k, 'name': ar if arabic else en, 'at': at, 'reached': points >= at}
                   for k, en, ar, at in TIERS],
    }


def summary(user, arabic=False):
    """Everything the client pages show about rewards. Call ``sync`` first."""
    points = total_points(user)
    services = ClientService.objects.filter(client=user, status='confirmed').count()
    pending = ClientService.objects.filter(client=user, status='pending').count()
    reviews, reviewed_editors = _review_events(user)
    joined = ActivationEvent.objects.filter(user=user, name='service_request_interest').exists()
    loyalty = FreeEdit.objects.filter(client=user, source='loyalty')
    ready = [g for g in loyalty.filter(status='available') if g.is_usable]
    in_cycle = points % REWARD_AT

    unlocked = {
        'first_service': services >= 1, 'first_review': reviewed_editors >= 1, 'reward': loyalty.exists(),
        'regular': services >= 3, 'critic': reviewed_editors >= 3, 'insider': joined,
    }
    badges = [{'key': k, 'icon': icon, 'name': ar_n if arabic else en_n, 'hint': ar_h if arabic else en_h,
               'unlocked': unlocked[k]} for k, icon, en_n, en_h, ar_n, ar_h in BADGES]
    # The punch card: two paid services, then one on us.
    stamps = [
        {'n': 1, 'filled': in_cycle >= POINTS_PER_SERVICE or bool(ready), 'free': False},
        {'n': 2, 'filled': bool(ready), 'free': False},
        {'n': 3, 'filled': bool(ready), 'free': True},
    ]
    return {
        'points': points,
        'in_cycle': in_cycle,
        'cycle_pct': 100 if ready else round(in_cycle * 100 / REWARD_AT),
        'to_reward': 0 if ready else REWARD_AT - in_cycle,
        'reward_at': REWARD_AT,
        'rewards_ready': len(ready),
        'rewards_total': loyalty.count(),
        'services': services,
        'pending_claims': pending,
        'tier': _tier(points, arabic),
        'badges': badges,
        'badges_unlocked': sum(1 for b in badges if b['unlocked']),
        'stamps': stamps,
        'ways': [
            {'icon': 'clapperboard', 'points': POINTS_PER_SERVICE, 'done': services,
             'label': 'أكمل خدمة مع أي محرر' if arabic else 'Complete a service with any editor',
             'note': (f'{services} مكتملة' if arabic else f'{services} done')},
            {'icon': 'star', 'points': REVIEW_POINTS, 'done': min(reviewed_editors, REVIEW_CAP),
             'label': 'قيّم محررًا عملت معه' if arabic else 'Rate an editor you worked with',
             'note': (f'{min(reviewed_editors, REVIEW_CAP)} من {REVIEW_CAP}' if arabic
                      else f'{min(reviewed_editors, REVIEW_CAP)} of {REVIEW_CAP}')},
            {'icon': 'bell-ring', 'points': WAITLIST_POINTS, 'done': int(joined),
             'label': 'انضم لقائمة "اطلب خدمة"' if arabic else 'Join the "Request a service" list',
             'note': ('تم' if joined else 'مرة واحدة') if arabic else ('Done' if joined else 'Once')},
        ],
        'now': timezone.now(),
    }


def confirm(service, by=None):
    """Team confirms a claim (or a logged service). Returns how many free services it unlocked."""
    service.status = 'confirmed'
    service.confirmed_at = timezone.now()
    if by is not None and service.logged_by_id is None:
        service.logged_by = by
    service.save()
    return sync(service.client)
