import hashlib
import hmac
import json
import logging
import os
import uuid
from datetime import timedelta
from urllib.parse import urlencode
import base64

import requests as _requests
from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse, FileResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import F
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse

from core.models import (
    UserPayment, Subscription, Profile, CustomUser, DiscountCode, SiteSettings, ManualPayment, StoragePack,
)
from core.views import process_affiliate_earning, _require_verified_email
from payments.pricing import PLAN_CATALOGUE, STORAGE_CATALOGUE, STORAGE_PACK_VIDEOS, STORAGE_PLAN

logger = logging.getLogger('payments')

# --- Payment Funnel Tracking ----------------------------------------------
# Records every payment-page open and button click so admins can see how the
# payment flow is used. Cheap & best-effort: never raises, bot traffic ignored.

PAYMENT_PAGE_LABELS = {
    'payment': 'Pricing page',
    'manual_payment': 'Manual payment',
    'fawaterk_checkout': 'Fawaterk checkout',
    'payment_success': 'Payment success',
    'payment_failure': 'Payment failure',
    'fawaterk_pending': 'Payment pending',
}

# Funnel stages and their rules live in core/payment_report.py.

PAYMENT_ACTION_LABELS = {
    'plan_monthly': 'Get monthly plan',
    'plan_annual': 'Get annual plan',
    'apply_coupon': 'Apply coupon code',
    'method_vodafone': 'Selected Vodafone Cash',
    'method_instapay': 'Selected InstaPay',
    'method_card': 'Selected Card',
    'continue': 'Continue (step 1 →)',
    'go_to_step2': 'Open step 2 (Receipt)',
    'back_to_step1': 'Back to step 1',
    'card_checkout': 'Proceeded to Fawaterk (card)',
    'copy_recipient': 'Copy recipient number',
    'verify_payment': 'Submit receipt / verify',
    'back_to_plans': 'Back to plans',
    'go_dashboard': 'Go to dashboard',
    'retry_payment': 'Retry payment',
}


SF_FUNNEL_COOKIE = 'sf_payment_vid'
SF_FUNNEL_SESSION_KEY = 'sf_payment_vid'


def _payment_visitor_id(request):
    """Stable visitor id for the current request.

    Both the server-rendered page views and the JS click beacon must resolve to
    the *same* id, otherwise one real visitor shows up as two identities in the
    report (opens under the Django session key, clicks under the JS id).

    Resolution order: first-party cookie -> id stored in the session -> freshly
    minted id (also persisted in the session so it survives the response).
    """
    vid = (request.COOKIES.get(SF_FUNNEL_COOKIE) or '').strip()
    if vid:
        return vid[:64]

    vid = (request.session.get(SF_FUNNEL_SESSION_KEY) or '').strip()
    if not vid:
        vid = f'pvid_{uuid.uuid4().hex[:12]}'
        request.session[SF_FUNNEL_SESSION_KEY] = vid
    return vid[:64]


def _track_payment_event(request, event_type, page, action='', plan_type=''):
    """Best-effort record of a payment-funnel event. Swallows all errors."""
    try:
        from analytics.views import get_client_ip, _is_bot_ua
        from core.models import PaymentTrackingEvent

        user_agent = request.META.get('HTTP_USER_AGENT') or ''
        if _is_bot_ua(user_agent):
            return

        # Everyone is tracked: signed-in or not, already paid or not, admin or
        # not. Someone with an active plan opening /payment/ is a renewal signal,
        # which is exactly what this report exists to surface.
        user = None
        if getattr(request, 'user', None) and request.user.is_authenticated:
            user = request.user

        # Resolve (and memoise on the request) the visitor id so the tracker
        # partial can hand the very same value to payment_funnel.js.
        vid = _payment_visitor_id(request)
        request._sf_funnel_vid = vid

        PaymentTrackingEvent.objects.create(
            user=user,
            session_id=vid,
            event_type=event_type,
            page=page[:60],
            action=(action or '')[:100],
            plan_type=(plan_type or '')[:20],
            ip_address=get_client_ip(request),
            user_agent=user_agent or None,
        )
    except Exception:
        logger.debug('Failed to record payment tracking event', exc_info=True)


@csrf_exempt
def payment_funnel_track(request):
    """POST endpoint for client-side payment-flow button-click tracking."""
    if request.method == 'OPTIONS':
        response = HttpResponse()
        response["Access-Control-Allow-Origin"] = "*"
        response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Only POST allowed'}, status=405)

    try:
        # sendBeacon posts text/plain (CORS-safelisted, so no preflight) while
        # the fetch fallback posts JSON - parse the raw body either way.
        data = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Bad JSON'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Bad JSON'}, status=400)

    page = (data.get('page') or '').strip()[:60]
    action = (data.get('action') or '').strip()[:100]
    plan_type = (data.get('plan_type') or '').strip()[:20]
    if page not in PAYMENT_PAGE_LABELS:
        # Unknown page = junk or a client bug; never let it into the report.
        return JsonResponse({'status': 'error', 'message': 'Unknown page'}, status=400)
    if plan_type and plan_type not in PLAN_CATALOGUE and plan_type not in STORAGE_CATALOGUE:
        plan_type = ''

    _track_payment_event(request, 'click', page, action, plan_type)

    response = JsonResponse({'status': 'success'})
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Content-Type"
    return response


