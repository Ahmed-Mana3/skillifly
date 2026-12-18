"""Payment receipt review: the queue behind /manage/receipts/.

An InstaPay / Vodafone Cash receipt switches its plan on the moment it is uploaded (payments/views.py), so
reviewing is an after-the-fact check against the money that really arrived: approving confirms the receipt,
rejecting turns its plan off again. A receipt stays in the queue until someone reviews it (``reviewed_at``).
"""
import re
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import ManualPayment, Profile, StoragePack, UserPayment

# Receipts uploaded before ManualPayment.user_payment existed are matched to the plan created with them.
MATCH_WINDOW = timedelta(minutes=3)

TABS = [('todo', 'To check'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('all', 'All')]

REJECT_REASONS = [
    ('not_received', 'The money never arrived'),
    ('wrong_amount', 'The amount is wrong'),
    ('fake', 'Edited or fake screenshot'),
    ('reused', 'Receipt already used before'),
    ('unreadable', 'Can\'t read the receipt'),
]

# Plan types still found on old receipts, next to payments.views.PLAN_CATALOGUE.
LEGACY_PLANS = {'pro_monthly': ('250.00', 'Monthly', 30), 'annual': ('449.00', 'Annual', 365)}


def _plan(plan_type):
    from payments import pricing
    return pricing.item(plan_type) or LEGACY_PLANS.get(plan_type)


def _list_price(receipt):
    """What the plan cost on the day the receipt was sent."""
    from payments import pricing
    if pricing.item(receipt.plan_type):
        return pricing.price_at(receipt.plan_type, receipt.created_at)
    return Decimal(_plan(receipt.plan_type)[0])


def is_storage(receipt):
    from payments import pricing
    return receipt.plan_type in pricing.STORAGE_CATALOGUE


def unreviewed():
    return ManualPayment.objects.filter(reviewed_at__isnull=True)


def tab_queryset(tab):
    qs = ManualPayment.objects.select_related(
        'user', 'user__personal_info', 'user_payment__subscription', 'storage_pack', 'reviewed_by')
    if tab == 'todo':
        return qs.filter(reviewed_at__isnull=True).order_by('created_at')  # oldest first: first in, first checked
    if tab == 'approved':
        return qs.filter(reviewed_at__isnull=False, status='verified').order_by('-reviewed_at')
    if tab == 'rejected':
        return qs.filter(status='rejected').order_by('-reviewed_at', '-created_at')
    return qs.order_by('-created_at')


def search(qs, q):
    return qs.filter(Q(user__username__icontains=q) | Q(user__email__icontains=q)
                     | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q)
                     | Q(sender_identifier__icontains=q) | Q(discount_code_used__icontains=q))


def counts():
    return {
        'todo': unreviewed().count(),
        'approved': ManualPayment.objects.filter(reviewed_at__isnull=False, status='verified').count(),
        'rejected': ManualPayment.objects.filter(status='rejected').count(),
        'all': ManualPayment.objects.count(),
    }


def waiting():
    """What the manage hub shows: receipts nobody has checked yet, and the money they stand for."""
    amounts = list(unreviewed().values_list('amount_expected', flat=True))
    return {'count': len(amounts), 'value': sum(amounts), 'value_label': f'{int(round(sum(amounts))):,}'}


def sender_key(value):
    """Phone numbers compare on their last 10 digits (01xx… and +201xx… are the same), handles case-insensitively."""
    value = (value or '').strip()
    digits = re.sub(r'\D', '', value)
    if re.fullmatch(r'[\d\s+\-().]+', value) and len(digits) >= 8:
        return digits[-10:]
    return re.sub(r'\s+', '', value).lstrip('@').lower()