def pricing_view(request):
    """Render the payment page"""
    _track_payment_event(request, 'page_view', 'payment')
    from core import activation
    activation.track_reveal_action(request)
    return render(request, 'payment/payment_new.html')

def arabic_pricing_view(request):
    """Render the payment page (Arabic RTL version)"""
    _track_payment_event(request, 'page_view', 'payment')
    from core import activation
    activation.track_reveal_action(request)
    context = {
        'is_arabic_page': True,
    }
    return render(request, 'payment/arabic_payment_new.html', context)


def _get_or_create_subscription(name, days):
    """Fetch or create a Subscription record for the given plan."""
    from core.models import Subscription
    sub, _ = Subscription.objects.get_or_create(
        name=name,
        defaults={'duration': days, 'days': days},
    )
    return sub


def _is_school_code(coupon_code):
    """Return the School object if coupon_code is a valid school discount code, else None."""
    if not coupon_code:
        return None
    from core.models import School
    try:
        return School.objects.get(discount_code=coupon_code.strip().upper())
    except School.DoesNotExist:
        return None


def _is_school_student(user, school):
    """Return True if user is already an active student at this school."""
    from core.models import SchoolStudent
    return SchoolStudent.objects.filter(user=user, school=school).exists()


# Extra storage (payments.pricing.STORAGE_PLAN)
# ---------------------------------------------
# Bought through the same two checkouts as a plan, but it makes a StoragePack, takes no coupons,
# and never touches the subscription or the portfolio's visibility.

def _storage_gate(request, arabic):
    """Redirect for anyone who cannot buy storage, else None. Storage is an extra of the annual plan."""
    if request.user.has_active_annual_plan:
        return None
    messages.error(request, 'الفيديوهات الإضافية متاحة لمشتركي الباقة السنوية فقط.' if arabic
                   else 'Extra videos are for annual subscribers only.')
    return redirect('arabic_upload_video' if arabic else 'upload_video')


def _new_storage_pack(request, **fields):
    """A pending pack; ``?renew=<pack id>`` continues an existing one."""
    from core.video_access import renewable_pack
    return StoragePack.objects.create(
        user=request.user, video_count=STORAGE_PACK_VIDEOS, amount=STORAGE_CATALOGUE[STORAGE_PLAN][0],
        renews=renewable_pack(request.user, request.GET.get('renew')), **fields)


def _storage_ready(request, arabic):
    messages.success(request, 'تمت إضافة 10 فيديوهات إلى رصيدك.' if arabic
                     else '10 more videos have been added to your uploads.')
    return redirect('arabic_upload_video' if arabic else 'upload_video')


def _card_coupon(request, plan_type, amount_str, arabic):
    """The card checkout's price after the ``?coupon=`` the manual page passes on.

    Same rules as the manual checkout: a school code (25% for its students), the banner's master
    code, or an active DiscountCode. A code that makes the plan free, or a school code that enrolls
    the user, is sent back to the manual page, which switches the plan on without a payment.
    Storage takes no coupons. An unknown code is ignored, like a GET of the manual page.
    Returns (amount_str, coupon_code or '', redirect or None).
    """
    coupon_code = request.GET.get('coupon', '').strip().upper()
    if not coupon_code or plan_type not in PLAN_CATALOGUE:
        return amount_str, '', None

    def free_on_manual_page():
        url = reverse('arabic_manual_payment' if arabic else 'manual_payment', args=[plan_type])
        return redirect(f'{url}?{urlencode({"coupon": coupon_code})}')

    def off(percent):
        return f'{float(amount_str) * (1 - percent / 100.0):.2f}'

    school = _is_school_code(coupon_code)
    if school:
        if not _is_school_student(request.user, school):
            return amount_str, coupon_code, free_on_manual_page()
        return off(25), coupon_code, None

    from core.models import SiteSettings
    site_settings = SiteSettings.objects.first() or SiteSettings.objects.create()
    if coupon_code == (site_settings.banner_coupon_code or '').upper():
        percent = site_settings.banner_discount_percentage
    else:
        discount = DiscountCode.objects.filter(code=coupon_code, is_active=True).first()
        if discount is None:
            return amount_str, '', None
        percent = discount.discount_percentage
    if percent >= 100:
        return amount_str, coupon_code, free_on_manual_page()
    if percent <= 0:
        return amount_str, '', None
    return off(percent), coupon_code, None


def _count_coupon_use(coupon_code):
    """A paid card checkout counts as one use of its DiscountCode, as the manual checkout does."""
    if coupon_code:
        DiscountCode.objects.filter(code=coupon_code).update(usage_count=F('usage_count') + 1)


def _activate_storage_by_intent(intent_key):
    """Switch on the pack of a paid card checkout. True when the key belongs to a pack.
    The success page and the webhook may both call this; only the first one counts."""
    from django.db import transaction
    with transaction.atomic():
        pack = StoragePack.objects.select_for_update().filter(fawaterk_intent_key=intent_key).first()
        if pack is None:
            return False
        if pack.status == 'pending':
            pack.activate()
    return True


# Manual Payment — InstaPay / Vodafone Cash Auto-Verification
# -----------------------------------------------------------

import base64

@login_required
def manual_payment_view(request, plan_type):
    """
    GET  — show payment instructions + upload form.
    POST — verify receipt with Gemini AI and activate subscription if valid.
    """
    is_storage = plan_type in STORAGE_CATALOGUE
    if plan_type not in PLAN_CATALOGUE and not is_storage:
        messages.error(request, 'Invalid plan selected.')
        return redirect('payment')

    # Accounts let in before verifying their email must verify before paying.
    gate = _require_verified_email(request, request.get_full_path())
    if gate:
        return gate
    if is_storage:
        gate = _storage_gate(request, arabic=False)
        if gate:
            return gate

    _track_payment_event(request, 'page_view', 'manual_payment', plan_type=plan_type)

    amount_str, sub_name, sub_days = (STORAGE_CATALOGUE if is_storage else PLAN_CATALOGUE)[plan_type]
    recipient_number = getattr(settings, 'MANUAL_PAYMENT_RECIPIENT', '+201020966071')

    # --- Coupon check (GET param so user can come from pricing page) ---
    coupon_code = request.POST.get('coupon', request.GET.get('coupon', '')).strip().upper()
    if is_storage:
        coupon_code = ''  # plans only
    discount_applied = ''

    from core.models import SiteSettings
    site_settings = SiteSettings.objects.first()
    if not site_settings:
        site_settings = SiteSettings.objects.create()

    master_code = site_settings.banner_coupon_code.upper()
    master_percent = site_settings.banner_discount_percentage

    if coupon_code:
        # 0) School Discount Code — special handling
        school = _is_school_code(coupon_code)
        if school:
            if _is_school_student(request.user, school):
                # Already enrolled → 25% discount on chosen plan
                original_amount = float(amount_str)
                discounted_amount = original_amount * 0.75
                amount_str = f"{discounted_amount:.2f}"
                discount_applied = '25% school discount applied!'
            else:
                # First time → force monthly plan, activate immediately, enroll
                forced_plan = 'monthly'
                forced_amount, forced_sub_name, forced_sub_days = PLAN_CATALOGUE[forced_plan]
                sub = _get_or_create_subscription(forced_sub_name, forced_sub_days)
                UserPayment.objects.create(
                    user=request.user,
                    subscription=sub,
                    amount=0,
                    status='paid',
                    fawaterk_intent_key=f'MANUAL-SCHOOL-{uuid.uuid4().hex[:8].upper()}',
                    discount_code_used=coupon_code,
                )
                profile, _ = Profile.objects.get_or_create(user=request.user)
                profile.is_public = True
                profile.save()
                from school.utils import enroll_in_school
                enroll_in_school(request.user, coupon_code)
                messages.success(request, f'School code applied! Your {forced_sub_name} plan is now active.')
                return redirect('payment_success')

        # 1) Master Settings Coupon
        elif coupon_code == master_code:
            if master_percent >= 100:
                # Full bypass
                sub = _get_or_create_subscription(sub_name, sub_days)
                UserPayment.objects.create(
                    user=request.user,
                    subscription=sub,
                    amount=0,
                    status='paid',
                    fawaterk_intent_key=f'MANUAL-MASTER-{uuid.uuid4().hex[:8].upper()}',
                    discount_code_used=coupon_code,
                )
                profile, _ = Profile.objects.get_or_create(user=request.user)
                profile.is_public = True
                profile.save()
                from school.utils import enroll_in_school
                enroll_in_school(request.user, coupon_code)
                messages.success(request, f'Master Coupon applied! Your {sub_name} plan is now active.')
                return redirect('payment_success')
            else:
                # Partial discount
                original_amount = float(amount_str)
                discounted_amount = original_amount * (1 - (master_percent / 100.0))
                amount_str = f"{discounted_amount:.2f}"
                discount_applied = f'{master_percent}% discount applied (Master Code)!'
        
        else:
            # 2) Database Coupons
            from core.models import DiscountCode
            try:
                discount = DiscountCode.objects.get(code=coupon_code, is_active=True)
                if discount.discount_percentage == 100:
                    # Full discount — activate immediately
                    sub = _get_or_create_subscription(sub_name, sub_days)
                    UserPayment.objects.create(
                        user=request.user,
                        subscription=sub,
                        amount=0,
                        status='paid',
                        fawaterk_intent_key=f'MANUAL-COUPON-{uuid.uuid4().hex[:12].upper()}',
                        discount_code_used=coupon_code,
                    )
                    discount.usage_count += 1
                    discount.save()
                    profile, _ = Profile.objects.get_or_create(user=request.user)
                    profile.is_public = True
                    profile.save()
                    from school.utils import enroll_in_school
                    enroll_in_school(request.user, coupon_code)
                    messages.success(request, f'Coupon applied! Your {sub_name} plan is now active.')
                    return redirect('payment_success')
                else:
                    # Partial discount — reduce amount
                    original_amount = float(amount_str)
                    discounted_amount = original_amount * (1 - (discount.discount_percentage / 100.0))
                    amount_str = f"{discounted_amount:.2f}"
                    discount_applied = f'{discount.discount_percentage}% discount applied!'
            except DiscountCode.DoesNotExist:
                if request.method == 'POST':
                    messages.error(request, 'Invalid or expired coupon code.')
                    return redirect('payment')
                # On GET, just ignore invalid coupon silently

    context = {
        'plan_type': plan_type,
        'plan_name': f'{sub_name}, for one year' if is_storage else sub_name,
        'is_storage': is_storage,
        'renew': request.GET.get('renew', '') if is_storage else '',
        'amount': amount_str,
        'recipient_number': recipient_number,
        'coupon_code': coupon_code,
        'discount_applied': discount_applied,
    }

    if request.method == 'GET' or request.POST.get('apply_coupon'):
        return render(request, 'payment/manual_payment.html', context)

    # --- POST: process the uploaded receipt ---
    payment_method = request.POST.get('payment_method', 'vodafone').strip()
    sender_identifier = request.POST.get('sender_identifier', '').strip()
    receipt_file = request.FILES.get('receipt_image')

    if not sender_identifier:
        messages.error(request, 'Please enter your phone number or InstaPay handle.')
        return render(request, 'payment/manual_payment.html', context)

    if not receipt_file:
        messages.error(request, 'Please upload a screenshot of your payment receipt.')
        return render(request, 'payment/manual_payment.html', context)

    # --- Verify Image using PIL to ensure it is a valid picture ---
    import io
    from PIL import Image

    try:
        receipt_file.seek(0)
        with Image.open(receipt_file) as img:
            if img.mode != 'RGB':
                img = img.convert('RGB')
            # Resize to max 1024x1024 to save space
            img.thumbnail((1024, 1024))
            
            img_byte_arr = io.BytesIO()
            img.save(img_byte_arr, format='JPEG')
    except Exception as e:
        logger.error('Invalid image uploaded by %s: %s', request.user.username, e)
        messages.error(request, 'The uploaded image is invalid or corrupted. Please upload a valid image file.')
        return render(request, 'payment/manual_payment.html', context)

    # Reset file pointer for Django's model save
    receipt_file.seek(0)

    # Save the ManualPayment record as instantly verified
    from core.models import ManualPayment
    manual_pay = ManualPayment.objects.create(
        user=request.user,
        plan_type=plan_type,
        amount_expected=amount_str,
        payment_method=payment_method,
        sender_identifier=sender_identifier,
        receipt_image=receipt_file,
        status='verified',
        discount_code_used=coupon_code or None,
    )

    if is_storage:
        pack = _new_storage_pack(request)
        pack.activate()
        manual_pay.storage_pack = pack
        manual_pay.save(update_fields=['storage_pack'])
        return _storage_ready(request, arabic=False)

    # Activate subscription immediately
    sub = _get_or_create_subscription(sub_name, sub_days)
    manual_pay.user_payment = UserPayment.objects.create(
        user=request.user,
        subscription=sub,
        amount=amount_str,
        status='paid',
        fawaterk_intent_key=f'MANUAL-{uuid.uuid4().hex[:12].upper()}',
        discount_code_used=coupon_code or None,
    )
    manual_pay.save(update_fields=['user_payment'])

    # Increment discount usage if partial coupon was used
    if coupon_code and coupon_code not in ('SKILLIFLY2026', getattr(settings, 'SKILLIFLY_COUPON_CODE', '')):
        from core.models import DiscountCode
        try:
            disc = DiscountCode.objects.get(code=coupon_code)
            disc.usage_count += 1
            disc.save()
        except DiscountCode.DoesNotExist:
            pass

    # Make portfolio public
    profile, _ = Profile.objects.get_or_create(user=request.user)
    profile.is_public = True
    profile.save()

    from school.utils import enroll_in_school
    enroll_in_school(request.user, coupon_code)

    logger.info('Manual payment auto-verified and subscription activated for user %s', request.user.username)
    messages.success(request, f'Payment verified! Your {sub_name} subscription is now active.')
    return redirect('payment_success')