def link_payments(receipts):
    """Set ``.payment`` on each receipt: its own plan, else the closest unclaimed one for the same user and amount."""
    missing = [r for r in receipts if not r.user_payment_id and not is_storage(r)]
    for r in receipts:
        r.payment = r.user_payment
    if not missing:
        return receipts
    claimed = set(ManualPayment.objects.exclude(user_payment=None).values_list('user_payment_id', flat=True))
    pool = {}
    for p in (UserPayment.objects.filter(user_id__in={r.user_id for r in missing})
              .exclude(id__in=claimed).select_related('subscription')):
        pool.setdefault(p.user_id, []).append(p)
    for r in sorted(missing, key=lambda r: r.created_at):
        options = [p for p in pool.get(r.user_id, [])
                   if p.amount == r.amount_expected and abs(p.date - r.created_at) <= MATCH_WINDOW]
        if options:
            r.payment = min(options, key=lambda p: abs(p.date - r.created_at))
            pool[r.user_id].remove(r.payment)
    return receipts


def annotate(receipts):
    """Everything the review card shows next to the screenshot, including what looks off."""
    link_payments(receipts)
    if not receipts:
        return receipts
    now = timezone.now()
    user_ids = {r.user_id for r in receipts}
    per_user = {}
    for uid in ManualPayment.objects.filter(user_id__in=user_ids).values_list('user_id', flat=True):
        per_user[uid] = per_user.get(uid, 0) + 1
    # Who else sent money from the same number / handle. Small table, so compare in Python.
    senders = {}
    for uid, username, sender in ManualPayment.objects.values_list('user_id', 'user__username', 'sender_identifier'):
        senders.setdefault(sender_key(sender), {})[uid] = username

    for r in receipts:
        info = getattr(r.user, 'personal_info', None)
        r.name = (info.full_name if info and info.full_name else '') or r.user.get_full_name() or r.user.username
        plan = _plan(r.plan_type)
        r.plan_label = plan[1] if plan else r.plan_type.replace('_', ' ').title()
        r.list_price = _list_price(r) if plan else None
        r.discount_pct = None
        if r.list_price and r.amount_expected < r.list_price:
            r.discount_pct = round(100 - float(r.amount_expected) / float(r.list_price) * 100)
        r.others = sorted(u for uid, u in senders.get(sender_key(r.sender_identifier), {}).items() if uid != r.user_id)
        r.user_receipts = per_user.get(r.user_id, 1)
        r.ai_failed = r.status == 'needs_review' and (r.rejection_reason or '').startswith('AI Error')
        r.image_ok = bool(r.receipt_image) and r.receipt_image.storage.exists(r.receipt_image.name)
        p = r.payment
        r.is_storage = is_storage(r)
        if r.is_storage:
            pack = r.storage_pack
            r.plan_end = pack.expires_at if pack and pack.status == 'paid' else None
        else:
            r.plan_end = p.expiration_date if p and p.status == 'paid' else None
        r.plan_live = bool(r.plan_end and r.plan_end > now)

        flags = []
        if r.others:
            flags.append(('bad', 'Same sender as ' + ', '.join(f'@{u}' for u in r.others[:3])
                          + (f' +{len(r.others) - 3}' if len(r.others) > 3 else '')))
        if not r.image_ok:
            flags.append(('bad', 'Screenshot file is missing'))
        if r.discount_pct and not r.discount_code_used:
            # A hint, not a red flag: the price may have changed while they were paying.
            flags.append(('info', f'{r.discount_pct}% under the {r.list_price:.0f} EGP price, no coupon'))
        if (r.storage_pack if r.is_storage else p) is None and r.status != 'rejected':
            flags.append(('warn', 'No plan found for this receipt'))
        if r.ai_failed:
            flags.append(('info', 'The AI check never ran (API key error)'))
        if r.user_receipts > 1:
            flags.append(('info', f'{r.user_receipts} receipts from this user'))
        r.flags = flags
        r.flagged = any(tone == 'bad' for tone, _ in flags)
        r.reject_reason = '' if r.ai_failed else (r.rejection_reason or '')
    return receipts