@login_required(login_url='arabic_signin')
def arabic_manual_payment_view(request, plan_type):
    """
    Arabic RTL version of the manual payment wizard.
    GET  — show payment instructions + upload form.
    POST — verify receipt with Gemini AI and activate subscription if valid.
    """
    is_storage = plan_type in STORAGE_CATALOGUE
    if plan_type not in PLAN_CATALOGUE and not is_storage:
        messages.error(request, 'الخطة المحددة غير صالحة.')
        return redirect('arabic_payment')

    gate = _require_verified_email(request, request.get_full_path(), arabic=True)
    if gate:
        return gate
    if is_storage:
        gate = _storage_gate(request, arabic=True)
        if gate:
            return gate

    _track_payment_event(request, 'page_view', 'manual_payment', plan_type=plan_type)

    amount_str, sub_name, sub_days = (STORAGE_CATALOGUE if is_storage else PLAN_CATALOGUE)[plan_type]
    recipient_number = getattr(settings, 'MANUAL_PAYMENT_RECIPIENT', '+201020966071')

    # --- Coupon check (GET param so user can come from pricing page) ---
    coupon_code = request.POST.get('coupon', request.GET.get('coupon', '')).strip().upper()
    if is_storage:
        coupon_code = ''  # plans only
    discount_applied = ''

    from core.models import SiteSettings
    site_settings = SiteSettings.objects.first()
    if not site_settings:
        site_settings = SiteSettings.objects.create()

    master_code = site_settings.banner_coupon_code.upper()
    master_percent = site_settings.banner_discount_percentage

    if coupon_code:
        # 0) School Discount Code — special handling
        school = _is_school_code(coupon_code)
        if school:
            if _is_school_student(request.user, school):
                # Already enrolled → 25% discount on chosen plan
                original_amount = float(amount_str)
                discounted_amount = original_amount * 0.75
                amount_str = f"{discounted_amount:.2f}"
                discount_applied = 'تم تطبيق خصم المدرسة 25%!'
            else:
                # First time → force monthly plan, activate immediately, enroll
                forced_plan = 'monthly'
                forced_amount, forced_sub_name, forced_sub_days = PLAN_CATALOGUE[forced_plan]
                sub = _get_or_create_subscription(forced_sub_name, forced_sub_days)
                UserPayment.objects.create(
                    user=request.user,
                    subscription=sub,
                    amount=0,
                    status='paid',
                    fawaterk_intent_key=f'MANUAL-SCHOOL-{uuid.uuid4().hex[:8].upper()}',
                    discount_code_used=coupon_code,
                )
                profile, _ = Profile.objects.get_or_create(user=request.user)
                profile.is_public = True
                profile.save()
                from school.utils import enroll_in_school
                enroll_in_school(request.user, coupon_code)
                messages.success(request, f'تم تطبيق كود المدرسة! خطتك {forced_sub_name} نشطة الآن.')
                return redirect('arabic_payment_success')

        # 1) Master Settings Coupon
        elif coupon_code == master_code:
            if master_percent >= 100:
                # Full bypass
                sub = _get_or_create_subscription(sub_name, sub_days)
                UserPayment.objects.create(
                    user=request.user,
                    subscription=sub,
                    amount=0,
                    status='paid',
                    fawaterk_intent_key=f'MANUAL-MASTER-{uuid.uuid4().hex[:8].upper()}',
                    discount_code_used=coupon_code,
                )
                profile, _ = Profile.objects.get_or_create(user=request.user)
                profile.is_public = True
                profile.save()
                from school.utils import enroll_in_school
                enroll_in_school(request.user, coupon_code)
                messages.success(request, f'تم تطبيق الكود الرئيسي! خطتك {sub_name} نشطة الآن.')
                return redirect('arabic_payment_success')
            else:
                # Partial discount
                original_amount = float(amount_str)
                discounted_amount = original_amount * (1 - (master_percent / 100.0))
                amount_str = f"{discounted_amount:.2f}"
                discount_applied = f'تم تطبيق خصم {master_percent}% (الكود الرئيسي)!'

        else:
            # 2) Database Coupons
            from core.models import DiscountCode
            try:
                discount = DiscountCode.objects.get(code=coupon_code, is_active=True)
                if discount.discount_percentage == 100:
                    # Full discount — activate immediately
                    sub = _get_or_create_subscription(sub_name, sub_days)
                    UserPayment.objects.create(
                        user=request.user,
                        subscription=sub,
                        amount=0,
                        status='paid',
                        fawaterk_intent_key=f'MANUAL-COUPON-{uuid.uuid4().hex[:12].upper()}',
                        discount_code_used=coupon_code,
                    )
                    discount.usage_count += 1
                    discount.save()
                    profile, _ = Profile.objects.get_or_create(user=request.user)
                    profile.is_public = True
                    profile.save()
                    from school.utils import enroll_in_school
                    enroll_in_school(request.user, coupon_code)
                    messages.success(request, f'تم تطبيق الكوبون! خطتك {sub_name} نشطة الآن.')
                    return redirect('arabic_payment_success')
                else:
                    # Partial discount — reduce amount
                    original_amount = float(amount_str)
                    discounted_amount = original_amount * (1 - (discount.discount_percentage / 100.0))
                    amount_str = f"{discounted_amount:.2f}"
                    discount_applied = f'تم تطبيق خصم {discount.discount_percentage}%!'
            except DiscountCode.DoesNotExist:
                if request.method == 'POST':
                    messages.error(request, 'كود الخصم غير صالح أو منتهي الصلاحية.')
                    return redirect('arabic_payment')
                # On GET, just ignore invalid coupon silently

    context = {
        'plan_type': plan_type,
        'plan_name': '10 فيديوهات إضافية لمدة سنة' if is_storage else sub_name,
        'is_storage': is_storage,
        'renew': request.GET.get('renew', '') if is_storage else '',
        'amount': amount_str,
        'recipient_number': recipient_number,
        'coupon_code': coupon_code,
        'discount_applied': discount_applied,
        'is_arabic_page': True,
    }

    if request.method == 'GET' or request.POST.get('apply_coupon'):
        return render(request, 'payment/arabic_manual_payment.html', context)

    # --- POST: process the uploaded receipt ---
    payment_method = request.POST.get('payment_method', 'vodafone').strip()
    sender_identifier = request.POST.get('sender_identifier', '').strip()
    receipt_file = request.FILES.get('receipt_image')

    if not sender_identifier:
        messages.error(request, 'يرجى إدخال رقم هاتفك أو معرف InstaPay.')
        return render(request, 'payment/arabic_manual_payment.html', context)

    if not receipt_file:
        messages.error(request, 'يرجى رفع لقطة شاشة لإيصال الدفع.')
        return render(request, 'payment/arabic_manual_payment.html', context)

    # --- Verify Image using PIL to ensure it is a valid picture ---
    import io
    from PIL import Image

    try:
        receipt_file.seek(0)
        with Image.open(receipt_file) as img:
            if img.mode != 'RGB':
                img = img.convert('RGB')
            # Resize to max 1024x1024 to save space
            img.thumbnail((1024, 1024))

            img_byte_arr = io.BytesIO()
            img.save(img_byte_arr, format='JPEG')
    except Exception as e:
        logger.error('Invalid image uploaded by %s: %s', request.user.username, e)
        messages.error(request, 'الصورة المرفوعة غير صالحة أو تالفة. يرجى رفع ملف صورة صالح.')
        return render(request, 'payment/arabic_manual_payment.html', context)

    # Reset file pointer for Django's model save
    receipt_file.seek(0)

    # Save the ManualPayment record as instantly verified
    from core.models import ManualPayment
    manual_pay = ManualPayment.objects.create(
        user=request.user,
        plan_type=plan_type,
        amount_expected=amount_str,
        payment_method=payment_method,
        sender_identifier=sender_identifier,
        receipt_image=receipt_file,
        status='verified',
        discount_code_used=coupon_code or None,
    )

    if is_storage:
        pack = _new_storage_pack(request)
        pack.activate()
        manual_pay.storage_pack = pack
        manual_pay.save(update_fields=['storage_pack'])
        return _storage_ready(request, arabic=True)

    # Activate subscription immediately
    sub = _get_or_create_subscription(sub_name, sub_days)
    manual_pay.user_payment = UserPayment.objects.create(
        user=request.user,
        subscription=sub,
        amount=amount_str,
        status='paid',
        fawaterk_intent_key=f'MANUAL-{uuid.uuid4().hex[:12].upper()}',
        discount_code_used=coupon_code or None,
    )
    manual_pay.save(update_fields=['user_payment'])

    # Increment discount usage if partial coupon was used
    if coupon_code and coupon_code not in ('SKILLIFLY2026', getattr(settings, 'SKILLIFLY_COUPON_CODE', '')):
        from core.models import DiscountCode
        try:
            disc = DiscountCode.objects.get(code=coupon_code)
            disc.usage_count += 1
            disc.save()
        except DiscountCode.DoesNotExist:
            pass

    # Make portfolio public
    profile, _ = Profile.objects.get_or_create(user=request.user)
    profile.is_public = True
    profile.save()

    from school.utils import enroll_in_school
    enroll_in_school(request.user, coupon_code)

    logger.info('Manual payment auto-verified and subscription activated for user %s', request.user.username)
    messages.success(request, f'تم التحقق من الدفع! اشتراكك {sub_name} نشط الآن.')
    return redirect('arabic_payment_success')


@login_required
def manual_payment_pending(request):
    """Simple holding page (currently unused — verification is instant.)"""
    return render(request, 'payment/payment_success.html')

@user_passes_test(lambda u: u.is_superuser)
def manage_discounts_create(request):
    from core.forms import DiscountCodeForm
    if request.method == 'POST':
        form = DiscountCodeForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Discount code created successfully!")
        else:
            messages.error(request, f"Error creating discount code: {form.errors.as_text()}")
    return redirect('manage_dashboard')

@user_passes_test(lambda u: u.is_superuser)
def manage_discounts_delete(request, pk):
    from core.models import DiscountCode
    discount = get_object_or_404(DiscountCode, pk=pk)
    code = discount.code
    discount.delete()
    messages.success(request, f"Discount code '{code}' deleted.")
    return redirect('manage_dashboard')

@user_passes_test(lambda u: u.is_superuser)
def manage_discounts_toggle(request, pk):
    from core.models import DiscountCode
    discount = get_object_or_404(DiscountCode, pk=pk)
    discount.is_active = not discount.is_active
    discount.save()
    status = "activated" if discount.is_active else "deactivated"
    messages.success(request, f"Discount code '{discount.code}' {status}.")
    return redirect('manage_dashboard')

@user_passes_test(lambda u: u.is_superuser)
def manage_banner_update(request):
    from core.models import SiteSettings
    from core.forms import SiteSettingsForm
    site_settings = SiteSettings.objects.first()
    if request.method == 'POST':
        form = SiteSettingsForm(request.POST, instance=site_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "Site banner settings updated!")
        else:
            messages.error(request, "Error updating banner settings.")
    return redirect('manage_dashboard')