def reason_text(code, note):
    label = dict(REJECT_REASONS).get(code, '')
    note = (note or '').strip()[:300]
    return f'{label}: {note}' if label and note else (label or note)


def _has_live_plan(user_id):
    return any(p.is_active for p in UserPayment.objects.filter(user_id=user_id, status='paid')
               .select_related('subscription'))


def _activate(receipt):
    """Switch a plan on for a receipt that never got one, the way payments.views does at upload."""
    from payments.views import _get_or_create_subscription
    _, name, days = _plan(receipt.plan_type) or _plan('monthly')
    payment = UserPayment.objects.create(
        user=receipt.user, subscription=_get_or_create_subscription(name, days), amount=receipt.amount_expected,
        status='paid', fawaterk_intent_key=f'MANUAL-{uuid.uuid4().hex[:12].upper()}',
        discount_code_used=receipt.discount_code_used or None)
    return payment


# approve / reject look the plan up before the transaction and open it with a write: on SQLite a transaction
# that reads first cannot take the write lock while another request writes (UpdateLastSeenMiddleware) and fails.

def _approve_storage(receipt, by):
    pack = receipt.storage_pack
    with transaction.atomic():
        _decide(receipt, by, 'verified', None)
        if pack is None:
            pack = StoragePack(user=receipt.user, video_count=_pack_videos(), amount=receipt.amount_expected)
        if pack.status != 'paid':
            pack.activate()   # keeps its first start date, so a mistaken rejection costs the user nothing
        if receipt.storage_pack_id != pack.pk:
            receipt.storage_pack = pack
            receipt.save(update_fields=['storage_pack'])


def _pack_videos():
    from payments import pricing
    return pricing.STORAGE_PACK_VIDEOS


def _reject_storage(receipt, by, reason):
    """The extra videos go; the plan and the portfolio stay as they are."""
    with transaction.atomic():
        _decide(receipt, by, 'rejected', reason or None)
        if receipt.storage_pack and receipt.storage_pack.status == 'paid':
            receipt.storage_pack.switch_off()


def approve(receipt, by):
    if is_storage(receipt):
        return _approve_storage(receipt, by)
    payment = link_payments([receipt])[0].payment
    with transaction.atomic():
        _decide(receipt, by, 'verified', None)
        if payment is None:
            payment = _activate(receipt)
        elif payment.status != 'paid':
            payment.status = 'paid'
            payment.save(update_fields=['status'])
        _link(receipt, payment)
        if payment.is_active:
            Profile.objects.filter(user_id=receipt.user_id).update(is_public=True)
    return payment


def reject(receipt, by, reason):
    """Turn the receipt's plan off; the portfolio goes private unless another paid plan still runs."""
    if is_storage(receipt):
        return _reject_storage(receipt, by, reason)
    payment = link_payments([receipt])[0].payment
    with transaction.atomic():
        _decide(receipt, by, 'rejected', reason or None)
        if payment is not None:
            if payment.status == 'paid':
                payment.status = 'rejected'
                payment.save(update_fields=['status'])
            _link(receipt, payment)
        if not _has_live_plan(receipt.user_id):
            Profile.objects.filter(user_id=receipt.user_id).update(is_public=False)
    return payment


def _decide(receipt, by, status, reason):
    receipt.status, receipt.rejection_reason = status, reason
    receipt.reviewed_at, receipt.reviewed_by = timezone.now(), by
    receipt.save(update_fields=['status', 'rejection_reason', 'reviewed_at', 'reviewed_by'])


def _link(receipt, payment):
    if receipt.user_payment_id != payment.pk:
        receipt.user_payment = payment
        receipt.save(update_fields=['user_payment'])


def reopen(receipt):
    """Back into the queue. The plan stays as the last decision left it until the receipt is decided again."""
    receipt.status, receipt.reviewed_at, receipt.reviewed_by = 'needs_review', None, None
    receipt.save(update_fields=['status', 'reviewed_at', 'reviewed_by'])