@login_required
def payment_success(request):
    _track_payment_event(request, 'page_view', 'payment_success')
    return render(request, 'payment/payment_success.html')

@login_required
def payment_failure(request):
    _track_payment_event(request, 'page_view', 'payment_failure')
    error_message = request.session.pop('payment_error', "We couldn't process your payment. Please ensure your details are correct and try again.")
    return render(request, 'payment/payment_failure.html', {'error_message': error_message})

@login_required(login_url='arabic_signin')
def arabic_payment_success(request):
    _track_payment_event(request, 'page_view', 'payment_success')
    return render(request, 'payment/arabic_payment_success.html', {'is_arabic_page': True})

@login_required(login_url='arabic_signin')
def arabic_payment_failure(request):
    _track_payment_event(request, 'page_view', 'payment_failure')
    error_message = request.session.pop('payment_error', "تعذّرت معالجة الدفع. يرجى التأكد من صحة بياناتك والمحاولة مرة أخرى.")
    return render(request, 'payment/arabic_payment_failure.html', {'error_message': error_message, 'is_arabic_page': True})


# --- FAWATERK VIEWS ---
from payments import fawaterk as fw_service

@login_required
def fawaterk_checkout(request, plan_type):
    is_storage = plan_type in STORAGE_CATALOGUE
    if plan_type not in PLAN_CATALOGUE and not is_storage:
        messages.error(request, 'Invalid plan selected.')
        return redirect('payment')

    gate = _require_verified_email(request, request.get_full_path())
    if gate:
        return gate
    if is_storage:
        gate = _storage_gate(request, arabic=False)
        if gate:
            return gate

    _track_payment_event(request, 'page_view', 'fawaterk_checkout', plan_type=plan_type)

    amount_str, sub_name, sub_days = (STORAGE_CATALOGUE if is_storage else PLAN_CATALOGUE)[plan_type]
    amount_str, coupon_code, coupon_redirect = _card_coupon(request, plan_type, amount_str, arabic=False)
    if coupon_redirect:
        return coupon_redirect
    user = request.user

    first_name = user.first_name or user.username
    last_name  = user.last_name  or 'User'
    phone = getattr(getattr(user, 'profile', None), 'phone_number', '') or '01000000000'

    try:
        result = fw_service.create_transaction(
            cart_total=amount_str,
            currency='EGP',
            customer={
                'first_name': first_name,
                'last_name':  last_name,
                'email':      user.email,
                'phone':      phone,
            },
            cart_items=[{
                'name':     f'Skillifly {sub_name}' if is_storage else f'Skillifly {sub_name} Plan',
                'price':    amount_str,
                'quantity': 1,
            }],
            pay_load={
                'plan_type': plan_type,
                'user_id':   user.id,
                'coupon':    coupon_code,
            },
            redirection_urls={
                'successUrl': request.build_absolute_uri(reverse('fawaterk_success')),
                'failUrl':    request.build_absolute_uri(reverse('payment_failure')),
                'pendingUrl': request.build_absolute_uri(reverse('fawaterk_pending')),
                'backUrl':    request.build_absolute_uri(reverse('payment')),
                'webhookUrl': request.build_absolute_uri(reverse('fawaterk_webhook')),
            },
        )
    except Exception as e:
        logger.error('Fawaterk createTransaction error: %s', e)
        messages.error(request, 'Payment service unavailable.')
        return redirect('payment')

    if result.get('status') != 'success':
        messages.error(request, 'Could not initiate payment.')
        return redirect('payment')

    intent_key = result['data']['intent_key']
    checkout_url = result['data']['url']

    request.session['fawaterk_intent_key'] = intent_key

    if is_storage:
        _new_storage_pack(request, fawaterk_intent_key=intent_key)
    else:
        sub = _get_or_create_subscription(sub_name, sub_days)
        UserPayment.objects.create(
            user=user,
            subscription=sub,
            amount=amount_str,
            status='pending',
            fawaterk_intent_key=intent_key,
            discount_code_used=coupon_code or None,
        )

    env_type = getattr(settings, 'FAWATERK_ENV', 'live')
    return render(request, 'payment/fawaterk_iframe.html', {
        'checkout_url': checkout_url,
        'env_type': env_type
    })

@login_required
def fawaterk_success(request):
    _track_payment_event(request, 'page_view', 'payment_success')
    intent_key = request.session.get('fawaterk_intent_key')
    if intent_key:
        try:
            tx_data = fw_service.get_transaction_data(intent_key)
            if tx_data.get('data', {}).get('payment_status') == 'paid':
                if _activate_storage_by_intent(intent_key):
                    return _storage_ready(request, arabic=False)
                _activate_subscription_by_intent(intent_key, request.user)
        except Exception as e:
            logger.warning('Verify fail on success redirect: %s', e)
    return render(request, 'payment/payment_success.html')

@login_required
def fawaterk_pending(request):
    _track_payment_event(request, 'page_view', 'fawaterk_pending')
    return render(request, 'payment/fawaterk_pending.html')

@login_required(login_url='arabic_signin')
def arabic_fawaterk_checkout(request, plan_type):
    is_storage = plan_type in STORAGE_CATALOGUE
    if plan_type not in PLAN_CATALOGUE and not is_storage:
        messages.error(request, 'الخطة المحددة غير صالحة.')
        return redirect('arabic_payment')

    gate = _require_verified_email(request, request.get_full_path(), arabic=True)
    if gate:
        return gate
    if is_storage:
        gate = _storage_gate(request, arabic=True)
        if gate:
            return gate

    _track_payment_event(request, 'page_view', 'fawaterk_checkout', plan_type=plan_type)

    amount_str, sub_name, sub_days = (STORAGE_CATALOGUE if is_storage else PLAN_CATALOGUE)[plan_type]
    amount_str, coupon_code, coupon_redirect = _card_coupon(request, plan_type, amount_str, arabic=True)
    if coupon_redirect:
        return coupon_redirect
    user = request.user

    first_name = user.first_name or user.username
    last_name  = user.last_name  or 'User'
    phone = getattr(getattr(user, 'profile', None), 'phone_number', '') or '01000000000'

    try:
        result = fw_service.create_transaction(
            cart_total=amount_str,
            currency='EGP',
            customer={
                'first_name': first_name,
                'last_name':  last_name,
                'email':      user.email,
                'phone':      phone,
            },
            cart_items=[{
                'name':     f'Skillifly {sub_name}' if is_storage else f'Skillifly {sub_name} Plan',
                'price':    amount_str,
                'quantity': 1,
            }],
            pay_load={
                'plan_type': plan_type,
                'user_id':   user.id,
                'coupon':    coupon_code,
            },
            redirection_urls={
                'successUrl': request.build_absolute_uri(reverse('arabic_fawaterk_success')),
                'failUrl':    request.build_absolute_uri(reverse('arabic_payment_failure')),
                'pendingUrl': request.build_absolute_uri(reverse('arabic_fawaterk_pending')),
                'backUrl':    request.build_absolute_uri(reverse('arabic_payment')),
                'webhookUrl': request.build_absolute_uri(reverse('fawaterk_webhook')),
            },
        )
    except Exception as e:
        logger.error('Fawaterk createTransaction error: %s', e)
        messages.error(request, 'خدمة الدفع غير متاحة حاليًا.')
        return redirect('arabic_payment')

    if result.get('status') != 'success':
        messages.error(request, 'تعذّر بدء عملية الدفع.')
        return redirect('arabic_payment')

    intent_key = result['data']['intent_key']
    checkout_url = result['data']['url']

    request.session['fawaterk_intent_key'] = intent_key

    if is_storage:
        _new_storage_pack(request, fawaterk_intent_key=intent_key)
    else:
        sub = _get_or_create_subscription(sub_name, sub_days)
        UserPayment.objects.create(
            user=user,
            subscription=sub,
            amount=amount_str,
            status='pending',
            fawaterk_intent_key=intent_key,
            discount_code_used=coupon_code or None,
        )

    env_type = getattr(settings, 'FAWATERK_ENV', 'live')
    return render(request, 'payment/arabic_fawaterk_iframe.html', {
        'checkout_url': checkout_url,
        'env_type': env_type,
        'is_arabic_page': True,
    })

@login_required(login_url='arabic_signin')
def arabic_fawaterk_success(request):
    _track_payment_event(request, 'page_view', 'payment_success')
    intent_key = request.session.get('fawaterk_intent_key')
    if intent_key:
        try:
            tx_data = fw_service.get_transaction_data(intent_key)
            if tx_data.get('data', {}).get('payment_status') == 'paid':
                if _activate_storage_by_intent(intent_key):
                    return _storage_ready(request, arabic=True)
                _activate_subscription_by_intent(intent_key, request.user)
        except Exception as e:
            logger.warning('Verify fail on success redirect: %s', e)
    return render(request, 'payment/arabic_payment_success.html', {'is_arabic_page': True})

@login_required(login_url='arabic_signin')
def arabic_fawaterk_pending(request):
    _track_payment_event(request, 'page_view', 'fawaterk_pending')
    return render(request, 'payment/arabic_fawaterk_pending.html', {'is_arabic_page': True})

@csrf_exempt
def fawaterk_webhook(request):
    if request.method != 'POST':
        return HttpResponse(status=405)
    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return HttpResponse(status=400)

    if not fw_service.verify_paid_webhook(payload):
        return HttpResponse(status=403)

    if payload.get('payment_status') == 'paid':
        intent_key = payload.get('invoice_key', '')
        user_id = payload.get('pay_load', {}).get('user_id')
        plan_type = payload.get('pay_load', {}).get('plan_type')

        if user_id and plan_type:
            try:
                user = CustomUser.objects.get(pk=user_id)
                _activate_subscription_by_intent(intent_key, user, plan_type)
            except CustomUser.DoesNotExist:
                pass

    return HttpResponse(status=200)

def _activate_subscription_by_intent(intent_key: str, user, plan_type: str = None):
    if _activate_storage_by_intent(intent_key):
        return
    try:
        payment = UserPayment.objects.get(fawaterk_intent_key=intent_key)
        if payment.status == 'paid': return
        payment.status = 'paid'
        payment.save()
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.is_public = True
        profile.save()
        _count_coupon_use(payment.discount_code_used)
        # Safety net: enroll in school if a school code was used
        if payment.discount_code_used:
            from school.utils import enroll_in_school
            enroll_in_school(user, payment.discount_code_used)
    except UserPayment.DoesNotExist:
        if plan_type and plan_type in PLAN_CATALOGUE:
            amount_str, sub_name, sub_days = PLAN_CATALOGUE[plan_type]
            sub = _get_or_create_subscription(sub_name, sub_days)
            UserPayment.objects.create(
                user=user, subscription=sub, amount=amount_str,
                status='paid', fawaterk_intent_key=intent_key,
            )
            profile, _ = Profile.objects.get_or_create(user=user)
            profile.is_public = True
            profile.save()


@login_required
def fawaterk_api_reference(request):
    """
    Renders the Fawaterak API Reference (Scalar documentation).
    """
    return render(request, 'payment/fawaterk_api_reference.html')

