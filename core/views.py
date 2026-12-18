import logging
import os
import json
import re
from urllib.parse import quote, urlencode, urlsplit
from decimal import Decimal
from django.conf import settings
from datetime import date
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum, Count, Avg, Q, F
from datetime import timedelta
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.template import TemplateDoesNotExist
from django.template.loader import get_template
from django.http import JsonResponse, HttpResponseForbidden
from django.views.decorators.http import require_GET, require_POST
from .models import Theme, Category, Profile, PersonalInfo, Experience, Education, Skill, Project, Link, CustomUser, UserAccount, UserPayment, Review, ClientReview, Showcase, SEOSettings, ManualPayment, Creator, ProjectCategory, EmailOTP, School, SchoolStudent, SchoolVideoRating, SchoolVideoComment, SchoolStudentRating, SiteSettings, Video, FreeEdit, ActivationEvent, ClientService
from .forms import RegisterForm, LoginForm, ReviewForm, ClientReviewForm, ReviewAvatarForm, SEOSettingsForm, ClientRegisterForm, SchoolAdminRegisterForm, ChooseSchoolForm
import random
from django.core.mail import send_mail
from django.template.loader import render_to_string

logger = logging.getLogger('core')


def _next_url(request, fallback):
    """
    Resolve the `next` value used for redirects after login/signup into a real
    path (starting with `/`). A bare URL *name* like 'arabic_dashboard' is fine
    for Django's redirect() (it reverses names), but Google OAuth stashes this
    value and later issues a *relative* redirect against the callback URL, so
    the browser would resolve it to /accounts/google/login/callback/arabic_dashboard
    and hit a 404.
    """
    raw = request.GET.get('next') or request.POST.get('next') or ''
    if not raw:
        raw = fallback
    if raw.startswith('/'):
        return raw
    try:
        return reverse(raw)
    except Exception:
        return raw


def csrf_failure_view(request, reason=""):
    """
    Custom CSRF failure handler.

    A stale token (e.g. a page left open in the back-forward cache while a
    login elsewhere rotated the token) currently shows a dead-end 403. Instead,
    redirect the user back to the very form they submitted so it reloads with a
    fresh token and they can just hit submit again. Real CSRF attacks are still
    rejected — the POST never reaches a view.
    """
    try:
        messages.warning(request, 'Your session was refreshed — please submit the form again.')
    except Exception:
        pass
    return redirect(request.get_full_path())






@login_required
def seo_settings_view(request):
    """View to manage SEO Meta Tags"""
    # Pro Check
    payment = UserPayment.objects.filter(user=request.user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active
    
    if not has_active_payment:
        messages.warning(request, "SEO Meta Tag Control is a Pro feature. Upgrade your plan to access it.")
        return redirect('payment')

    seo_settings, created = SEOSettings.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        form = SEOSettingsForm(request.POST, request.FILES, instance=seo_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "SEO settings updated successfully!")
            return redirect('seo_settings')
    else:
        form = SEOSettingsForm(instance=seo_settings)

    context = {
        'form': form,
        'seo_settings': seo_settings,
        'portfolio_url': request.build_absolute_uri(f'/{request.user.username}/'),
    }
    return render(request, 'dashboard/seo_settings.html', context)


@login_required(login_url='arabic_signin')
def arabic_seo_settings_view(request):
    """Arabic version of the SEO Meta Tag settings page."""
    payment = UserPayment.objects.filter(user=request.user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active

    if not has_active_payment:
        messages.warning(request, "التحكم في وسوم SEO ميزة احترافية. قم بترقية اشتراكك للوصول إليها.")
        return redirect('arabic_payment')

    seo_settings, created = SEOSettings.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        form = SEOSettingsForm(request.POST, request.FILES, instance=seo_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "تم تحديث إعدادات SEO بنجاح!")
            return redirect('arabic_seo_settings')
    else:
        form = SEOSettingsForm(instance=seo_settings)

    # Arabic placeholders
    form.fields['meta_title'].widget.attrs.update({'placeholder': 'مثال: أحمد محمد | مونتير فيديو محترف'})
    form.fields['meta_description'].widget.attrs.update({'placeholder': 'وصف موجز لملفك المهني...'})
    form.fields['meta_keywords'].widget.attrs.update({'placeholder': 'مثال: مونتير فيديو، موشن جرافيك، فريلانسر'})
    form.fields['og_title'].widget.attrs.update({'placeholder': 'عنوان المشاركة على وسائل التواصل'})
    form.fields['og_description'].widget.attrs.update({'placeholder': 'وصف المشاركة على وسائل التواصل...'})
    form.fields['og_image'].widget.attrs.update({'class': 'sf-input', 'accept': 'image/*'})

    context = {
        'form': form,
        'seo_settings': seo_settings,
        'portfolio_url': request.build_absolute_uri(f'/{request.user.username}/'),
        'is_arabic_page': True,
    }
    return render(request, 'dashboard/arabic_seo_settings.html', context)

@login_required
def custom_domain_view(request):
    """View to manage Custom Domains"""
    # Pro Check
    payment = UserPayment.objects.filter(user=request.user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active
    
    if not has_active_payment:
        messages.warning(request, "Custom Domains are a Pro feature. Upgrade your plan to access them.")
        return redirect('payment')

    from .models import CustomDomain
    from .forms import CustomDomainForm
    import socket

    custom_domain, created = CustomDomain.objects.get_or_create(user=request.user, defaults={'domain': ''})
    
    # The actual IP of the Skillifly VPS
    server_ip = '156.67.217.227'

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'verify':
            if not custom_domain.domain:
                messages.error(request, "Please set a domain first.")
            else:
                try:
                    # Check if domain resolves to our server IP (A record)
                    # or to skillifly.cloud (CNAME record)
                    resolved_ip = socket.gethostbyname(custom_domain.domain)
                    skillifly_ip = socket.gethostbyname('skillifly.cloud')
                    
                    if resolved_ip == server_ip or resolved_ip == skillifly_ip:
                        custom_domain.is_active = True
                        custom_domain.dns_verified_at = timezone.now()
                        custom_domain.save()
                        
                        # Trigger SSL provisioning in production
                        if not settings.DEBUG:
                            import subprocess
                            try:
                                subprocess.Popen(
                                    ['sudo', 'python', 'manage.py', 'provision_ssl', custom_domain.domain],
                                    cwd=settings.BASE_DIR,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                )
                                logger.info('SSL provisioning triggered for %s', custom_domain.domain)
                            except Exception as e:
                                logger.warning('Could not trigger SSL provisioning for %s: %s', custom_domain.domain, e)
                        
                        messages.success(request, f"DNS Verified! Your portfolio is now live at {custom_domain.domain}. SSL certificate is being provisioned automatically.")
                    else:
                        messages.warning(request, f"DNS check failed. {custom_domain.domain} currently points to {resolved_ip}, but it should point to {server_ip}. Please update your DNS records.")
                except socket.gaierror:
                    messages.error(request, f"Could not resolve {custom_domain.domain}. Please check your DNS settings and try again in a few minutes.")
            return redirect('custom_domain')

        form = CustomDomainForm(request.POST, instance=custom_domain)
        if form.is_valid():
            domain_obj = form.save()
            # Reset verification status on domain change
            domain_obj.is_active = False
            domain_obj.dns_verified_at = None
            domain_obj.save()
            messages.success(request, "Custom domain updated! Please follow the DNS setup instructions and click Verify.")
            return redirect('custom_domain')
    else:
        form = CustomDomainForm(instance=custom_domain)

    context = {
        'form': form,
        'custom_domain': custom_domain,
        'server_ip': server_ip,
    }
    return render(request, 'dashboard/custom_domain.html', context)

@login_required(login_url='arabic_signin')
def arabic_custom_domain_view(request):
    """View to manage Custom Domains (Arabic RTL version)"""
    # Pro Check
    payment = UserPayment.objects.filter(user=request.user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active

    if not has_active_payment:
        messages.warning(request, "النطاقات المخصصة من مزايا خطة Pro. قم بترقية خطتك للوصول إليها.")
        return redirect('arabic_payment')

    from .models import CustomDomain
    from .forms import CustomDomainForm
    import socket

    custom_domain, created = CustomDomain.objects.get_or_create(user=request.user, defaults={'domain': ''})

    # The actual IP of the Skillifly VPS
    server_ip = '156.67.217.227'

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'verify':
            if not custom_domain.domain:
                messages.error(request, "يرجى إدخال النطاق أولاً.")
            else:
                try:
                    # Check if domain resolves to our server IP (A record)
                    # or to skillifly.cloud (CNAME record)
                    resolved_ip = socket.gethostbyname(custom_domain.domain)
                    skillifly_ip = socket.gethostbyname('skillifly.cloud')

                    if resolved_ip == server_ip or resolved_ip == skillifly_ip:
                        custom_domain.is_active = True
                        custom_domain.dns_verified_at = timezone.now()
                        custom_domain.save()

                        # Trigger SSL provisioning in production
                        if not settings.DEBUG:
                            import subprocess
                            try:
                                subprocess.Popen(
                                    ['sudo', 'python', 'manage.py', 'provision_ssl', custom_domain.domain],
                                    cwd=settings.BASE_DIR,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                )
                                logger.info('SSL provisioning triggered for %s', custom_domain.domain)
                            except Exception as e:
                                logger.warning('Could not trigger SSL provisioning for %s: %s', custom_domain.domain, e)

                        messages.success(request, f"تم التحقق من DNS بنجاح! ملفك المهني يعمل الآن على {custom_domain.domain}. يتم توفير شهادة SSL تلقائيًا.")
                    else:
                        messages.warning(request, f"فشل فحص DNS. النطاق {custom_domain.domain} يشير حاليًا إلى {resolved_ip}، لكن يجب أن يشير إلى {server_ip}. يرجى تحديث سجلات DNS لديك.")
                except socket.gaierror:
                    messages.error(request, f"تعذّر الوصول إلى {custom_domain.domain}. يرجى التحقق من إعدادات DNS والمحاولة مرة أخرى بعد بضع دقائق.")
            return redirect('arabic_custom_domain')

        form = CustomDomainForm(request.POST, instance=custom_domain)
        if form.is_valid():
            domain_obj = form.save()
            # Reset verification status on domain change
            domain_obj.is_active = False
            domain_obj.dns_verified_at = None
            domain_obj.save()
            messages.success(request, "تم تحديث النطاق المخصص! يرجى اتباع إرشادات إعداد DNS ثم النقر على «تحقق من DNS الآن».")
            return redirect('arabic_custom_domain')
    else:
        form = CustomDomainForm(instance=custom_domain)

    form.fields['domain'].widget.attrs.update({'placeholder': 'مثال: portfolio.yourname.com', 'dir': 'ltr'})

    context = {
        'form': form,
        'custom_domain': custom_domain,
        'server_ip': server_ip,
        'is_arabic_page': True,
    }
    return render(request, 'dashboard/arabic_custom_domain.html', context)


@login_required
def customize_theme_view(request):
    """Render the Customize Your Theme page with section-rename, project-order, and experience-order options."""
    from core.theme_colors import background_state
    profile = getattr(request.user, 'profile', None)
    return render(request, 'dashboard/customize_theme.html', {
        'background_state': background_state(profile),
    })


@login_required
def customize_section_names_view(request):
    """Render the section-names editor for a logged-in user's portfolio."""
    from core.section_order import (
        get_section_meta,
        normalize_category,
        profile_saved_names,
        profile_theme_slug,
    )
    profile = getattr(request.user, 'profile', None)
    category = (normalize_category(profile.theme.category.name)
                if profile and profile.theme and profile.theme.category else None)
    theme = profile_theme_slug(profile) if profile else None
    saved = profile_saved_names(profile, category)

    section_rows = []
    for row in get_section_meta(category, theme):
        custom = saved.get(row['key'], {})
        section_rows.append({
            'key': row['key'],
            'icon': row['icon'],
            'label': row['label'],
            'label_ar': row['label_ar'],
            'value': custom.get('label', ''),
            'value_ar': custom.get('label_ar', ''),
        })

    return render(request, 'dashboard/customize_section_names.html', {
        'section_rows': section_rows,
        'section_count': len(section_rows),
    })


@login_required(login_url='arabic_signin')
def arabic_customize_section_names_view(request):
    """Arabic twin of the section-names editor."""
    from core.section_order import (
        get_section_meta,
        normalize_category,
        profile_saved_names,
        profile_theme_slug,
    )
    profile = getattr(request.user, 'profile', None)
    category = (normalize_category(profile.theme.category.name)
                if profile and profile.theme and profile.theme.category else None)
    theme = profile_theme_slug(profile) if profile else None
    saved = profile_saved_names(profile, category)

    section_rows = []
    for row in get_section_meta(category, theme):
        custom = saved.get(row['key'], {})
        section_rows.append({
            'key': row['key'],
            'icon': row['icon'],
            'label': row['label'],
            'label_ar': row['label_ar'],
            'value': custom.get('label', ''),
            'value_ar': custom.get('label_ar', ''),
        })

    return render(request, 'dashboard/arabic_customize_section_names.html', {
        'section_rows': section_rows,
        'is_arabic_page': True,
    })


@login_required(login_url='arabic_signin')
def arabic_customize_theme_view(request):
    """Arabic twin of the Customize Your Theme page."""
    from core.theme_colors import background_state
    profile = getattr(request.user, 'profile', None)
    return render(request, 'dashboard/arabic_customize_theme.html', {
        'is_arabic_page': True,
        'background_state': background_state(profile),
    })


def _theme_background_context(request):
    """Shared context for the colour editor (EN + AR twins)."""
    from core.theme_colors import (
        accent_presets_for,
        background_state,
        presets_for,
    )
    profile, _ = Profile.objects.get_or_create(user=request.user)
    state = background_state(profile)
    return {
        'background_state': state,
        'background_supported': state['supported'],
        # Theme-aware grid: the theme's own default leads, then the neutral
        # tones. Falls back to the shared list so the locked panel can still
        # show a sample grid for an unsupported theme.
        'background_presets': state['presets'] or presets_for(),
        'background_current': state['current'],
        'background_default': state['default'],
        'background_is_custom': state['custom'],
        # Drives the live preview so the mock-up wears the user's own accent.
        'background_accent': state['accent_palette']['accent'],
        'background_accent_2': state['accent_palette']['partner'],
        'background_gradient': state['gradient'],
        # Accent control. Hidden entirely for the neo-brutalist themes, whose
        # accent is their hard ink and already follows the background — there
        # is nothing to let the user pick.
        'accent_supported': state['accent_supported'],
        'accent_presets': state['accent_presets'] or accent_presets_for(),
        'accent_current': state['accent'],
        'accent_default': state['accent_default'],
        'accent_is_custom': state['accent_custom'],
        'accent_palette': state['accent_palette'],
        # Only worth linking when the portfolio is actually reachable.
        'portfolio_url': '/{}/'.format(request.user.username) if profile.is_public else '',
    }


@login_required
def customize_theme_background_view(request):
    """Let a logged-in user recolour the background and accent of a theme.

    Every theme in ``core.theme_colors.THEME_BACKGROUND_SPECS`` exposes the
    editor. Any other theme lands on the page with an explanation and a link to
    the theme gallery rather than a 403, so the option stays discoverable.
    """
    return render(request, 'dashboard/customize_background.html',
                  _theme_background_context(request))


@login_required(login_url='arabic_signin')
def arabic_customize_theme_background_view(request):
    """Arabic twin of the colour editor."""
    context = _theme_background_context(request)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_customize_background.html', context)


@login_required
@require_POST
def customize_theme_background_save(request):
    """AJAX save/reset of a logged-in user's own portfolio colours.

    Accepts ``background`` and/or ``accent`` (hex colours), or ``reset=1`` to
    drop both back to the theme's shipped values. Either key may be sent on its
    own — the editor posts whichever control the user touched, and the other
    colour must survive untouched.

    The theme gate is re-checked here so a crafted POST cannot colour a theme
    that does not ship the override block, and each value is sanitized before
    it is stored.

    Picking a theme's *own* shipped colour counts as a reset rather than a
    customisation — see core.theme_colors.normalize_theme_settings for why —
    so the response mirrors a ``reset=1`` post and the editor stays truthful.
    """
    from core.theme_colors import (
        apply_accent_selection,
        apply_background_selection,
        background_state,
        derive_accent_palette,
        derive_palette,
        normalize_hex_color,
    )

    profile, _ = Profile.objects.get_or_create(user=request.user)
    state = background_state(profile)
    category, theme_name = state['category'], state['theme_name']

    if not state['supported']:
        return JsonResponse(
            {'success': False, 'error': 'These colours are not available for this theme.'},
            status=400,
        )

    if request.POST.get('reset') == '1':
        profile.theme_settings = {}
        profile.save(update_fields=['theme_settings'])
        return JsonResponse({
            'success': True,
            'reset': True,
            'background': state['default'],
            'accent': state['accent_default'],
            'palette': derive_palette(state['default']),
            'accent_palette': derive_accent_palette(
                state['accent_default'], state['default'], adjust=False,
            ),
        })

    raw_background = request.POST.get('background')
    raw_accent = request.POST.get('accent')
    if raw_background is None and raw_accent is None:
        return JsonResponse(
            {'success': False, 'error': 'Pick a colour like #0A0E27.'},
            status=400,
        )
    if raw_background is not None and not normalize_hex_color(raw_background):
        return JsonResponse(
            {'success': False, 'error': 'Pick a background colour like #0A0E27.'},
            status=400,
        )
    if raw_accent is not None and not normalize_hex_color(raw_accent):
        return JsonResponse(
            {'success': False, 'error': 'Pick an accent colour like #10B981.'},
            status=400,
        )
    # The neo-brutalist themes have no accent of their own; refuse rather than
    # silently drop it, so the editor can never show a saved accent that the
    # page will not render.
    if raw_accent is not None and not state['accent_supported']:
        return JsonResponse(
            {'success': False, 'error': 'This theme has no accent colour to change.'},
            status=400,
        )

    settings = {}
    reset = False
    if raw_background is not None:
        settings, colour, bg_reset = apply_background_selection(
            profile, {'background': raw_background}, category, theme_name,
        )
        reset = reset or bg_reset
    if raw_accent is not None:
        settings, colour, accent_reset = apply_accent_selection(
            profile, dict(settings, accent=raw_accent), category, theme_name,
        )
        reset = reset or accent_reset

    # Both handlers merge the other key through from the profile, so `settings`
    # is the full picture either way.
    profile.refresh_from_db()
    background = profile.theme_settings.get('background')
    accent = profile.theme_settings.get('accent')
    return JsonResponse({
        'success': True,
        'reset': reset or not profile.theme_settings,
        'background': background or state['default'],
        'accent': accent or state['accent_default'],
        'palette': derive_palette(background or state['default']),
        'accent_palette': derive_accent_palette(
            accent or state['accent_default'], background or state['default'],
            adjust=bool(profile.theme_settings),
        ),
    })


@login_required
def customize_experience_order_view(request):
    """Let a logged-in user reorder the experiences shown on their own portfolio.

    The page renders the user's experiences in the live display order
    (``order``, then date recency as tiebreak) and lets them drag cards or use
    arrow buttons before saving via :view:`customize_experience_order_save`.
    """
    experiences = (
        Experience.objects.filter(user=request.user)
        .order_by('order', '-start_date', '-id')
    )
    return render(request, 'dashboard/customize_experiences.html', {
        'experiences': experiences,
    })


@login_required(login_url='arabic_signin')
def arabic_customize_experience_order_view(request):
    """Arabic twin of the experience-order page."""
    experiences = (
        Experience.objects.filter(user=request.user)
        .order_by('order', '-start_date', '-id')
    )
    return render(request, 'dashboard/arabic_customize_experiences.html', {
        'experiences': experiences,
        'is_arabic_page': True,
    })


@login_required
@require_POST
def customize_experience_order_save(request):
    """AJAX save of a logged-in user's own experience order.

    Expects a JSON body: {"order": [exp_id, exp_id, ...]}. Every submitted id
    is validated to belong to the requesting user before the order is written,
    so a user can only ever reorder their own experiences.
    """
    import json as _json

    try:
        data = _json.loads(request.body)
    except (ValueError, AttributeError):
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

    ordered_ids = data.get('order', [])
    if not isinstance(ordered_ids, list):
        return JsonResponse({'success': False, 'error': 'Missing order list'}, status=400)

    user = request.user

    valid_ids = set(
        Experience.objects.filter(user=user).values_list('id', flat=True)
    )
    submitted_ids = []
    for raw_id in ordered_ids:
        try:
            submitted_ids.append(int(raw_id))
        except (ValueError, TypeError):
            return JsonResponse({'success': False, 'error': f'Invalid id: {raw_id}'}, status=400)

    foreign_ids = [i for i in submitted_ids if i not in valid_ids]
    if foreign_ids:
        return JsonResponse(
            {'success': False, 'error': 'Some IDs do not belong to this user'},
            status=403,
        )

    with transaction.atomic():
        for position, exp_id in enumerate(submitted_ids):
            Experience.objects.filter(pk=exp_id, user=user).update(order=position)

    return JsonResponse({'success': True, 'saved': len(submitted_ids)})


@login_required
def customize_project_order_view(request):
    """Let a logged-in user reorder the projects shown on their own portfolio.

    The page renders the user's projects in the live display order and lets
    them drag cards or use arrow buttons before saving via
    :view:`customize_project_order_save`. The order applies to every theme.
    """
    projects = (
        Project.objects.filter(user=request.user)
        .select_related('category')
        .order_by('order', 'id')
    )
    return render(request, 'dashboard/customize_projects.html', {
        'projects': projects,
    })


@login_required(login_url='arabic_signin')
def arabic_customize_project_order_view(request):
    """Arabic twin of the project-order page."""
    projects = (
        Project.objects.filter(user=request.user)
        .select_related('category')
        .order_by('order', 'id')
    )
    return render(request, 'dashboard/arabic_customize_projects.html', {
        'projects': projects,
        'is_arabic_page': True,
    })


@login_required
@require_POST
def customize_project_order_save(request):
    """AJAX save of a logged-in user's own project order.

    Expects a JSON body: {"order": [project_id, project_id, ...]}. Every
    submitted id is validated to belong to the requesting user before the
    order is written, so a user can only ever reorder their own projects.
    """
    import json as _json

    try:
        data = _json.loads(request.body)
    except (ValueError, AttributeError):
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

    ordered_ids = data.get('order', [])
    if not isinstance(ordered_ids, list):
        return JsonResponse({'success': False, 'error': 'Missing order list'}, status=400)

    user = request.user

    valid_ids = set(
        Project.objects.filter(user=user).values_list('id', flat=True)
    )
    submitted_ids = []
    for raw_id in ordered_ids:
        try:
            submitted_ids.append(int(raw_id))
        except (ValueError, TypeError):
            return JsonResponse({'success': False, 'error': f'Invalid id: {raw_id}'}, status=400)

    foreign_ids = [i for i in submitted_ids if i not in valid_ids]
    if foreign_ids:
        return JsonResponse(
            {'success': False, 'error': 'Some IDs do not belong to this user'},
            status=403,
        )

    with transaction.atomic():
        for position, proj_id in enumerate(submitted_ids):
            Project.objects.filter(pk=proj_id, user=user).update(order=position)

    return JsonResponse({'success': True, 'saved': len(submitted_ids)})


@login_required
def submit_review_view(request):
    """Hidden review submission page for authenticated users"""
    if request.method == "POST":
        form = ReviewForm(request.POST, request.FILES)
        if form.is_valid():
            review = form.save(commit=False)
            # Default to not featured until admin approves? 
            # User didn't specify, but usually it's better to review them.
            # I'll set is_featured=False by default just in case.
            review.is_featured = False 
            review.reviewer = request.user
            review.save()
            messages.success(request, "Thank you for your review! It has been submitted for verification.")
            return redirect('dashboard')
    else:
        # Pre-fill user name if possible
        initial_data = {}
        if hasattr(request.user, 'personal_info'):
            initial_data['user_name'] = request.user.personal_info.full_name
            initial_data['user_title'] = request.user.personal_info.title
        
        form = ReviewForm(initial=initial_data)

    return render(request, 'core/submit_review.html', {'form': form})


def client_review_view(request, username):
    """Public page where a client can leave a review for a portfolio owner."""
    return _client_review_page(request, username, arabic=False)


def arabic_client_review_view(request, username):
    """Arabic RTL twin of the public client review page."""
    return _client_review_page(request, username, arabic=True)


def _client_review_page(request, username, arabic=False):
    owner = get_object_or_404(CustomUser, username=username.lstrip('@'))

    # Funnel anonymous reviewers through client signup first so a real client
    # account submits the review. The review URL is passed along as `next` and
    # the signup view bounces the new client back here afterwards.
    if not request.user.is_authenticated:
        review_path = f'/ar/review/{owner.username}/' if arabic else f'/review/{owner.username}/'
        signup_url = reverse('arabic_client_signup' if arabic else 'client_signup')
        return redirect(f'{signup_url}?next={quote(review_path)}')

    submitted = False
    if request.method == "POST":
        form = ClientReviewForm(request.POST, request.FILES)
        if form.is_valid():
            review = form.save(commit=False)
            review.user = owner
            review.reviewer = request.user
            review.is_featured = False
            review.save()
            submitted = True
        form = ClientReviewForm()
    else:
        # Pre-fill the reviewer's name from their client account.
        reviewer_name = request.user.get_full_name() or request.user.first_name or request.user.username
        form = ClientReviewForm(initial={'user_name': reviewer_name})

    owner_name = (getattr(owner.personal_info, 'full_name', '') if hasattr(owner, 'personal_info') else '') or owner.username

    template = 'core/arabic_client_review.html' if arabic else 'core/client_review.html'
    context = {
        'form': form,
        'owner': owner,
        'owner_name': owner_name,
        'submitted': submitted,
        'is_arabic_page': arabic,
    }
    return render(request, template, context)


@login_required
def reviews_management_view(request):
    """Dashboard page showing the reviews collected from the user's clients."""
    reviews = ClientReview.objects.filter(user=request.user).order_by('-created_at')
    reviews_list = list(reviews)
    total = len(reviews_list)
    average_rating = (sum(r.rating for r in reviews_list) / total) if total else 0
    average_stars = int(round(average_rating)) if total else 0

    distribution = {stars: 0 for stars in range(1, 6)}
    for review in reviews_list:
        distribution[review.rating] = distribution.get(review.rating, 0) + 1
    rating_distribution = [
        {
            'stars': stars,
            'count': distribution.get(stars, 0),
            'percent': int(round(distribution.get(stars, 0) / total * 100)) if total else 0,
        }
        for stars in range(5, 0, -1)
    ]

    review_link = request.build_absolute_uri(f'/review/{request.user.username}/')

    return render(request, 'dashboard/reviews_management.html', {
        'reviews': reviews,
        'reviews_count': total,
        'average_rating': average_rating,
        'average_stars': average_stars,
        'rating_distribution': rating_distribution,
        'review_link': review_link,
        'is_arabic_page': False,
    })


@login_required(login_url='arabic_signin')
def arabic_reviews_management_view(request):
    """Arabic RTL twin of the dashboard reviews management page."""
    reviews = ClientReview.objects.filter(user=request.user).order_by('-created_at')
    reviews_list = list(reviews)
    total = len(reviews_list)
    average_rating = (sum(r.rating for r in reviews_list) / total) if total else 0
    average_stars = int(round(average_rating)) if total else 0

    distribution = {stars: 0 for stars in range(1, 6)}
    for review in reviews_list:
        distribution[review.rating] = distribution.get(review.rating, 0) + 1
    rating_distribution = [
        {
            'stars': stars,
            'count': distribution.get(stars, 0),
            'percent': int(round(distribution.get(stars, 0) / total * 100)) if total else 0,
        }
        for stars in range(5, 0, -1)
    ]

    review_link = request.build_absolute_uri(f'/ar/review/{request.user.username}/')

    return render(request, 'dashboard/arabic_reviews_management.html', {
        'reviews': reviews,
        'reviews_count': total,
        'average_rating': average_rating,
        'average_stars': average_stars,
        'rating_distribution': rating_distribution,
        'review_link': review_link,
        'is_arabic_page': True,
    })


@login_required
@require_POST
def toggle_review_featured_view(request, review_id):
    """List or unlist a review on the portfolio (owner-controlled)."""
    review = get_object_or_404(ClientReview, pk=review_id, user=request.user)
    review.is_featured = not review.is_featured
    review.save()

    next_url = request.POST.get('next', '')
    if not next_url.startswith('/') or next_url.startswith('//'):
        next_url = reverse('reviews_management')
    return redirect(next_url)


@login_required
@require_POST
def update_review_avatar_view(request, review_id):
    """Let the editor upload/replace the avatar shown for a client review."""
    review = get_object_or_404(ClientReview, pk=review_id, user=request.user)
    form = ReviewAvatarForm(request.POST, request.FILES)
    if form.is_valid():
        review.user_image = form.cleaned_data['user_image']
        review.save()

    next_url = request.POST.get('next', '')
    if not next_url.startswith('/') or next_url.startswith('//'):
        next_url = reverse('reviews_management')
    return redirect(next_url)


from django.http import HttpResponse

def service_worker(request):
    """Serve the service worker file"""
    sw_path = os.path.join(settings.BASE_DIR, 'static', 'sw.js')
    try:
        with open(sw_path, 'rb') as f:
            return HttpResponse(f.read(), content_type="application/javascript")
    except FileNotFoundError:
        return HttpResponse("// Service Worker not found", content_type="application/javascript")

from django.views.decorators.csrf import csrf_exempt
import json


from django.http import JsonResponse

# ---------------------------------------------------------------------------
# Portfolio views moved to the `portfolios` app.
# Shim imports keep any internal reverse() / URL name lookups working.
# ---------------------------------------------------------------------------
from portfolios.views import (
    examples_view,
    preview_view,
    theme_preview_view,
    portfolio_reels,
    portfolio_long_videos,
    portfolio_video_detail,
    portfolio_category_detail,
)






DEFAULT_SHOWCASE_THEMES = ['creative_white', 'animated_dark', 'monochrome', 'categories']

SHOWCASE_THEME_LABELS = {
    'creative_white': '🤍 Creative White',
    'animated_dark': '🌙 Animated Dark',
    'monochrome': '◑ Monochrome',
    'categories': '🗂 Categories',
    'kinetic': '⚡ Kinetic',
}


def _theme_slug(theme):
    return theme.name.lower().replace('-', '_').replace(' ', '_') if theme else ''


def _active_paid_user_ids():
    """User IDs with a status=paid subscription that hasn't expired yet."""
    latest_paid = {}
    for payment in UserPayment.objects.filter(
        status='paid', user__isnull=False
    ).select_related('subscription').order_by('date'):
        latest_paid[payment.user_id] = payment  # ascending date → last wins
    return {uid for uid, p in latest_paid.items() if p.is_active}


def _showcase_settings():
    """Return (settings, themes, default, zoom, auto_rotate, overrides)."""
    settings = SiteSettings.objects.first()
    themes = (settings.showcase_themes if settings and settings.showcase_themes else [])
    if not themes:
        themes = list(DEFAULT_SHOWCASE_THEMES)
    zoom = settings.showcase_zoom if settings else 50
    auto_rotate = True if not settings else settings.showcase_auto_rotate
    overrides = (settings.showcase_overrides or {}) if settings else {}
    # Keep the setting in sync so the manage page always reflects it
    if settings and list(settings.showcase_themes or []) != themes:
        settings.showcase_themes = themes
        settings.save(update_fields=['showcase_themes'])
    default = settings.showcase_default_theme if settings and settings.showcase_default_theme in themes else themes[0]
    return settings, themes, default, zoom, auto_rotate, overrides


def _showcase_context():
    """Shared context for the hero live-theme showcase (landing + Arabic landing).

    Maps each theme slug to a live portfolio URL. Explicit per-theme overrides
    (set on the manage page) win; anything left is auto-picked from curated
    showcases, then any public profile on the theme. The mock preview is only
    the last-resort fallback. Only users with an active subscription qualify —
    preview_view auto-flips unpaid profiles to private, which would render a
    403 inside the hero frame.
    """
    _, showcase_themes, default_theme, showcase_zoom, auto_rotate, overrides = _showcase_settings()
    active_user_ids = _active_paid_user_ids()

    theme_live_urls = {}
    # Pass 0: pinned portfolios from the manage page
    for slug in showcase_themes:
        uname = (overrides.get(slug) or '').strip().strip('/')
        if not uname:
            continue
        pinned = Profile.objects.filter(
            user__username=uname, is_public=True
        ).select_related('user', 'theme').first()
        if pinned and pinned.user_id in active_user_ids:
            theme_live_urls[slug] = '/' + pinned.user.username + '/'
    # Pass 1: curated showcase portfolios, pass 2: any public profile to fill gaps
    for qs in (
        Profile.objects.filter(is_public=True, showcase__is_active=True),
        Profile.objects.filter(is_public=True),
    ):
        for profile in qs.select_related('user', 'theme'):
            slug = _theme_slug(profile.theme)
            if slug and profile.user_id in active_user_ids and slug not in theme_live_urls:
                theme_live_urls[slug] = '/' + profile.user.username + '/'

    chips = []
    for i, slug in enumerate(showcase_themes):
        chips.append({
            'slug': slug,
            'label': SHOWCASE_THEME_LABELS.get(slug, slug.replace('_', ' ').title()),
            'active': i == 0,
            'url': theme_live_urls.get(slug) or ('/preview/%s/' % slug),
            'preview_url': theme_live_urls.get(slug, ''),
        })
    initial_src = theme_live_urls.get(default_theme) or ('/preview/' + default_theme + '/')
    pill_host = initial_src.replace('/preview/', '').strip('/').split('?')[0]

    return {
        'theme_live_urls': theme_live_urls,
        'showcase_chips': chips,
        'showcase_themes': showcase_themes,
        'showcase_default_theme': default_theme,
        'showcase_zoom': showcase_zoom,
        'showcase_auto_rotate': auto_rotate,
        'showcase_initial_src': initial_src,
        'showcase_initial_host': pill_host or 'skillifly.cloud',
        'showcase_overrides': overrides,
    }


def _featured_reviews():
    """Featured platform reviews for the landing page, in the admin's order."""
    return list(Review.objects.filter(is_featured=True)
                .select_related('reviewer__profile').order_by('order', '-created_at')[:12])


def _review_context(reviews):
    """Split landing reviews into one hero quote and the rest, plus the rating summary.

    The hero is the first review (by admin order) short enough to read at
    large size; the rest scroll underneath. ``reviews`` may hold Review
    objects or the Arabic page's placeholder dicts.
    """
    def field(review, name):
        return review[name] if isinstance(review, dict) else getattr(review, name)

    if not reviews:
        return {'review_hero': None, 'review_rest': [], 'review_avg': None, 'review_count': 0}
    hero = next((r for r in reviews if 60 <= len(field(r, 'content')) <= 320), reviews[0])
    ratings = [field(r, 'rating') for r in reviews]
    return {
        'review_hero': hero,
        'review_rest': [r for r in reviews if r is not hero],
        'review_avg': '%.1f' % (sum(ratings) / len(ratings)),
        'review_count': len(ratings),
    }


def index(request):
    """Render the home/landing page — redirect authenticated users to dashboard"""
    if request.user.is_authenticated:
        return redirect('dashboard')
    portfolios_count = Profile.objects.count()
    themes_count = Theme.objects.count()
    total_visits = Profile.objects.aggregate(Sum('visits'))['visits__sum'] or 0

    reviews = _featured_reviews()

    # Featured community portfolios (same source as the live examples page)
    showcases = Showcase.published().select_related(
        'profile__user', 'profile__theme'
    ).order_by('order', '-created_at')[:6]

    context = {
        'portfolios_count': portfolios_count,
        'themes_count': themes_count,
        'total_visits': total_visits,
        'reviews': reviews,
        'showcases': showcases,
    }
    context.update(_review_context(reviews))

    # Hero live-theme showcase (shared with the Arabic landing).
    context.update(_showcase_context())
    return render(request, 'core/index.html', context)


def arabic_landing_view(request):
    """Render the Arabic landing page variant for the language toggle."""
    if request.user.is_authenticated:
        return redirect('arabic_dashboard')

    portfolios_count = Profile.objects.count()
    themes_count = Theme.objects.count()
    total_visits = Profile.objects.aggregate(Sum('visits'))['visits__sum'] or 0
    reviews = _featured_reviews()
    if not reviews:
        reviews = [
            {
                'user_name': 'أحمد كامل',
                'user_title': 'محرر فيديو',
                'content': 'ساعدني Skillifly على تحويل أعمالي ومهاراتي إلى ملف مهني واضح واحترافي يمكن مشاركته خلال ثوانٍ.',
                'rating': 5,
                'initials': 'أك',
                'image_url': None,
            },
            {
                'user_name': 'أحمد مدحت',
                'user_title': 'مطور SaaS',
                'content': 'التجربة سهلة من البداية، والتصاميم تبدو متقنة على الهاتف والكمبيوتر بدون أي مجهود إضافي.',
                'rating': 5,
                'initials': 'أم',
                'image_url': None,
            },
        ]

    # Featured community portfolios (same source as the live examples page)
    showcases = Showcase.published().select_related(
        'profile__user', 'profile__theme'
    ).order_by('order', '-created_at')[:6]

    context = {
        'portfolios_count': portfolios_count,
        'themes_count': themes_count,
        'total_visits': total_visits,
        'reviews': reviews,
        'showcases': showcases,
        'is_arabic_page': True,
    }
    context.update(_review_context(reviews))

    # Hero live-theme showcase (shared with the English landing).
    context.update(_showcase_context())
    return render(request, 'core/arabic_landing.html', context)


def _record_signup(request, user, account_type, method='email', lang=None):
    """Stamp the signup language on the UserAccount and record `signup_completed`."""
    from core import activation
    activation.record_signup(request, user, account_type, method=method, lang=lang)


def _send_otp_email(request, user):
    """Create an OTP record, email it, and remember the pending verification in the session.

    Returns True when the email was handed to the mail backend. A mail failure is
    logged and reported via the return value instead of raising, so the signup
    never ends in a 500 after the inactive account already exists.
    """
    otp_code = str(random.randint(100000, 999999))
    EmailOTP.objects.update_or_create(
        user=user, defaults={'otp': otp_code, 'created_at': timezone.now(), 'attempts': 0},
    )
    # Remember the pending verification first so the user can reach the verify
    # page and hit Resend even if this send fails.
    request.session['verification_user_id'] = user.id

    plain_text = (
        f'Your Skillifly verification code is: {otp_code}\n'
        f'This code expires in {EmailOTP.LIFETIME_MINUTES} minutes.'
    )
    try:
        html_message = render_to_string(
            'emails/otp_verification.html',
            {'OTP_CODE': otp_code, 'LIFETIME_MINUTES': EmailOTP.LIFETIME_MINUTES},
        )
        send_mail(
            subject='Verify your Skillifly Account',
            message=plain_text,
            from_email=settings.DEFAULT_FROM_EMAIL if hasattr(settings, 'DEFAULT_FROM_EMAIL') else 'noreply@skillifly.cloud',
            recipient_list=[user.email],
            html_message=html_message,
            fail_silently=False,
        )
    except Exception:
        logger.exception('Could not send verification email to user %s', user.pk)
        return False
    return True


def _generate_client_username(name, email):
    """Build a unique, valid username for a client (clients never pick their own)."""
    import re as _re
    base = _re.sub(r'[^a-zA-Z0-9_.]', '', (name or '').replace(' ', '.'))
    base = _re.sub(r'^\.+|\.+$', '', base)
    base = (base or (email or '').split('@')[0] or 'client').lower()
    base = (_re.sub(r'[^a-z0-9_.]', '', base)[:20].strip('.') or 'client')
    username = base
    while (CustomUser.objects.filter(username=username).exists()
           or username in settings.RESERVED_USERNAMES):
        username = f"{base}{random.randint(1000, 9999)}"
    return username


def _remember_campaign(request):
    """Keep utm_source / utm_campaign from the landing visit so signup can record them."""
    for key in ('utm_source', 'utm_campaign'):
        value = request.GET.get(key)
        if value:
            request.session[key] = value[:40]


def _editor_signup(request, arabic):
    """Shared POST handling for the English and Arabic editor signup forms.

    Returns ``(response, form, message)``; ``response`` is None when the form
    should be (re)rendered.
    """
    from core import onboarding

    form = RegisterForm(request.POST)
    # Honeypot: real users never see this field, bots fill every input.
    if request.POST.get('company_website'):
        return redirect('arabic_signup' if arabic else 'signup'), form, None
    if onboarding.signup_rate_limited(request):
        form.add_error(None, 'Too many signups from this network. Please try again in a little while.')
        return None, form, form.errors
    if not form.is_valid():
        return None, form, form.errors

    next_url = _next_url(request, 'arabic_dashboard' if arabic else 'dashboard')
    defer = onboarding.defer_verification_enabled()
    user = form.save(commit=False)
    user.is_active = defer  # without deferral: inactive until the OTP is verified
    user.save()
    UserAccount.objects.create(user=user, account_type='editor')
    _record_signup(request, user, 'editor', lang='ar' if arabic else 'en')
    from core import launch
    launch.start(user)  # the dashboard sends them to the launch checklist first
    sent = _send_otp_email(request, user)
    if arabic:
        request.session['is_arabic_flow'] = True

    if defer:
        from allauth.account.models import EmailAddress
        EmailAddress.objects.get_or_create(
            user=user, email=user.email, defaults={'verified': False, 'primary': True},
        )
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        # `next` comes from the query string: only follow it if it stays on this site.
        if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            next_url = reverse('arabic_dashboard' if arabic else 'dashboard')
        return redirect(next_url), form, None

    request.session['next_url'] = next_url
    if not sent:
        messages.error(
            request,
            'تعذّر إرسال رمز التحقق. اضغط «إعادة الإرسال».' if arabic
            else "We couldn't send the code. Tap Resend to try again.",
        )
    return redirect('verify_otp'), form, None


def _clean_handle(raw):
    """Normalise a portfolio handle typed on the landing page.

    Mirrors the claim box's JS: lowercase, spaces become hyphens, only
    ``a-z 0-9 _ -`` survive, no doubled or edge hyphens, at most 30 characters.
    """
    handle = re.sub(r'\s+', '-', (raw or '').strip().lower())
    handle = re.sub(r'[^a-z0-9_-]', '', handle)
    handle = re.sub(r'-{2,}', '-', handle)
    return handle[:30].strip('-_')


def _claimed_username(request):
    """Initial form data for a handle claimed on the landing page (`?username=`)."""
    handle = _clean_handle(request.GET.get('username', ''))
    return {'username': handle} if handle else {}


def _handle_suggestions(handle, limit=3):
    """Free alternatives for a taken or reserved handle, best first."""
    from django.db.models.functions import Lower
    base = handle[:22].strip('-_') or 'editor'
    candidates = [f'{base}-edits', f'{base}films', f'{base}-studio', f'the{base}',
                  f'{base}{random.randint(10, 99)}', f'{base}-{random.randint(100, 999)}']
    candidates = [c for c in candidates if c not in settings.RESERVED_USERNAMES]
    taken = set(CustomUser.objects.annotate(lower=Lower('username'))
                .filter(lower__in=candidates).values_list('lower', flat=True))
    return [c for c in candidates if c not in taken][:limit]


@require_GET
def check_username(request):
    """Live availability check for the landing page's "claim your link" box.

    Usernames are public (they are portfolio URLs), so answering this leaks
    nothing. Uniqueness is case-insensitive, like the signup form's.
    """
    handle = _clean_handle(request.GET.get('username', ''))
    if len(handle) < 3:
        status = 'short'
    elif handle in settings.RESERVED_USERNAMES:
        status = 'reserved'
    elif CustomUser.objects.filter(username__iexact=handle).exists():
        status = 'taken'
    else:
        status = 'available'
    suggestions = _handle_suggestions(handle) if status in ('taken', 'reserved') else []
    response = JsonResponse({'username': handle, 'status': status, 'suggestions': suggestions})
    response['Cache-Control'] = 'no-store'
    return response


def _auth_panel_context():
    """Social proof for the showcase panel beside the sign-up / sign-in forms.

    Real numbers only: the portfolio count, up to four community faces, and up
    to three featured reviews short enough for the panel (none -> no quotes).
    """
    faces = [s for s in Showcase.published().select_related('profile')
             .order_by('order', '-created_at')[:8] if s.profile.picture][:4]
    featured = _featured_reviews()
    reviews = [{
        'content': r.content, 'user_name': r.user_name, 'user_title': r.user_title,
        'rating': r.rating, 'stars': '★' * max(0, min(5, r.rating or 0)),
    } for r in featured if 40 <= len(r.content) <= 240][:3]
    ratings = [r.rating for r in featured if r.rating]
    count = Profile.objects.count()
    return {
        'auth_count': count if count >= 50 else 0,   # "Join 3 professionals" undersells: show it once it means something
        'auth_faces': faces,
        'auth_reviews': reviews,
        'auth_rating': '%.1f' % (sum(ratings) / len(ratings)) if ratings else None,
        'auth_rating_count': len(ratings),
    }


# Arabic for this project's own form messages (Django's built-in ones are
# translated by rendering the Arabic pages under translation.override('ar')).
_ARABIC_FORM_ERRORS = {
    'Please enter your name.': 'من فضلك اكتب اسمك.',
    'This username is reserved. Please choose another.': 'هذا الرابط محجوز. اختر رابطًا آخر.',
    'An account with this email already exists.': 'يوجد حساب بهذا البريد الإلكتروني بالفعل.',
    'Too many signups from this network. Please try again in a little while.':
        'محاولات تسجيل كثيرة من هذه الشبكة. حاول مرة أخرى بعد قليل.',
}


def _arabic_locale(arabic):
    """Django's own messages (password rules, "This field is required.") in Arabic on Arabic pages."""
    import contextlib
    from django.utils import translation
    return translation.override('ar') if arabic else contextlib.nullcontext()


def _arabic_form_errors(form):
    """Swap the project's English form messages for Arabic, in place."""
    for field, errors in list(form.errors.items()):
        form.errors[field] = form.error_class(
            [_ARABIC_FORM_ERRORS.get(str(e), e) for e in errors],
            error_class='nonfield' if field == '__all__' else None,
        )


def _signup_page(request, arabic):
    """Editor signup (EN + AR): show the form, or create the account and move on."""
    if request.user.is_authenticated:
        return redirect('arabic_dashboard' if arabic else 'dashboard')
    request.session['signup_account_type'] = 'editor'
    _remember_campaign(request)
    next_url = _next_url(request, 'arabic_dashboard' if arabic else 'dashboard')

    with _arabic_locale(arabic):
        if request.method == "POST":
            response, form, _message = _editor_signup(request, arabic=arabic)
            if response is not None:
                return response
        else:
            form = RegisterForm(initial=_claimed_username(request))

        email_taken = form.is_bound and form.has_error('email', 'exists')
        if arabic and form.is_bound:
            _arabic_form_errors(form)
        context = {
            'form': form,
            'next': next_url,
            'email_taken': email_taken,
            'is_arabic_page': arabic,
        }
        context.update(_auth_panel_context())
        return render(request, 'auth/arabic_signup.html' if arabic else 'auth/signup.html', context)


def editor_signup_view(request):
    """Editor signup: full portfolio account — email verification via OTP."""
    return _signup_page(request, arabic=False)


def arabic_editor_signup_view(request):
    """Arabic twin of the editor signup form."""
    return _signup_page(request, arabic=True)


def client_signup_view(request):
    """Client signup: just name, email and password — no OTP, instant access."""
    if request.user.is_authenticated:
        return redirect('dashboard')
    request.session['signup_account_type'] = 'client'

    next_url = _next_url(request, 'dashboard')

    if request.method == "POST":
        form = ClientRegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            username = _generate_client_username(data['name'], data['email'])
            user = CustomUser.objects.create_user(
                username=username,
                email=data['email'],
                password=data['password'],
                first_name=data['name'],
            )
            user.is_active = True
            user.save()
            UserAccount.objects.create(user=user, account_type='client')
            _record_signup(request, user, 'client', lang='en')

            # Mark the email as verified in allauth too, since clients skip OTP.
            from allauth.account.models import EmailAddress
            EmailAddress.objects.get_or_create(user=user, email=user.email, defaults={'verified': True, 'primary': True})

            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, 'Welcome to Skillifly! Your account is ready.')
            return redirect(next_url)
        else:
            message = form.errors
    else:
        form = ClientRegisterForm()
        message = None

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': False,
    }
    return render(request, 'auth/client_signup.html', context)


def arabic_client_signup_view(request):
    """Arabic twin of the client signup form."""
    if request.user.is_authenticated:
        return redirect('arabic_dashboard')
    request.session['signup_account_type'] = 'client'

    next_url = _next_url(request, 'arabic_dashboard')

    if request.method == "POST":
        form = ClientRegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            username = _generate_client_username(data['name'], data['email'])
            user = CustomUser.objects.create_user(
                username=username,
                email=data['email'],
                password=data['password'],
                first_name=data['name'],
            )
            user.is_active = True
            user.save()
            UserAccount.objects.create(user=user, account_type='client')
            _record_signup(request, user, 'client', lang='ar')

            from allauth.account.models import EmailAddress
            EmailAddress.objects.get_or_create(user=user, email=user.email, defaults={'verified': True, 'primary': True})

            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, 'أهلًا بك في Skillifly! حسابك جاهز الآن.')
            return redirect(next_url)
        else:
            message = form.errors
    else:
        form = ClientRegisterForm()
        message = None

    # Arabic placeholders
    form.fields['name'].widget.attrs.update({'placeholder': 'اسمك'})
    form.fields['email'].widget.attrs.update({'placeholder': 'you@example.com'})
    form.fields['password'].widget.attrs.update({'placeholder': 'أنشئ كلمة مرور'})

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': True,
    }
    return render(request, 'auth/arabic_client_signup.html', context)


def _generate_school_admin_username(name, email):
    """Build a unique, valid username for a school admin (never picks their own)."""
    import re as _re
    base = _re.sub(r'[^a-zA-Z0-9_.]', '', (name or '').replace(' ', '.'))
    base = _re.sub(r'^\.+|\.+$', '', base)
    base = (base or (email or '').split('@')[0] or 'admin').lower()
    base = (_re.sub(r'[^a-z0-9_.]', '', base)[:20].strip('.') or 'admin')
    username = f"sa_{base}"
    while CustomUser.objects.filter(username=username).exists():
        username = f"sa_{base}{random.randint(1000, 9999)}"
    return username


def school_admin_signup_view(request):
    """School admin signup: choose school, name, email, password — OTP verification required."""
    if request.user.is_authenticated:
        return redirect('dashboard')
    request.session['signup_account_type'] = 'school_admin'

    next_url = _next_url(request, 'dashboard')

    if request.method == "POST":
        form = SchoolAdminRegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            username = _generate_school_admin_username(data['name'], data['email'])
            user = CustomUser.objects.create_user(
                username=username,
                email=data['email'],
                password=data['password'],
                first_name=data['name'],
            )
            user.is_active = False
            user.save()
            UserAccount.objects.create(
                user=user,
                account_type='school_admin',
                school=data['school'],
            )
            _record_signup(request, user, 'school_admin', lang='en')
            _send_otp_email(request, user)
            request.session['next_url'] = next_url
            return redirect('verify_otp')
        else:
            message = form.errors
    else:
        form = SchoolAdminRegisterForm()
        message = None

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': False,
    }
    return render(request, 'auth/school_admin_signup.html', context)


def arabic_school_admin_signup_view(request):
    """Arabic twin of the school admin signup form."""
    if request.user.is_authenticated:
        return redirect('arabic_dashboard')
    request.session['signup_account_type'] = 'school_admin'

    next_url = _next_url(request, 'arabic_dashboard')

    if request.method == "POST":
        form = SchoolAdminRegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            username = _generate_school_admin_username(data['name'], data['email'])
            user = CustomUser.objects.create_user(
                username=username,
                email=data['email'],
                password=data['password'],
                first_name=data['name'],
            )
            user.is_active = False
            user.save()
            UserAccount.objects.create(
                user=user,
                account_type='school_admin',
                school=data['school'],
            )
            _record_signup(request, user, 'school_admin', lang='ar')
            _send_otp_email(request, user)
            request.session['next_url'] = next_url
            request.session['is_arabic_flow'] = True
            return redirect('verify_otp')
        else:
            message = form.errors
    else:
        form = SchoolAdminRegisterForm()
        message = None

    # Arabic placeholders
    form.fields['name'].widget.attrs.update({'placeholder': 'اسمك'})
    form.fields['email'].widget.attrs.update({'placeholder': 'you@example.com'})
    form.fields['password'].widget.attrs.update({'placeholder': 'أنشئ كلمة مرور'})
    form.fields['school'].empty_label = "اختر مدرستك"

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': True,
    }
    return render(request, 'auth/arabic_school_admin_signup.html', context)


@login_required
def school_admin_choose_school_view(request):
    """After Google OAuth, school admins pick their school before proceeding."""
    user = request.user
    account = getattr(user, 'user_account', None)

    # If they already have a school set, skip straight to dashboard
    if account and account.school:
        return redirect('school_admin_dashboard')

    next_url = _next_url(request, 'school_admin_dashboard')

    if request.method == "POST":
        form = ChooseSchoolForm(request.POST)
        if form.is_valid():
            school = form.cleaned_data['school']
            if account:
                account.school = school
                account.save()
            else:
                UserAccount.objects.create(
                    user=user,
                    account_type='school_admin',
                    school=school,
                )
            return redirect(next_url)
        else:
            message = form.errors
    else:
        form = ChooseSchoolForm()
        message = None

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': False,
    }
    return render(request, 'auth/school_admin_choose_school.html', context)


@login_required(login_url='arabic_signin')
def arabic_school_admin_choose_school_view(request):
    """Arabic twin of the school admin choose-school page."""
    user = request.user
    account = getattr(user, 'user_account', None)

    if account and account.school:
        return redirect('arabic_school_admin_dashboard')

    next_url = _next_url(request, 'arabic_school_admin_dashboard')

    if request.method == "POST":
        form = ChooseSchoolForm(request.POST)
        if form.is_valid():
            school = form.cleaned_data['school']
            if account:
                account.school = school
                account.save()
            else:
                UserAccount.objects.create(
                    user=user,
                    account_type='school_admin',
                    school=school,
                )
            return redirect(next_url)
        else:
            message = form.errors
    else:
        form = ChooseSchoolForm()
        message = None

    form.fields['school'].empty_label = "اختر مدرستك"

    context = {
        'message': message,
        'form': form,
        'next': next_url,
        'is_arabic_page': True,
    }
    return render(request, 'auth/arabic_school_admin_choose_school.html', context)


def _signin_page(request, arabic):
    """Sign-in (EN + AR) with email or username."""
    from core.forms import user_for_login
    dashboard = 'arabic_dashboard' if arabic else 'dashboard'
    if request.user.is_authenticated:
        return redirect(dashboard)
    request.session.pop('signup_account_type', None)

    # `next` comes from the query string: only follow it if it stays on this site.
    next_url = _next_url(request, dashboard)
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = reverse(dashboard)

    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        remember = bool(request.POST.get('remember'))
        if form.is_valid():
            login(request, form.get_user())
            if not remember:
                request.session.set_expiry(0)   # ends when the browser closes
            return redirect(next_url)
        # Right password on an account that never confirmed its email: finish that
        # instead of failing. (Only with the right password, so the verify page
        # never shows a stranger someone else's email address.)
        user = user_for_login(request.POST.get('username'))
        if user is not None and not user.is_active and user.check_password(request.POST.get('password', '')):
            otp = EmailOTP.objects.filter(user=user).first()
            if otp is None or otp.is_expired() or otp.is_locked:
                _send_otp_email(request, user)
            request.session['verification_user_id'] = user.id
            request.session['next_url'] = next_url
            request.session['is_arabic_flow'] = arabic
            return redirect('verify_otp')
    else:
        form = LoginForm(request, initial={'username': request.GET.get('login', '').strip()[:254]})
        remember = True

    context = {
        'form': form,
        'next': next_url,
        'remember': remember,
        'is_arabic_page': arabic,
    }
    context.update(_auth_panel_context())
    return render(request, 'auth/arabic_signin.html' if arabic else 'auth/signin.html', context)


def signin_view(request):
    return _signin_page(request, arabic=False)


def arabic_signin_view(request):
    """Render the Arabic sign-in page variant for the language toggle."""
    return _signin_page(request, arabic=True)


def _pending_verification_user(request):
    """The user whose email is being verified, or None.

    Normally the id parked in the session at signup/sign-in. When email
    verification is deferred the user is already signed in, so fall back to them.
    """
    user_id = request.session.get('verification_user_id')
    if user_id:
        return CustomUser.objects.filter(id=user_id).first()
    if request.user.is_authenticated:
        return request.user
    return None


def verify_otp_view(request):
    from django.db.models import F
    from core import activation

    is_arabic = request.session.get('is_arabic_flow', False)
    user = _pending_verification_user(request)
    if user is None:
        return redirect('arabic_signin' if is_arabic else 'signin')

    if request.method == "POST":
        entered_otp = request.POST.get('otp', '').strip()
        try:
            otp_record = EmailOTP.objects.get(user=user)
            if otp_record.is_expired():
                messages.error(request, 'انتهت صلاحية هذا الرمز. اطلب رمزًا جديدًا بالأسفل.' if is_arabic else 'That code has expired. Send yourself a new one below.')
            elif otp_record.is_locked:
                # Too many wrong guesses: even the right code is refused until a new one is sent.
                messages.error(request, 'محاولات خاطئة كثيرة. اطلب رمزًا جديدًا.' if is_arabic else 'Too many wrong attempts. Please request a new code.')
            elif otp_record.otp == entered_otp:
                user.is_active = True
                user.save()
                otp_record.delete()

                # Also verify in allauth
                from allauth.account.models import EmailAddress
                EmailAddress.objects.update_or_create(
                    user=user, email=user.email, defaults={'verified': True, 'primary': True},
                )
                activation.track(
                    user, 'email_verified',
                    minutes_since_signup=activation.seconds_since_signup(user) // 60,
                )

                login(request, user, backend='django.contrib.auth.backends.ModelBackend')
                next_url = request.session.pop('next_url', _next_url(request, 'arabic_dashboard' if is_arabic else 'dashboard'))
                messages.success(request, 'تم تأكيد بريدك الإلكتروني بنجاح!' if is_arabic else 'Email verified successfully!')
                return redirect(next_url)
            else:
                EmailOTP.objects.filter(pk=otp_record.pk).update(attempts=F('attempts') + 1)
                messages.error(request, 'هذا الرمز غير صحيح. راجع آخر رسالة وصلتك وحاول مرة أخرى.' if is_arabic else "That code isn't right. Check the latest email and try again.")
        except EmailOTP.DoesNotExist:
            messages.error(request, 'لم يتم العثور على رمز تحقق. يرجى إعادة الإرسال.' if is_arabic else 'No OTP found. Please resend.')

    template = 'auth/arabic_verify_otp.html' if is_arabic else 'auth/verify_otp.html'
    name = user.get_full_name() or user.first_name
    words = name.split()
    return render(request, template, {
        'email': user.email,
        'is_arabic_page': is_arabic,
        'lifetime_minutes': EmailOTP.LIFETIME_MINUTES,
        # The side panel previews their portfolio with their own name and link.
        'pending_name': name,
        'pending_initials': ''.join(w[0] for w in words[:1] + words[1:][-1:]).upper(),
        'pending_handle': user.username,
    })


def resend_otp_view(request):
    from core import onboarding

    is_arabic = request.session.get('is_arabic_flow', False)
    user = _pending_verification_user(request)
    if user is None:
        return redirect('arabic_signin' if is_arabic else 'signin')

    # An active account only needs a code while its email is still unverified
    # (the deferred-verification flow); otherwise there is nothing to verify.
    if user.is_active and not onboarding.needs_email_verification(user):
        return redirect('arabic_signin' if is_arabic else 'signin')

    # _send_otp_email stores a fresh code (attempts reset to 0) and emails it.
    if _send_otp_email(request, user):
        messages.success(request, 'أرسلنا رمزًا جديدًا. تحقّق من بريدك.' if is_arabic else 'We sent you a new code. Check your inbox.')
    else:
        messages.error(request, 'تعذّر إرسال رمز التحقق. حاول مرة أخرى بعد قليل.' if is_arabic else "We couldn't send the code. Please try again in a moment.")
    return redirect('verify_otp')


def logout_view(request):
    logout(request)
    next_url = request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect('signin')


@login_required
def profile_view(request):
    """User profile page — view & edit account details, sign out"""
    user = request.user
    profile, _ = Profile.objects.get_or_create(user=user)

    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip()
        username = request.POST.get('username', '').strip()

        errors = {}
        if email and email != user.email:
            if CustomUser.objects.filter(email=email).exclude(pk=user.pk).exists():
                errors['email'] = 'This email address is already in use.'
        if username and username != user.username:
            if CustomUser.objects.filter(username=username).exclude(pk=user.pk).exists():
                errors['username'] = 'This username is already taken.'
            elif len(username) < 3:
                errors['username'] = 'Username must be at least 3 characters.'
            elif username.lower() in settings.RESERVED_USERNAMES:
                errors['username'] = 'This username is reserved. Please choose another.'

        if errors:
            error_msg = ' '.join(errors.values())
            messages.error(request, error_msg)
        else:
            user.first_name = first_name
            user.last_name = last_name
            if email:
                user.email = email
            if username:
                user.username = username
            user.save()

            # Handle profile picture upload (same field used by builder/portfolio)
            picture = request.FILES.get('picture')
            if picture:
                profile.picture = picture
                profile.save()
            elif request.POST.get('remove_picture') == '1':
                profile.picture = None
                profile.save()

            messages.success(request, 'Profile updated successfully!')
            return redirect('profile')

    # Payment info
    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active

    # Profile picture
    profile_picture = None
    if profile.picture and hasattr(profile.picture, 'url'):
        profile_picture = profile.picture.url

    # User initials for avatar fallback
    initials = ''
    if user.first_name and user.last_name:
        initials = (user.first_name[0] + user.last_name[0]).upper()
    elif user.first_name:
        initials = user.first_name[:2].upper()
    else:
        initials = user.username[:2].upper()

    context = {
        'profile': profile,
        'has_active_payment': has_active_payment,
        'profile_picture': profile_picture,
        'user_initials': initials,
    }
    # Check if user is enrolled in a school
    student = SchoolStudent.objects.filter(user=user).select_related('school').first()
    if student:
        context['is_school_student'] = True
        context['student_school'] = student.school
    return render(request, 'dashboard/profile.html', context)


@login_required(login_url='arabic_signin')
def arabic_profile_view(request):
    """Arabic user profile page — view & edit account details, sign out"""
    user = request.user
    profile, _ = Profile.objects.get_or_create(user=user)

    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip()
        username = request.POST.get('username', '').strip()

        errors = {}
        if email and email != user.email:
            if CustomUser.objects.filter(email=email).exclude(pk=user.pk).exists():
                errors['email'] = 'هذا البريد الإلكتروني مستخدم بالفعل.'
        if username and username != user.username:
            if CustomUser.objects.filter(username=username).exclude(pk=user.pk).exists():
                errors['username'] = 'اسم المستخدم هذا محجوز بالفعل.'
            elif len(username) < 3:
                errors['username'] = 'يجب ألا يقل اسم المستخدم عن 3 أحرف.'
            elif username.lower() in settings.RESERVED_USERNAMES:
                errors['username'] = 'اسم المستخدم هذا محجوز. اختر اسمًا آخر.'

        if errors:
            error_msg = ' '.join(errors.values())
            messages.error(request, error_msg)
        else:
            user.first_name = first_name
            user.last_name = last_name
            if email:
                user.email = email
            if username:
                user.username = username
            user.save()

            # Handle profile picture upload (same field used by builder/portfolio)
            picture = request.FILES.get('picture')
            if picture:
                profile.picture = picture
                profile.save()
            elif request.POST.get('remove_picture') == '1':
                profile.picture = None
                profile.save()

            messages.success(request, 'تم تحديث الملف الشخصي بنجاح!')
            return redirect('arabic_profile')

    # Payment info
    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_payment = payment is not None and payment.is_active

    # Profile picture
    profile_picture = None
    if profile.picture and hasattr(profile.picture, 'url'):
        profile_picture = profile.picture.url

    # User initials for avatar fallback
    initials = ''
    if user.first_name and user.last_name:
        initials = (user.first_name[0] + user.last_name[0]).upper()
    elif user.first_name:
        initials = user.first_name[:2].upper()
    else:
        initials = user.username[:2].upper()

    context = {
        'profile': profile,
        'has_active_payment': has_active_payment,
        'profile_picture': profile_picture,
        'user_initials': initials,
        'is_arabic_page': True,
    }
    # Check if user is enrolled in a school
    student = SchoolStudent.objects.filter(user=user).select_related('school').first()
    if student:
        context['is_school_student'] = True
        context['student_school'] = student.school
    return render(request, 'dashboard/arabic_profile.html', context)


def _track_nudge_click(request):
    """Record a click-through from an onboarding nudge email (links carry utm_source=nudge)."""
    if request.GET.get('utm_source') == 'nudge':
        from core import activation
        activation.track(request.user, 'nudge_clicked', key=(request.GET.get('utm_campaign') or '')[:40])


def _route_to_welcome(request, arabic=False):
    """Send an editor with no projects to the welcome page, once per session.

    Returns a redirect, or None when the user should see the dashboard. The
    once-per-session flag means this can never trap anyone in a loop.
    """
    from core import activation, launch, onboarding
    if request.session.get('welcome_routed') or not onboarding.onboarding_enabled():
        return None
    user = request.user
    if not activation.is_editor(user) or user.projects.exists():
        return None
    if launch.is_active(user):
        return None  # still working through the launch checklist instead
    request.session['welcome_routed'] = True
    return redirect(onboarding.welcome_url(arabic, **{'from': 'dashboard'}))


def _route_to_launch(request, arabic=False):
    """Send an editor who is still in the launch flow to the checklist.

    On every dashboard visit until they finish it. "Skip for now" lets them out for
    the rest of the session, so it never traps anyone.
    """
    from core import launch
    if launch.skipped(request) or not launch.is_active(request.user):
        return None
    return redirect(launch.checklist_url(arabic))


@login_required
def dashboard_view(request):
    """Render the dashboard page"""
    from core import onboarding
    if _is_client_account(request.user):
        return redirect('client_dashboard')
    if _is_school_admin_account(request.user):
        return redirect('school_admin_dashboard')
    _track_nudge_click(request)
    response = _route_to_launch(request) or _route_to_welcome(request)
    if response:
        return response
    onboarding.ensure_default_theme(request.user)
    return render(request, 'dashboard/dashboard.html', _dashboard_context(request))


@login_required(login_url='arabic_signin')
def arabic_dashboard_view(request):
    """Render the Arabic dashboard page variant for the language toggle."""
    from core import onboarding
    if _is_client_account(request.user):
        return redirect('arabic_client_dashboard')
    if _is_school_admin_account(request.user):
        return redirect('arabic_school_admin_dashboard')
    _track_nudge_click(request)
    response = _route_to_launch(request, arabic=True) or _route_to_welcome(request, arabic=True)
    if response:
        return response
    onboarding.ensure_default_theme(request.user)
    context = _dashboard_context(request)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_dashboard.html', context)


# ---------------------------------------------------------------------------
# Editor onboarding v2: welcome page (paste a video link, get a portfolio)
# ---------------------------------------------------------------------------

def _posted_link_rows(request, row_errors, arabic=False):
    """The video-link rows as posted (welcome / launch pages), each with its friendly error."""
    from core import onboarding
    urls = request.POST.getlist('url')
    titles = request.POST.getlist('title')
    types = request.POST.getlist('video_type')
    return [
        {
            'url': url,
            'title': titles[i] if i < len(titles) else '',
            'video_type': types[i] if i < len(types) else 'long',
            'error': onboarding.error_message(row_errors[i], arabic) if i in row_errors else '',
        }
        for i, url in enumerate(urls[:onboarding.MAX_LINKS])
    ]


def _welcome_flow(request, arabic=False):
    from core import activation, onboarding

    user = request.user
    dashboard = 'arabic_dashboard' if arabic else 'dashboard'

    if not onboarding.onboarding_enabled():
        return redirect('arabic_update_portfolio' if arabic else 'update_portfolio')
    if not activation.is_editor(user):
        return redirect(dashboard)  # the dashboard forwards clients / school admins

    adding = (request.GET.get('add') or request.POST.get('add')) == '1'
    if user.projects.exists() and not adding:
        return redirect(dashboard)

    onboarding.ensure_default_theme(user)
    row_errors = {}

    if request.method == 'POST':
        created, row_errors = onboarding.create_projects_from_links(user, request.POST, arabic=arabic)
        if created:
            onboarding.ensure_personal_info(user, arabic=arabic)
            activation.track(user, 'welcome_submitted', links=len(created), adding=adding)
            return redirect(onboarding.reveal_url(user, arabic))
    else:
        _track_nudge_click(request)
        activation.track_reveal_action(request)
        activation.track(
            user, 'welcome_viewed',
            entry=(request.GET.get('from') or 'direct')[:30], adding=adding,
            nudge=(request.GET.get('utm_campaign') or '')[:40],
        )

    posted_rows = []
    if request.method == 'POST':
        posted_rows = _posted_link_rows(request, row_errors, arabic)
        if not posted_rows or (not any(r['url'].strip() for r in posted_rows) and not row_errors):
            posted_rows = []
            row_errors = {}
            messages.error(request, 'الصق رابط فيديو واحدًا على الأقل.' if arabic else 'Paste at least one video link.')

    return render(
        request,
        'onboarding/arabic_welcome.html' if arabic else 'onboarding/welcome.html',
        {
            'is_arabic_page': arabic,
            'adding': adding,
            'rows': posted_rows,
            'max_links': onboarding.MAX_LINKS,
            'demo_preview_url': onboarding.demo_preview_url(),
            'skip_url': reverse('welcome_skip'),
            'preview_link_url': reverse('welcome_preview_link'),
        },
    )


@login_required
def welcome_view(request):
    return _welcome_flow(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_welcome_view(request):
    return _welcome_flow(request, arabic=True)


@login_required
@require_POST
def welcome_preview_link(request):
    """Live preview of one pasted link: title, thumbnail, reel/long guess or a friendly error."""
    from core import activation, oembed, onboarding

    if not onboarding.allow_preview(request):
        return JsonResponse({'ok': False, 'error': 'rate_limited'}, status=429)
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'invalid'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'ok': False, 'error': 'invalid'}, status=400)

    arabic = data.get('lang') == 'ar'
    url = oembed.normalize_url(data.get('url'))
    if not url:
        return JsonResponse({
            'ok': False, 'error': 'invalid', 'message': onboarding.error_message('invalid', arabic),
        })

    meta = oembed.fetch(url)
    activation.track(request.user, 'link_previewed', provider=meta.provider, ok=meta.ok, error=meta.error)
    return JsonResponse({
        'ok': meta.ok,
        'url': meta.url,
        'provider': meta.provider,
        'title': meta.title,
        'thumbnail_url': meta.thumbnail_url,
        'video_type': meta.video_type,
        'error': meta.error,
        'hard': oembed.is_hard_failure(meta),  # the row must be fixed before it can be added
        'message': onboarding.error_message(meta.error or 'lookup_failed', arabic) if (meta.error or not meta.ok) else '',
        'duplicate': request.user.projects.filter(url=meta.url).exists(),
    })


@login_required
@require_POST
def welcome_skip(request):
    from core import activation
    activation.track(request.user, 'welcome_skipped')
    request.session['welcome_routed'] = True
    return redirect('arabic_dashboard' if request.POST.get('lang') == 'ar' else 'dashboard')


@login_required
@require_POST
def ai_bio_draft(request):
    """One-click bio: draft it from the portfolio, save it only if the bio is still empty."""
    from core import activation, ai, onboarding

    arabic = request.POST.get('lang') == 'ar'
    target = 'arabic_dashboard' if arabic else 'dashboard'
    if not activation.is_editor(request.user):
        return redirect(target)

    info = PersonalInfo.objects.filter(user=request.user).first()
    if info and (info.bio or '').strip():
        messages.info(request, 'لديك نبذة شخصية بالفعل. يمكنك تعديلها من المحرر.' if arabic
                      else 'You already have a bio. You can edit it in the builder.')
        return redirect(target)

    # write_bio calls a paid LLM provider: allow one draft per user every 30 seconds.
    from django.core.cache import cache
    cooldown_key = f'ai-bio:{request.user.pk}'
    if cache.get(cooldown_key):
        messages.info(request, 'انتظر لحظات ثم حاول مرة أخرى.' if arabic
                      else 'Please wait a few seconds before trying again.')
        return redirect(target)
    cache.set(cooldown_key, 1, 30)

    try:
        bio = (ai.write_bio(request.user, language='ar' if arabic else 'en') or '').strip()
    except Exception:
        logger.exception('write_bio failed for user %s', request.user.pk)
        bio = ''
    if not bio:
        messages.error(request, 'تعذّر كتابة النبذة الآن. حاول مرة أخرى بعد قليل.' if arabic
                       else "We couldn't write your bio just now. Please try again in a moment.")
        return redirect(target)

    info = onboarding.ensure_personal_info(request.user, arabic=arabic)
    info.bio = bio[:1500]
    info.save(update_fields=['bio'])
    activation.track(request.user, 'profile_field_added', field='bio', source='ai')
    messages.success(request, 'أضفنا نبذتك الشخصية. يمكنك تعديلها في أي وقت من المحرر.' if arabic
                     else 'Bio added. You can edit it anytime in the builder.')
    return redirect(target)


@login_required
@require_POST
def welcome_set_theme(request):
    """Switch look from the reveal bar. Only the curated, photo-free themes are allowed."""
    from core import activation, onboarding

    arabic = request.POST.get('lang') == 'ar'
    if not activation.is_editor(request.user):
        return redirect('arabic_dashboard' if arabic else 'dashboard')

    try:
        theme_id = int(request.POST.get('theme') or 0)
    except (TypeError, ValueError):
        theme_id = 0
    theme = onboarding.look_choices().filter(pk=theme_id).first()
    if theme is None:
        return redirect(onboarding.reveal_url(request.user, arabic))

    profile, _ = Profile.objects.get_or_create(user=request.user)
    previous = profile.theme.name if profile.theme else ''
    if profile.theme_id != theme.pk:
        profile.theme = theme
        profile.save(update_fields=['theme', 'updated_at'])
        activation.track(request.user, 'theme_switched', **{'from': previous, 'to': theme.name, 'via': 'reveal_bar'})
    return redirect(onboarding.reveal_url(request.user, arabic))


# ---------------------------------------------------------------------------
# Launch checklist: full-screen guided setup right after signup (core/launch.py)
# ---------------------------------------------------------------------------

def _launch_gate(request, arabic):
    """None when the user may use the launch pages, else a redirect to the dashboard."""
    from core import launch
    if launch.in_flow(request.user):
        return None
    return redirect('arabic_dashboard' if arabic else 'dashboard')


def _launch_checklist(request, arabic=False):
    from core import activation, launch, onboarding

    gate = _launch_gate(request, arabic)
    if gate:
        return gate
    user = request.user
    onboarding.ensure_default_theme(user)  # the portfolio always has a look to show

    account = getattr(user, 'user_account', None)
    was_done = bool(account and account.launch_status == 'done')
    launch.is_active(user)  # brings older accounts in, and finishes any that already have 100 XP
    state = launch.progress(user, arabic)
    just_finished = state['ready'] and not was_done  # reached 100 XP since the last visit (steps done elsewhere count)

    celebrate = None
    done_key = request.GET.get('done')
    if done_key in launch.STEPS and state['done'][done_key]:
        celebrate = next(step for step in state['steps'] if step['key'] == done_key)
    activation.track(user, 'launch_viewed', done=state['done_count'], xp=state['xp'],
                     celebrate=done_key if celebrate else '')
    # After a step the XP bar grows from where it was.
    start_xp = state['xp'] - celebrate['xp'] if celebrate else state['xp']

    return render(request, 'launch/checklist.html', {
        'is_arabic_page': arabic,
        'launch': state,
        'celebrate': celebrate,
        # The 100 XP moment: the step that got them there, or finishing it elsewhere.
        'celebrate_ready': state['ready'] and bool(celebrate or just_finished),
        'start_xp': start_xp,
        'start_percent': launch.percent(start_xp),
        'first_name': user.first_name or user.username,
        'portfolio_host': request.get_host().split(':')[0].replace('www.', ''),
        'launched_url': launch.launched_url(user, arabic),
        'dashboard_url': reverse('arabic_dashboard' if arabic else 'dashboard'),
        'publish_url': reverse('arabic_payment' if arabic else 'payment') + '?ra=live',
        'skip_url': reverse('launch_skip'),
    })


@login_required
def launch_view(request):
    return _launch_checklist(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_launch_view(request):
    return _launch_checklist(request, arabic=True)


@login_required
@require_POST
def launch_skip(request):
    """"Skip for now": the dashboard stops sending them to the checklist for this session."""
    from core import activation, launch
    launch.skip_now(request)
    activation.track(request.user, 'launch_skipped', done=sum(launch.step_status(request.user).values()))
    return redirect('arabic_dashboard' if request.POST.get('lang') == 'ar' else 'dashboard')


def _launch_personal(request, arabic=False):
    from builder.forms import PersonalInfoForm
    from core import launch, onboarding

    gate = _launch_gate(request, arabic)
    if gate:
        return gate
    user = request.user
    info = PersonalInfo.objects.filter(user=user).first()
    profile, _ = Profile.objects.get_or_create(user=user)
    errors = {}

    if request.method == 'POST':
        was_done = launch.step_status(user)['personal']
        form = PersonalInfoForm(request.POST, request.FILES)
        picture = request.FILES.get('picture')
        if picture and picture.size > launch.MAX_PHOTO_BYTES:
            form.add_error('picture', 'too large')
        if form.is_valid():
            data = form.cleaned_data
            fields = {
                'full_name': data['fullname'].strip()[:254],
                'title': data['title'].strip()[:500],
                'title_confirmed': True,  # this step asks for the title: saving it is choosing it
                'bio': (data.get('bio') or '').strip()[:1500],
                'booking_url': (data.get('booking_url') or '')[:500],
            }
            if info:
                for name, value in fields.items():
                    setattr(info, name, value)
                info.save(update_fields=list(fields))
            else:
                # The public contact email / phone are left for the builder: not asked here.
                PersonalInfo.objects.create(user=user, email='', phone='', **fields)
            if data.get('picture'):
                profile.picture = data['picture']
                profile.save(update_fields=['picture', 'updated_at'])
            return redirect(launch.complete_step(user, 'personal', arabic, was_done=was_done))
        errors = {field: launch.field_error(field, arabic)
                  for field in form.errors if field in launch.FIELD_ERRORS}
        values = {key: request.POST.get(key, '') for key in ('fullname', 'title', 'bio', 'booking_url')}
    else:
        initial = onboarding.personal_initial(user, info, arabic)
        values = {key: initial.get(key) or '' for key in ('fullname', 'title', 'bio', 'booking_url')}

    return render(request, 'launch/personal.html', {
        'is_arabic_page': arabic,
        'step': launch.step_header('personal', arabic, user),
        'values': values,
        'errors': errors,
        'photo_url': profile.picture.url if profile.picture else '',
        'title_suggestions': launch.TITLE_SUGGESTIONS['ar' if arabic else 'en'],
    })


@login_required
def launch_personal_view(request):
    return _launch_personal(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_launch_personal_view(request):
    return _launch_personal(request, arabic=True)


def _launch_project(request, arabic=False):
    from core import launch, onboarding

    gate = _launch_gate(request, arabic)
    if gate:
        return gate
    user = request.user
    onboarding.ensure_default_theme(user)
    existing = list(Project.objects.filter(user=user).order_by('order', 'id')[:6])
    rows = []

    if request.method == 'POST':
        has_links = any((url or '').strip() for url in request.POST.getlist('url'))
        if existing and not has_links:
            return redirect(launch.complete_step(user, 'project', arabic, was_done=True))
        thumbnails, bad_thumbnails = launch.posted_thumbnails(request.FILES, onboarding.MAX_LINKS)
        if bad_thumbnails:
            # Save nothing: a refused image would otherwise be dropped without the user noticing.
            rows = _posted_link_rows(request, {}, arabic)
            for i in bad_thumbnails:
                if i < len(rows):
                    rows[i]['error'] = launch.field_error('thumbnail', arabic)
        else:
            created, row_errors = onboarding.create_projects_from_links(
                user, request.POST, arabic=arabic, source='launch', thumbnails=thumbnails,
            )
            if created or (existing and has_links and not row_errors):  # nothing new: all were already added
                return redirect(launch.complete_step(user, 'project', arabic, was_done=bool(existing)))
            rows = _posted_link_rows(request, row_errors, arabic)
            if not has_links:
                rows = []
                messages.error(request, 'الصق رابط فيديو واحدًا على الأقل.' if arabic else 'Paste at least one video link.')

    return render(request, 'launch/project.html', {
        'is_arabic_page': arabic,
        'step': launch.step_header('project', arabic, user),
        'rows': rows,
        'existing': existing,
        'max_links': onboarding.MAX_LINKS,
        'preview_link_url': reverse('welcome_preview_link'),
    })


@login_required
def launch_project_view(request):
    return _launch_project(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_launch_project_view(request):
    return _launch_project(request, arabic=True)


def _launch_skills(request, arabic=False):
    from core import launch

    gate = _launch_gate(request, arabic)
    if gate:
        return gate
    user = request.user
    selected = [skill.name for skill in Skill.objects.filter(user=user).order_by('id')]
    error = ''

    if request.method == 'POST':
        was_done = bool(selected)
        custom = request.POST.get('custom_skills', '').split(',')
        names = launch.clean_skill_names(request.POST.getlist('skills') + custom)
        if names:
            launch.save_skills(user, names)
            return redirect(launch.complete_step(user, 'skills', arabic, was_done=was_done))
        selected = []
        error = launch.field_error('skills', arabic)

    groups, extras = launch.skill_groups(selected, arabic)
    return render(request, 'launch/skills.html', {
        'is_arabic_page': arabic,
        'step': launch.step_header('skills', arabic, user),
        'groups': groups,
        'extras': extras,
        'error': error,
        'max_skills': launch.MAX_SKILLS,
        'max_length': launch.MAX_SKILL_LENGTH,
    })


@login_required
def launch_skills_view(request):
    return _launch_skills(request, arabic=False)


@login_required(login_url='arabic_signin')
def arabic_launch_skills_view(request):
    return _launch_skills(request, arabic=True)


@login_required(login_url='arabic_signin')
def heard_about_view(request):
    """Arabic-only, one-question survey ("how did you hear about us?") worth 25 XP. Linked from /manage/."""
    from core import survey

    done_url = reverse('arabic_heard_about')
    if request.method == 'POST':
        response, awarded = survey.save(request.user, request.POST.get('source', ''), request.POST.get('detail', ''))
        if response is None:
            messages.error(request, 'اختر إجابة من القائمة.')
            return redirect(done_url)
        return redirect(done_url + ('?done=1' if awarded else ''))

    response = survey.existing(request.user)
    return render(request, 'launch/heard_about.html', {
        'is_arabic_page': True,
        'options': survey.options(),
        'response': response,
        'answer_label': survey.LABELS.get(response.source, '') if response else '',
        'celebrate': bool(response) and request.GET.get('done') == '1',
        'xp': survey.XP,
        'max_detail': survey.MAX_DETAIL,
        'close_url': reverse('arabic_dashboard'),
    })


def email_unsubscribe(request, token):
    """One-click unsubscribe from onboarding nudge emails (signed link, no login)."""
    from django.core import signing
    from django.http import Http404
    try:
        user_id = signing.loads(token, salt='nudge-unsub')
    except signing.BadSignature:
        raise Http404
    user = get_object_or_404(CustomUser, pk=user_id)
    if request.method == 'POST':
        UserAccount.objects.update_or_create(user=user, defaults={'email_opt_out': True})
        return render(request, 'onboarding/unsubscribe.html', {'done': True})
    return render(request, 'onboarding/unsubscribe.html', {'done': False, 'token': token})


@login_required
def client_dashboard_view(request):
    """Client dashboard with hiring entry point and a manage-reviews link."""
    if not _is_client_account(request.user):
        return redirect('dashboard')
    return render(request, 'dashboard/client_dashboard.html', _client_dashboard_context(request))


@login_required(login_url='arabic_signin')
def arabic_client_dashboard_view(request):
    """Arabic twin of the client dashboard."""
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard')
    context = _client_dashboard_context(request, arabic=True)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_client_dashboard.html', context)


@login_required
def client_videos_view(request):
    """Explore editing styles: real videos from Skillifly editors, filterable by format and style."""
    if not _is_client_account(request.user):
        return redirect('dashboard')
    return render(request, 'dashboard/client_videos.html', _client_videos_context(request))


@login_required(login_url='arabic_signin')
def arabic_client_videos_view(request):
    """Arabic twin of the video explorer."""
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard')
    context = _client_videos_context(request, arabic=True)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_client_videos.html', context)


@login_required
@require_POST
def client_request_service_notify(request):
    """Join the waiting list for "Request a service" (coming soon). Recorded once per client."""
    from core import activation
    arabic = request.POST.get('lang') == 'ar'
    target = 'arabic_client_dashboard' if arabic else 'client_dashboard'
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard' if arabic else 'dashboard')
    if not ActivationEvent.objects.filter(user=request.user, name='service_request_interest').exists():
        activation.track(request.user, 'service_request_interest')
    messages.success(request, 'تمام، سنبلغك أول ما تصبح الخدمة متاحة. +10 نقاط في مكافآتك.' if arabic
                     else "You're on the list, and +10 points went to your rewards. We'll tell you the moment it's live.")
    return redirect(reverse(target) + '#request-service')


def _client_rewards(request, arabic=False):
    """GET shows Skillifly Rewards; POST claims points for a service the client finished with an editor."""
    from core import client_hub as ch, rewards

    page_name = 'arabic_client_rewards' if arabic else 'client_rewards'
    errors, posted = {}, {}
    if request.method == 'POST':
        posted = {k: request.POST.get(k, '').strip() for k in ('editor_handle', 'title', 'amount')}
        editor = ch.find_editor(posted['editor_handle'])
        if editor is None:
            errors['editor_handle'] = ('اكتب اسم المستخدم الخاص بمحرر على سكيليفلاي.' if arabic
                                       else 'Type the username of an editor on Skillifly.')
        if len(posted['title']) < 5:
            errors['title'] = 'اكتب ما الذي نفّذه المحرر لك.' if arabic else 'Say what the editor made for you.'
        amount = None
        if posted['amount']:
            digits = posted['amount'].replace(',', '')
            if digits.isdigit() and int(digits) < 10_000_000:
                amount = int(digits)
            else:
                errors['amount'] = 'اكتب المبلغ بالأرقام فقط.' if arabic else 'Numbers only, please.'
        if ClientService.objects.filter(client=request.user, status='pending').count() >= 3:
            errors['limit'] = ('لديك 3 طلبات قيد المراجعة. انتظر حتى نؤكدها.' if arabic
                               else 'You have 3 claims waiting. We will confirm them first.')
        if not errors:
            ClientService.objects.create(client=request.user, editor=editor, title=posted['title'][:200],
                                         amount=amount, status='pending', logged_by=request.user)
            messages.success(request, 'وصلنا! سنضيف النقاط بعد التأكد من الخدمة مع المحرر.' if arabic
                             else "Got it! We'll add the points once we confirm the service with the editor.")
            return redirect(reverse(page_name) + '#history')

    rewards.sync(request.user)
    claims = list(ClientService.objects.filter(client=request.user).exclude(status='confirmed')
                  .select_related('editor').order_by('-created_at')[:10])
    return render(request, 'dashboard/arabic_client_rewards.html' if arabic else 'dashboard/client_rewards.html', {
        'rw': rewards.summary(request.user, arabic),
        'history': rewards.ledger(request.user, arabic)[:30],
        'claims': claims,
        'errors': errors,
        'posted': posted,
        'points_per_service': rewards.POINTS_PER_SERVICE,
        'is_arabic_page': arabic,
    }, status=400 if errors else 200)


@login_required
def client_rewards_view(request):
    """Skillifly Rewards: points, "3 services, the 3rd on us", tiers and badges."""
    if not _is_client_account(request.user):
        return redirect('dashboard')
    return _client_rewards(request)


@login_required(login_url='arabic_signin')
def arabic_client_rewards_view(request):
    """Arabic twin of Skillifly Rewards."""
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard')
    return _client_rewards(request, arabic=True)


@login_required
def client_free_edit_view(request):
    """Spend a free edit from the Skillifly team on any editor, and follow its progress."""
    if not _is_client_account(request.user):
        return redirect('dashboard')
    return _client_free_edit(request)


@login_required(login_url='arabic_signin')
def arabic_client_free_edit_view(request):
    """Arabic twin of the free-edit page."""
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard')
    return _client_free_edit(request, arabic=True)


@login_required
def client_reviews_view(request):
    """Page listing the reviews the client submitted to editors."""
    if not _is_client_account(request.user):
        return redirect('dashboard')
    return render(request, 'dashboard/client_reviews.html', _client_reviews_context(request))


@login_required(login_url='arabic_signin')
def arabic_client_reviews_view(request):
    """Arabic twin of the client reviews page."""
    if not _is_client_account(request.user):
        return redirect('arabic_dashboard')
    context = _client_reviews_context(request)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_client_reviews.html', context)


def _is_client_account(user):
    account = getattr(user, 'user_account', None)
    return bool(account and account.account_type == 'client')


def _is_school_admin_account(user):
    account = getattr(user, 'user_account', None)
    return bool(account and account.account_type == 'school_admin')


def _school_admin_dashboard_context(request):
    user = request.user
    account = getattr(user, 'user_account', None)
    school = account.school if account else None
    students_count = school.students.count() if school else 0
    school_admins = []
    admins_count = 0
    if school:
        school_admins = list(
            UserAccount.objects.filter(school=school, account_type='school_admin')
            .select_related('user')
            .order_by('created_at')
        )
        admins_count = len(school_admins)
    return {
        'school': school,
        'students_count': students_count,
        'school_admins': school_admins,
        'admins_count': admins_count,
        'is_arabic_page': False,
    }


def _arabic_school_admin_dashboard_context(request):
    ctx = _school_admin_dashboard_context(request)
    ctx['is_arabic_page'] = True
    return ctx


@login_required
def school_admin_dashboard_view(request):
    """School admin dashboard — shows school info and student count."""
    if not _is_school_admin_account(request.user):
        return redirect('dashboard')
    account = getattr(request.user, 'user_account', None)
    if not account or not account.school:
        return redirect('school_admin_choose_school')
    return render(request, 'dashboard/school_admin_dashboard.html', _school_admin_dashboard_context(request))


@login_required(login_url='arabic_signin')
def arabic_school_admin_dashboard_view(request):
    """Arabic twin of the school admin dashboard."""
    if not _is_school_admin_account(request.user):
        return redirect('arabic_dashboard')
    account = getattr(request.user, 'user_account', None)
    if not account or not account.school:
        return redirect('arabic_school_admin_choose_school')
    context = _arabic_school_admin_dashboard_context(request)
    return render(request, 'dashboard/arabic_school_admin_dashboard.html', context)


@login_required(login_url='signin')
def my_school_stats_view(request):
    """Logged-in school student sees their comments, ratings, and average-rating chart."""
    user = request.user
    student = SchoolStudent.objects.filter(user=user).select_related('school').first()
    if not student:
        messages.info(request, 'You are not enrolled in any school.')
        return redirect('dashboard')

    school = student.school
    my_projects = Project.objects.filter(user=user).order_by('id')
    project_ids = list(my_projects.values_list('id', flat=True))

    # ── Ratings per video ──
    video_stats = []
    for p in my_projects:
        avg = p.school_video_ratings.aggregate(a=Avg('value'))['a']
        count = p.school_video_ratings.count()
        video_stats.append({
            'project': p,
            'avg': round(float(avg), 1) if avg else 0,
            'count': count,
        })

    overall_avg = SchoolVideoRating.objects.filter(
        project__user=user
    ).aggregate(a=Avg('value'))['a']

    # ── Comments ──
    comments = SchoolVideoComment.objects.filter(
        project_id__in=project_ids
    ).order_by('-created_at')[:50]

    # ── Chart data: average rating grouped by date ──
    from django.db.models.functions import TruncDate
    daily_ratings = (
        SchoolVideoRating.objects
        .filter(project__user=user)
        .annotate(date=TruncDate('created_at'))
        .values('date')
        .annotate(avg_value=Avg('value'), total=Count('id'))
        .order_by('date')
    )
    chart_labels = [r['date'].strftime('%b %d') for r in daily_ratings]
    chart_avgs = [round(float(r['avg_value']), 2) for r in daily_ratings]
    chart_counts = [r['total'] for r in daily_ratings]

    # ── Rating distribution (1-5 stars) ──
    distribution = (
        SchoolVideoRating.objects
        .filter(project__user=user)
        .values('value')
        .annotate(cnt=Count('id'))
        .order_by('value')
    )
    dist_map = {r['value']: r['cnt'] for r in distribution}
    rating_distribution = [dist_map.get(i, 0) for i in range(1, 6)]
    total_ratings = sum(rating_distribution)

    # ── Student-level ratings ──
    student_ratings = student.ratings.order_by('-created_at')[:20]
    student_avg = student.average_rating()

    context = {
        'school': school,
        'student': student,
        'video_stats': video_stats,
        'overall_avg': round(float(overall_avg), 1) if overall_avg else 0,
        'total_video_ratings': SchoolVideoRating.objects.filter(project__user=user).count(),
        'comments': comments,
        'total_comments': comments.count(),
        'chart_labels': chart_labels,
        'chart_avgs': chart_avgs,
        'chart_counts': chart_counts,
        'rating_distribution': rating_distribution,
        'total_ratings': total_ratings,
        'student_ratings': student_ratings,
        'student_avg': round(float(student_avg), 1) if student_avg else 0,
        'student_ratings_count': student.ratings.count(),
        'is_arabic_page': False,
    }
    return render(request, 'dashboard/my_school_stats.html', context)


@login_required(login_url='arabic_signin')
def arabic_my_school_stats_view(request):
    """Arabic twin of the student school stats page."""
    user = request.user
    student = SchoolStudent.objects.filter(user=user).select_related('school').first()
    if not student:
        messages.info(request, 'أنت غير مسجل في أي مدرسة.')
        return redirect('arabic_dashboard')

    school = student.school
    my_projects = Project.objects.filter(user=user).order_by('id')
    project_ids = list(my_projects.values_list('id', flat=True))

    video_stats = []
    for p in my_projects:
        avg = p.school_video_ratings.aggregate(a=Avg('value'))['a']
        count = p.school_video_ratings.count()
        video_stats.append({
            'project': p,
            'avg': round(float(avg), 1) if avg else 0,
            'count': count,
        })

    overall_avg = SchoolVideoRating.objects.filter(
        project__user=user
    ).aggregate(a=Avg('value'))['a']

    comments = SchoolVideoComment.objects.filter(
        project_id__in=project_ids
    ).order_by('-created_at')[:50]

    from django.db.models.functions import TruncDate
    daily_ratings = (
        SchoolVideoRating.objects
        .filter(project__user=user)
        .annotate(date=TruncDate('created_at'))
        .values('date')
        .annotate(avg_value=Avg('value'), total=Count('id'))
        .order_by('date')
    )
    chart_labels = [r['date'].strftime('%b %d') for r in daily_ratings]
    chart_avgs = [round(float(r['avg_value']), 2) for r in daily_ratings]
    chart_counts = [r['total'] for r in daily_ratings]

    distribution = (
        SchoolVideoRating.objects
        .filter(project__user=user)
        .values('value')
        .annotate(cnt=Count('id'))
        .order_by('value')
    )
    dist_map = {r['value']: r['cnt'] for r in distribution}
    rating_distribution = [dist_map.get(i, 0) for i in range(1, 6)]
    total_ratings = sum(rating_distribution)

    student_ratings = student.ratings.order_by('-created_at')[:20]
    student_avg = student.average_rating()

    context = {
        'school': school,
        'student': student,
        'video_stats': video_stats,
        'overall_avg': round(float(overall_avg), 1) if overall_avg else 0,
        'total_video_ratings': SchoolVideoRating.objects.filter(project__user=user).count(),
        'comments': comments,
        'total_comments': comments.count(),
        'chart_labels': chart_labels,
        'chart_avgs': chart_avgs,
        'chart_counts': chart_counts,
        'rating_distribution': rating_distribution,
        'total_ratings': total_ratings,
        'student_ratings': student_ratings,
        'student_avg': round(float(student_avg), 1) if student_avg else 0,
        'student_ratings_count': student.ratings.count(),
        'is_arabic_page': True,
    }
    return render(request, 'dashboard/arabic_my_school_stats.html', context)


def _client_reviews_context(request):
    reviews = (
        ClientReview.objects.filter(reviewer=request.user)
        .select_related('user', 'user__personal_info')
        .order_by('-created_at')
    )
    return {
        'reviews': reviews,
        'reviews_count': reviews.count(),
        'reviewed_editors_count': reviews.values('user_id').distinct().count(),
    }


def _client_editor_cards(arabic=False):
    """Showcased editors, best rated first, with what the client pages show beside their videos."""
    from core import client_hub as ch
    cards = ch.editor_extras(_build_editor_cards(_showcased_editors()))
    cards.sort(key=_by_rating)
    return cards


def _client_free_edit_summary(user, arabic=False):
    """Free edits the client can spend now, plus the jobs already under way."""
    from core import client_hub as ch
    usable = list(ch.usable_free_edits(user))
    active = list(
        FreeEdit.objects.filter(client=user, status__in=('requested', 'in_progress', 'delivered'))
        .select_related('editor', 'editor__personal_info')
        .order_by('-requested_at')[:3]
    )
    for g in active:
        g.steps = ch.progress_steps(g, arabic)
        g.editor_name = _person_name(g.editor) if g.editor else ''
    return {
        'free_edits_left': len(usable),
        'free_edit_is_reward': any(g.source == 'loyalty' for g in usable),
        'free_edit_expires': next((g.expires_at for g in usable if g.expires_at), None),
        'free_edit_jobs': active,
    }


def _person_name(user):
    info = getattr(user, 'personal_info', None)
    return (info.full_name if info and info.full_name else '') or user.get_full_name() or user.username


def _client_dashboard_context(request, arabic=False):
    from core import client_hub as ch, rewards
    rewards.sync(request.user)
    reviews = ClientReview.objects.filter(reviewer=request.user)
    recent_reviews = list(
        reviews.select_related('user', 'user__personal_info').order_by('-created_at')[:3]
    )
    given_avg = reviews.aggregate(avg=Avg('rating'))['avg']
    cards = _client_editor_cards(arabic)
    feed = ch.video_feed(cards, arabic)
    reel_count = sum(1 for v in feed if v['format'] == 'reel')
    with_thumb = [v for v in feed if v['thumb']]
    # Hero collage: one vertical video and two horizontal ones, from different editors where possible.
    hero = ([v for v in with_thumb if v['format'] == 'reel'][:1]
            + [v for v in with_thumb if v['format'] == 'long'][:2])
    # The dashboard is a shop window: only videos with a real thumbnail, one per editor first
    # (feed is already dealt one editor at a time, best rated first).
    spotlight, seen = [], set()
    for v in with_thumb:
        if v['editor']['username'] not in seen:
            seen.add(v['editor']['username'])
            spotlight.append(v)
    spotlight += [v for v in with_thumb if v not in spotlight]
    spotlight = spotlight[:8] or feed[:8]
    return {
        'rw': rewards.summary(request.user, arabic),
        'hero_videos': hero,
        'editor_faces': [c for c in cards if c['avatar']][:4],
        'service_waitlisted': ActivationEvent.objects.filter(
            user=request.user, name='service_request_interest').exists(),
        'reviews_count': reviews.count(),
        'reviewed_editors_count': reviews.values('user_id').distinct().count(),
        'avg_rating_given': round(float(given_avg), 1) if given_avg else None,
        'recent_reviews': recent_reviews,
        'featured_editors': cards[:5],
        'editors_count': len(cards),
        'rated_count': sum(1 for c in cards if c['avg_rating']),
        'videos_count': len(feed),
        'reel_count': reel_count,
        'long_count': len(feed) - reel_count,
        'top_styles': ch.style_counts(feed, arabic)[:4],
        'spotlight_videos': spotlight,
        'player_videos': _player_payload(spotlight + [v for v in hero if v not in spotlight], request.user, arabic),
        **_client_free_edit_summary(request.user, arabic),
    }


def _player_payload(videos, user, arabic=False):
    """What the video player modal needs for each card on the page (rendered with json_script)."""
    from core import client_hub as ch
    can_free_edit = ch.usable_free_edits(user).exists()
    explore = reverse('arabic_client_videos' if arabic else 'client_videos')
    free_edit = reverse('arabic_client_free_edit' if arabic else 'client_free_edit')
    out = {}
    for v in videos:
        e = v['editor']
        out[str(v['id'])] = {
            'title': v['title'],
            'format': v['format'],
            'styles': v['style_labels'],
            'embed': v['embed'],
            'link': v['link'],
            'thumb': v['thumb'],
            'editor': {
                'name': e['name'],
                'username': e['username'],
                'avatar': e['avatar'],
                'initial': e['initial'],
                'rating': e['avg_rating'],
                'reviews': e['rating_count'],
                'portfolio': e['portfolio_url'],
                'hire': e['booking_url'] or '',
                'more': explore + '?' + urlencode({'editor': e['username']}),
                'free_edit': (free_edit + '?' + urlencode({'editor': e['username']})) if can_free_edit else '',
            },
        }
    return out


def _client_videos_context(request, arabic=False):
    """The video explorer: every showcased editor's work, filtered by format, style and editor."""
    from django.core.paginator import Paginator
    from core import client_hub as ch

    fmt = request.GET.get('format', '')
    fmt = fmt if fmt in ch.FORMATS else ''
    style = request.GET.get('style', '')
    style = style if style in ch.STYLE_KEYS else ''
    editor = request.GET.get('editor', '').strip()

    cards = _client_editor_cards(arabic)
    editor_card = next((c for c in cards if c['username'] == editor), None)
    if editor_card is None:
        editor = ''
    feed = ch.video_feed(cards, arabic)

    def link(**changes):
        params = {'format': fmt, 'style': style, 'editor': editor, **changes}
        query = urlencode({k: v for k, v in params.items() if v})
        return '?' + query if query else '?'

    format_tabs = [
        {'key': key, 'count': len(ch.filter_feed(feed, key, style, editor)), 'href': link(format=key), 'on': fmt == key}
        for key in ('', 'reel', 'long')
    ]
    in_format = ch.filter_feed(feed, fmt, '', editor)
    style_chips = [{'key': '', 'label': '', 'icon': 'layout-grid', 'count': len(in_format),
                    'href': link(style=''), 'on': not style}]
    for s in ch.style_counts(in_format, arabic):
        style_chips.append({**s, 'href': link(style=s['key']), 'on': style == s['key']})
    if style and not any(c['on'] for c in style_chips):
        style = ''
        style_chips[0]['on'] = True

    shown = ch.filter_feed(in_format, '', style)
    page = Paginator(shown, ch.PAGE_SIZE).get_page(request.GET.get('page'))
    return {
        'videos': page.object_list,
        'page': page,
        'prev_href': link(page=page.previous_page_number()) if page.has_previous() else '',
        'next_href': link(page=page.next_page_number()) if page.has_next() else '',
        'shown_count': len(shown),
        'videos_count': len(feed),
        'editors_count': len(cards),
        'f_format': fmt,
        'f_style': style,
        'f_style_label': ch.style_label(style, arabic) if style else '',
        'editor_card': editor_card,
        'clear_editor_href': link(editor=''),
        'clear_all_href': '?',
        'format_tabs': format_tabs,
        'style_chips': style_chips,
        'player_videos': _player_payload(page.object_list, request.user, arabic),
        'free_edits_left': ch.usable_free_edits(request.user).count(),
    }


def _http_url(value):
    """``value`` when it is a valid http(s) URL, else ''. Guards links we render back to people."""
    from django.core.validators import URLValidator
    from django.core.exceptions import ValidationError
    value = (value or '').strip()
    if not value:
        return ''
    try:
        URLValidator(schemes=['http', 'https'])(value)
    except ValidationError:
        return ''
    return value


def _client_free_edit(request, arabic=False):
    """GET shows the free-edit page; POST spends a free edit or withdraws a request."""
    from core import client_hub as ch

    page_name = 'arabic_client_free_edit' if arabic else 'client_free_edit'
    template = 'dashboard/arabic_client_free_edit.html' if arabic else 'dashboard/client_free_edit.html'
    errors, posted = {}, {}

    if request.method == 'POST':
        if request.POST.get('action') == 'withdraw':
            if ch.withdraw(request.user, request.POST.get('id')):
                messages.success(request, 'سحبنا طلبك، والتعديل المجاني رجع لرصيدك.' if arabic
                                 else 'Request withdrawn. The free edit is back in your account.')
            return redirect(page_name)

        posted = {k: request.POST.get(k, '').strip() for k in ('editor', 'editor_handle', 'video_format', 'brief', 'footage_url')}
        handle = posted['editor_handle'] or posted['editor']
        editor = ch.find_editor(handle)
        if editor is None:
            errors['editor'] = ('اختر محررًا، أو اكتب اسم مستخدم محرر موجود على سكيليفلاي.' if arabic
                                else 'Pick an editor, or type the username of an editor on Skillifly.')
        if posted['video_format'] not in ch.FORMATS:
            errors['video_format'] = 'اختر نوع الفيديو.' if arabic else 'Choose the kind of video.'
        if len(posted['brief']) < ch.BRIEF_MIN:
            errors['brief'] = (f'اكتب {ch.BRIEF_MIN} حرفًا على الأقل: ما الفيديو، ولمن، وما المطلوب منه.' if arabic
                               else f'Write at least {ch.BRIEF_MIN} characters: what the video is, who it is for, and what it should do.')
        footage = _http_url(posted['footage_url'])
        if posted['footage_url'] and not footage:
            errors['footage_url'] = ('الصق رابطًا كاملًا يبدأ بـ https://' if arabic
                                     else 'Paste a full link that starts with https://')
        if not errors:
            grant = ch.redeem(request.user, editor, posted['video_format'], posted['brief'][:4000], footage)
            if grant is None:
                messages.error(request, 'ليس لديك تعديل مجاني متاح الآن.' if arabic
                               else 'You have no free edit left to use.')
            else:
                messages.success(request, f'تم إرسال طلبك مع @{editor.username}. فريق سكيليفلاي سيتواصل معك قريبًا.' if arabic
                                 else f'Request sent for @{editor.username}. The Skillifly team will be in touch shortly.')
            return redirect(reverse(page_name) + '#requests')

    usable = list(ch.usable_free_edits(request.user))
    history = list(
        FreeEdit.objects.filter(client=request.user).exclude(status='available')
        .select_related('editor', 'editor__personal_info').order_by('-updated_at')
    )
    expired = [g for g in FreeEdit.objects.filter(client=request.user, status='available') if g.is_expired]
    for g in history:
        g.steps = ch.progress_steps(g, arabic)
        g.editor_name = _person_name(g.editor) if g.editor else ''
        g.status_ar = ch.STATUS_AR.get(g.status, g.status)

    cards = _client_editor_cards(arabic)
    chosen = posted.get('editor_handle') or posted.get('editor') or request.GET.get('editor', '').strip().lstrip('@')
    listed = {c['username'] for c in cards}
    return render(request, template, {
        'free_edits_left': len(usable),
        'free_edit_expires': next((g.expires_at for g in usable if g.expires_at), None),
        'history': history,
        'expired_count': len(expired),
        'editors': cards,
        'chosen_editor': chosen if chosen in listed else '',
        'chosen_handle': chosen if chosen and chosen not in listed else '',
        'posted': posted,
        'errors': errors,
        'brief_min': ch.BRIEF_MIN,
        'is_arabic_page': arabic,
    }, status=400 if errors else 200)


# ------------------------------------------------------------------
# "Hire an editor" directory
# ------------------------------------------------------------------
# The directory deliberately lists exactly the portfolios the /examples/
# gallery shows (Showcase rows), so the two surfaces never disagree about who
# is available to hire. The only addition to the shared card is the average
# client rating.

def _showcased_editors():
    """The active showcases that back the /examples/ gallery."""
    return (
        Showcase.published()
        .select_related(
            'profile__user__personal_info',
            'profile__user__user_account',
            'profile__theme',
        )
        .prefetch_related('profile__user__skills')
    )


def _hire_link(info, phone=''):
    """A usable booking/contact link for a card, or None.

    ``booking_url`` is free text typed by the user, and in practice it holds
    three different things: real URLs, bare phone numbers (the builder used to
    prefix those with ``https://``, producing dead links like
    ``https://01018344501``) and half-typed hosts such as ``https://Mm``.
    Normalise all of it here so the Hire CTA never points at a broken page:
    phone numbers become WhatsApp links, whitespace is stripped, and anything
    without a real host falls back to the editor's phone and then their email.
    """
    raw = (getattr(info, 'booking_url', '') or '').strip()
    value = re.sub(r'\s+', '', raw)

    if value:
        # Strip any scheme so a number saved as "https://010…" is still a number.
        bare = re.sub(r'^[a-z][a-z0-9+.\-]*://', '', value, flags=re.I)
        if re.fullmatch(r'[+\d().\-]+', bare):
            digits = re.sub(r'\D', '', bare)
            if len(digits) >= 7:
                return 'https://wa.me/' + digits
        elif '.' in bare.split('/')[0]:
            if not re.match(r'^[a-z][a-z0-9+.\-]*://', value, re.I):
                value = 'https://' + value
            parsed = urlsplit(value)
            if parsed.scheme in ('http', 'https') and re.fullmatch(
                r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9-]+)+',
                parsed.hostname or '', re.I
            ):
                return value

    digits = re.sub(r'\D', '', phone or '')
    if len(digits) >= 7:
        return 'https://wa.me/' + digits
    if info is not None and getattr(info, 'email', ''):
        return 'mailto:%s' % info.email
    return None


def _build_editor_cards(showcases):
    """Attach ratings, skills and the booking link to each showcased portfolio.

    Everything is resolved with three bulk queries rather than per-editor
    lookups, so the directory stays cheap as the gallery grows.
    """
    showcases = list(showcases)
    if not showcases:
        return []

    user_ids = [s.profile.user_id for s in showcases]

    rating_map = {}
    for row in (
        ClientReview.objects.filter(user_id__in=user_ids)
        .values('user_id')
        .annotate(avg=Avg('rating'), total=Count('id'))
    ):
        rating_map[row['user_id']] = (row['avg'] or 0, row['total'])

    skills_map = {}
    for skill in Skill.objects.filter(user_id__in=user_ids).order_by('id'):
        skills_map.setdefault(skill.user_id, []).append(skill.name)

    cards = []
    for showcase in showcases:
        user = showcase.profile.user
        info = getattr(user, 'personal_info', None)

        name = ''
        if info and info.full_name:
            name = info.full_name
        elif user.get_full_name():
            name = user.get_full_name()
        if not name:
            name = user.username

        avg, total = rating_map.get(user.id, (0.0, 0))
        cards.append({
            'showcase': showcase,
            'user': user,
            'username': user.username,
            'name': name,
            'skills': skills_map.get(user.id, []),
            'booking_url': _hire_link(info, getattr(info, 'phone', '') if info else ''),
            'views': showcase.profile.visits or 0,
            'avg_rating': round(float(avg), 1) if total else None,
            'rating_percent': (round(float(avg) / 5 * 100) if total else 0),
            'rating_count': total,
        })
    return cards


def _top_rated_editor_cards(limit=3):
    """The strongest-rated showcased editors, for the dashboard shortlist."""
    cards = _build_editor_cards(_showcased_editors())
    rated = [c for c in cards if c['avg_rating']]
    chosen = rated or cards
    chosen.sort(key=lambda c: (-(c['avg_rating'] or 0), -c['rating_count'], c['name'].lower()))
    return chosen[:limit]


# The only orderings the /hire/ directory offers.
_HIRE_SORTS = ('rating', 'views')


def _by_rating(card):
    """Sort key: rated editors first, best rated first, then most reviewed."""
    return (0 if card['avg_rating'] else 1, -(card['avg_rating'] or 0), -card['rating_count'], card['name'].lower())


def _editor_directory_context(request, arabic=False):
    """Data behind the /hire/ page: the examples gallery plus client ratings.

    Sorting is the only control the directory offers — top rated or most
    viewed. There is no free-text search and no skill filter.
    """
    sort = (request.GET.get('sort') or 'rating').strip()
    if sort not in _HIRE_SORTS:
        sort = 'rating'

    cards = _build_editor_cards(_showcased_editors())
    total_editors = len(cards)
    # The masthead always advertises the whole directory.
    total_rated = sum(1 for c in cards if c['avg_rating'])

    if sort == 'views':
        # Most portfolio views first; ratings break ties so the page stays stable.
        cards.sort(key=lambda c: (
            -c['views'],
            -(c['avg_rating'] or 0),
            -c['rating_count'],
            c['name'].lower(),
        ))
    else:  # 'rating' — rated editors first, best rated first
        cards.sort(key=_by_rating)

    return {
        'editors': cards,
        'editors_count': len(cards),
        'total_editors': total_editors,
        'total_rated': total_rated,
        'sort': sort,
        'is_arabic_page': bool(arabic),
    }


def hire_editors_view(request):
    """Client-facing talent directory: work previews, average rating, hire CTA."""
    return render(request, 'dashboard/hire_editors.html', _editor_directory_context(request))


def arabic_hire_editors_view(request):
    """Arabic twin of the hire-an-editor directory."""
    return render(
        request,
        'dashboard/arabic_hire_editors.html',
        _editor_directory_context(request, arabic=True),
    )


def _dashboard_context(request):
    """Shared dashboard context used by both English and Arabic variants."""
    profile, created = Profile.objects.select_related('user', 'theme__category').get_or_create(user=request.user)
    
    # Calculate subscription days left
    payment = UserPayment.objects.filter(user=request.user, status='paid').last()
    days_left = 0
    
    if payment and payment.subscription:
        remaining = payment.expiration_date - timezone.now()
        days_left = max(0, remaining.days)
        
    portfolio_url = request.build_absolute_uri(f'/{request.user.username}/')

    # Client reviews — link to share with clients + count of reviews received
    review_link = request.build_absolute_uri(f'/review/{request.user.username}/')
    reviews_count = request.user.reviews.count()
    
    has_active_payment = payment is not None and payment.is_active

    # Fetch site settings for the banner
    from .models import SiteSettings
    site_settings = SiteSettings.objects.first()
    if not site_settings:
        # Create default settings if none exist
        site_settings = SiteSettings.objects.create()

    # Ensure visibility is synced with subscription status
    if not has_active_payment and profile.is_public:
        profile.is_public = False
        profile.save()

    # Check if we need to show the category notification
    show_category_notification = request.session.pop('show_category_notification', False)

    # --- Dashboard redesign context (additive) -------------------------------
    projects_count = request.user.projects.count()
    skills_count = request.user.skills.count()
    has_personal_info = hasattr(request.user, 'personal_info')

    seo_obj = getattr(request.user, 'seo_settings', None)
    seo_configured = bool(
        seo_obj and (seo_obj.meta_title or seo_obj.meta_description or seo_obj.og_image)
    )

    domain_obj = getattr(request.user, 'custom_domain', None)
    has_custom_domain = bool(domain_obj and domain_obj.domain)

    subscription_days = payment.subscription.days if (payment and payment.subscription) else 0
    if subscription_days >= 365:
        plan_name = 'Annual Pro'
        plan_name_ar = 'برو سنوي'
    elif subscription_days > 0:
        plan_name = 'Monthly Pro'
        plan_name_ar = 'برو شهري'
    else:
        plan_name = 'Free'
        plan_name_ar = 'مجاني'

    plan_state = 'active' if has_active_payment else ('expired' if payment else 'free')
    # The bar and "X of Y days" cover the whole window, including days carried over
    # from a plan that was still running when this one was bought.
    window_days = payment.total_days if (payment and payment.subscription) else 0
    plan_progress = (
        min(100, round((days_left / window_days) * 100)) if window_days else 0
    )

    # First-run state: the onboarding switch is on, the editor has no project yet and
    # is on the free plan (an expired payer must still see billing).
    from core import activation, launch, onboarding, video_access
    arabic_ctx = request.path.startswith('/ar/')
    is_first_run = (
        onboarding.onboarding_enabled() and projects_count == 0 and plan_state == 'free'
        and activation.is_editor(request.user)
    )
    if launch.in_flow(request.user):
        welcome_url = launch.step_url('project', arabic_ctx)  # launch users add videos on its page
    else:
        welcome_url = onboarding.welcome_url(arabic_ctx, **{'from': 'dashboard_card'})

    if (timezone.now() - request.user.date_joined).days < 14:
        activation.track(request.user, 'dashboard_viewed', projects=projects_count, first_run=is_first_run)

    next_step = None
    if activation.is_editor(request.user) and not is_first_run:
        next_step = onboarding.next_step(request.user, projects_count, arabic=arabic_ctx)

    # Projects first: the video is the one thing that makes the portfolio real.
    checklist_items = [
        {'key': 'projects', 'done': projects_count > 0},
        {'key': 'personal', 'done': has_personal_info},
        {'key': 'theme', 'done': bool(profile.theme)},
        {'key': 'skills', 'done': skills_count > 0},
        {'key': 'publish', 'done': bool(has_active_payment and profile.is_public)},
    ]
    checklist_done = sum(1 for item in checklist_items if item['done'])

    return {
        'profile': profile,
        'days_left': days_left,
        'payment': payment,
        'has_active_payment': has_active_payment,
        'portfolio_url': portfolio_url,
        'review_link': review_link,
        'reviews_count': reviews_count,
        'site_settings': site_settings,
        'show_category_notification': show_category_notification,
        'projects_count': projects_count,
        'skills_count': skills_count,
        'has_personal_info': has_personal_info,
        'seo_configured': seo_configured,
        'has_custom_domain': has_custom_domain,
        'plan_name': plan_name,
        'plan_name_ar': plan_name_ar,
        'plan_state': plan_state,
        'subscription_days': window_days,
        'plan_progress': plan_progress,
        'checklist_items': checklist_items,
        'checklist_done': checklist_done,
        'checklist_total': len(checklist_items),
        'checklist_progress': int(round(100.0 * checklist_done / len(checklist_items))),
        'is_first_run': is_first_run,
        'welcome_url': welcome_url,
        'next_step': next_step,
        'video_countdown': video_access.deletion_countdown(request.user),
        'storage_countdown': video_access.storage_countdown(request.user),
        'upload_plan_state': _upload_plan_state(request.user),
        'video_quota': request.user.video_quota,
        'videos_used': request.user.videos_used,
    }

def _require_verified_email(request, next_url, arabic=False):
    """Redirect an unverified account to the verify page, remembering where to return.

    Only accounts let in before verifying (deferred-verification flow) are gated;
    legacy and Google users have no unverified EmailAddress row.
    """
    from core import onboarding
    user = request.user
    if not onboarding.needs_email_verification(user):
        return None
    request.session['verification_user_id'] = user.id
    request.session['next_url'] = next_url if isinstance(next_url, str) and next_url.startswith('/') else reverse('dashboard')
    if arabic:
        request.session['is_arabic_flow'] = True
    messages.error(
        request,
        'أكّد بريدك الإلكتروني أولًا لتتمكن من النشر أو الدفع.' if arabic
        else 'Verify your email first to publish or pay.',
    )
    return redirect('verify_otp')


@login_required
def activate_portfolio(request):
    profile, created = Profile.objects.get_or_create(user=request.user)

    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        redirect_to = next_url
    else:
        redirect_to = 'dashboard'

    arabic_flow = redirect_to.startswith('/ar/')

    # Publishing needs a verified email (only accounts let in before verifying are gated).
    if not profile.is_public:
        gate = _require_verified_email(request, redirect_to, arabic_flow)
        if gate:
            return gate

    # Check if user is trying to make it public
    if not profile.is_public:
        # Check for active subscription
        payment = UserPayment.objects.filter(user=request.user, status='paid').last()
        has_active_subscription = payment and payment.is_active

        if not has_active_subscription:
            if arabic_flow:
                messages.error(request, "لا يمكن جعل ملفك عامًا إلا للأعضاء المشتركين. اشترك لتتمكن من النشر المباشر.")
                return redirect(redirect_to)
            messages.error(request, "Visibility can only be set to Public for Pro members. Please subscribe to go live.")
            return redirect('payment')

    # Toggle visibility
    profile.is_public = not profile.is_public
    profile.save()

    return redirect(redirect_to)

_VIDEO_EDITOR_NAME_RE = r'^video[\s_-]*editor$'


def _ordered_themes():
    """Themes in gallery order.

    Themes the admin placed by hand (`display_order`) come first in that order.
    Unplaced ones follow: Video Editor first, then most used.
    """
    from django.db.models import Case, IntegerField, Value, When
    video_first = Case(
        When(category__name__iregex=_VIDEO_EDITOR_NAME_RE, then=Value(0)),
        default=Value(1), output_field=IntegerField(),
    )
    return (Theme.objects.select_related('category')
            .annotate(_group=video_first)
            .order_by(F('display_order').asc(nulls_last=True), '_group', '-use_num', 'name'))


def _themes_gallery_querysets():
    """Themes and categories for the gallery."""
    from django.db.models import Case, IntegerField, Value, When
    themes_qs = _ordered_themes()
    category_first = Case(
        When(name__iregex=_VIDEO_EDITOR_NAME_RE, then=Value(0)),
        default=Value(1), output_field=IntegerField(),
    )
    categories_qs = (Category.objects.annotate(theme_count=Count('theme'))
                     .annotate(_group=category_first)
                     .order_by('_group', 'name'))
    return themes_qs, categories_qs


@login_required
def themes(request):
    request.session.pop('preview_theme', None)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect('signin')
            
        theme_id = request.POST.get('theme')
        theme = get_object_or_404(Theme, id=theme_id)
        
        # Ensure profile exists and check if user had a theme already
        profile, created = Profile.objects.get_or_create(user=request.user)
        had_theme = profile.theme is not None
        previous_theme_name = profile.theme.name if profile.theme else ''
        profile.theme = theme
        profile.save()

        # Update usage count
        theme.use_num += 1
        theme.save()

        from core import activation, launch, onboarding
        activation.track(request.user, 'theme_switched', **{'from': previous_theme_name, 'to': theme.name})

        # Check if it's a category theme
        if 'categories' in theme.name.lower() or 'category' in theme.name.lower():
            request.session['show_category_notification'] = True

        # Step 3 of the launch checklist: straight back to it.
        if launch.is_active(request.user):
            was_done = launch.mark_theme_picked(request.user)
            return redirect(launch.complete_step(request.user, 'theme', arabic=False, was_done=was_done))

        # Editors get a default theme at signup, so "has a theme" no longer means
        # "has content". With no project yet, send them to add one first.
        if not Project.objects.filter(user=request.user).exists():
            if onboarding.onboarding_enabled():
                return redirect('welcome')
            return redirect('builder')

        from django.urls import reverse
        preview_url = reverse('preview', kwargs={'username': request.user.username})
        if had_theme:
            messages.success(request, f'Theme updated successfully! <a href="{preview_url}" class="underline font-bold">Preview Portfolio</a>')
            return redirect('dashboard')
            
        return redirect('preview', username=request.user.username)
    
    from core import activation, launch
    activation.track_reveal_action(request)
    themes, categories = _themes_gallery_querysets()
    profile = Profile.objects.filter(user=request.user).first()
    popular_ids = set(Theme.objects.order_by('-use_num').values_list('id', flat=True)[:3])
    return render(request, 'dashboard/themes.html', {
        'themes': themes,
        'categories': categories,
        'current_theme_id': profile.theme_id if profile else None,
        'popular_ids': popular_ids,
        'launch_step': launch.step_header('theme') if launch.is_active(request.user) else None,
    })


@login_required(login_url='arabic_signin')
def arabic_themes(request):
    """Render the Arabic themes gallery page variant."""
    request.session.pop('preview_theme', None)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect('arabic_signin')

        theme_id = request.POST.get('theme')
        theme = get_object_or_404(Theme, id=theme_id)

        # Ensure profile exists and check if user had a theme already
        profile, created = Profile.objects.get_or_create(user=request.user)
        had_theme = profile.theme is not None
        previous_theme_name = profile.theme.name if profile.theme else ''
        profile.theme = theme
        profile.save()

        # Update usage count
        theme.use_num += 1
        theme.save()

        from core import activation, launch, onboarding
        activation.track(request.user, 'theme_switched', **{'from': previous_theme_name, 'to': theme.name})

        # Check if it's a category theme
        if 'categories' in theme.name.lower() or 'category' in theme.name.lower():
            request.session['show_category_notification'] = True

        # Step 3 of the launch checklist: straight back to it.
        if launch.is_active(request.user):
            was_done = launch.mark_theme_picked(request.user)
            return redirect(launch.complete_step(request.user, 'theme', arabic=True, was_done=was_done))

        # Editors get a default theme at signup, so "has a theme" no longer means
        # "has content". With no project yet, send them to add one first.
        if not Project.objects.filter(user=request.user).exists():
            if onboarding.onboarding_enabled():
                return redirect('arabic_welcome')
            return redirect('arabic_update_portfolio')

        preview_url = reverse('preview', kwargs={'username': request.user.username})
        if had_theme:
            messages.success(request, f'تم تحديث التصميم بنجاح! <a href="{preview_url}" class="underline font-bold">معاينة الملف</a>')
            return redirect('arabic_dashboard')

        return redirect('preview', username=request.user.username)

    from core import activation, launch
    activation.track_reveal_action(request)
    themes, categories = _themes_gallery_querysets()
    return render(request, 'dashboard/arabic_themes.html', {
        'themes': themes, 'categories': categories, 'is_arabic_page': True,
        'launch_step': launch.step_header('theme', arabic=True) if launch.is_active(request.user) else None,
    })










# Error handlers
def custom_404_view(request, exception=None):
    """Custom 404 error handler"""
    return render(request, 'errors/404.html', status=404)


def custom_500_view(request):
    """Custom 500 error handler"""
    return render(request, 'errors/500.html', status=500)


def custom_403_view(request, exception=None):
    """Custom 403 error handler"""
    return render(request, 'errors/403.html', status=403)


import hmac
import json
import logging
import os
import uuid
from datetime import timedelta

import requests as _requests
from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt

logger = logging.getLogger('core')



def sitemap_view(request):
    """Return a domain-aware sitemap.xml.

    Main domain: marketing pages (with Arabic hreflang alternates where an
    indexable twin exists), public school pages and every public portfolio.
    Custom domain: only the domain owner's portfolio.

    No fabricated lastmod: static/school entries omit it (Google distrusts a
    constant date), portfolio entries use the profile's real updated_at.
    Single-file format is valid up to 50,000 URLs — if public profiles ever
    approach that, split profiles into a sitemap index.
    """
    from .models import Profile, School

    # Detect if we're on a custom domain
    custom_user = getattr(request, 'custom_domain_user', None)

    pages = []

    def add(path, priority, changefreq, lastmod=None, ar_path=None):
        entry = {
            'loc': request.build_absolute_uri(path),
            'lastmod': lastmod,
            'changefreq': changefreq,
            'priority': priority,
        }
        # Only declare alternates for pairs where BOTH pages are indexable
        # (e.g. /ar/themes/ and /ar/payment/ are noindex, so no alternate).
        if ar_path:
            entry['alternates'] = [
                {'hreflang': 'en', 'href': request.build_absolute_uri(path)},
                {'hreflang': 'ar', 'href': request.build_absolute_uri(ar_path)},
                {'hreflang': 'x-default', 'href': request.build_absolute_uri(path)},
            ]
        pages.append(entry)

    # If it's NOT a custom domain, include static main site pages with top priority
    if not custom_user:
        add('/', '1.0', 'daily', ar_path='/ar/')
        add('/examples/', '0.9', 'weekly', ar_path='/ar/examples/')
        add('/hire/', '0.9', 'daily', ar_path='/ar/hire/')
        add('/themes/', '0.9', 'weekly')
        add('/signup/', '0.8', 'monthly', ar_path='/ar/signup/')
        add('/signin/', '0.8', 'monthly', ar_path='/ar/signin/')
        add('/payment/', '0.7', 'monthly')
        add('/affiliate/', '0.6', 'weekly')
        add('/contact/', '0.5', 'monthly')
        add('/terms/', '0.3', 'monthly')
        add('/privacy/', '0.3', 'monthly')

        for school in School.objects.order_by('slug'):
            add(f'/school/{school.slug}/', '0.6', 'weekly')

        # Global sitemap for all public profiles
        public_profiles = Profile.objects.filter(is_public=True).select_related('user')
    else:
        # Custom domain: ONLY show this user's content
        public_profiles = Profile.objects.filter(user=custom_user, is_public=True).select_related('user')

    for profile in public_profiles:
        username = profile.user.username
        lastmod = (profile.updated_at or profile.created_at).date()

        # Determine prefix (empty for custom domain, /@username for main domain)
        prefix = "" if custom_user else f"/@{username}"

        # Main portfolio page (well indexed)
        pages.append({
            'loc': request.build_absolute_uri(f'{prefix}/'),
            'lastmod': lastmod,
            'changefreq': 'daily',
            'priority': '1.0',
        })
        # Note: Reels and individual project pages are intentionally excluded from sitemap
        # to ensure main portfolio pages get maximum crawl equity.

    return render(request, 'core/sitemap.xml', {'pages': pages}, content_type='application/xml')


def robots_txt_view(request):
    """robots.txt for the current host.

    Main domain: blocks private/auth-only areas (and their Arabic twins) and
    the meta-noindexed portfolio subpages, and advertises both the platform
    and blog sitemaps. Custom domain: blocks the portfolio subpages at their
    root-relative paths (/reels/, ...) plus admin/auth, and advertises only
    that domain's sitemap.
    """
    custom_user = getattr(request, 'custom_domain_user', None)

    if custom_user:
        rules = [
            'User-agent: *',
            'Disallow: /admin/',
            'Disallow: /accounts/',
            'Disallow: /reels/',
            'Disallow: /long-videos/',
            'Disallow: /category/',
        ]
        sitemap_lines = ['Sitemap: ' + request.build_absolute_uri('/sitemap.xml')]
    else:
        rules = [
            'User-agent: *',
            'Disallow: /admin/',
            'Disallow: /accounts/',
            'Disallow: /builder/',
            'Disallow: /ar/builder/',
            'Disallow: /dashboard/',
            'Disallow: /ar/dashboard/',
            'Disallow: /client_dashboard/',
            'Disallow: /ar/client_dashboard/',
            'Disallow: /school_admin_dashboard/',
            'Disallow: /ar/school_admin_dashboard/',
            'Disallow: /client_reviews/',
            'Disallow: /ar/client_reviews/',
            'Disallow: /my-school-stats/',
            'Disallow: /ar/my-school-stats/',
            'Disallow: /profile/',
            'Disallow: /ar/profile/',
            'Disallow: /review/',
            'Disallow: /ar/review/',
            'Disallow: /manage/',
            'Disallow: /export/',
            # Portfolio subpages are meta-noindexed; blocked here to save crawl
            # budget. The wildcard rules also cover the /@username/ prefixed form.
            'Disallow: /*/reels/',
            'Disallow: /*/long-videos/',
            'Disallow: /*/category/',
        ]
        sitemap_lines = [
            'Sitemap: ' + request.build_absolute_uri('/sitemap.xml'),
            'Sitemap: https://blog.skillifly.cloud/sitemap.xml',
        ]

    content = '\n'.join(rules + [''] + sitemap_lines) + '\n'
    return HttpResponse(content, content_type='text/plain')


def llms_txt_view(request):
    """Serve llms.txt (llmstxt.org) so LLM agents can discover the product."""
    return render(request, 'core/llms.txt', content_type='text/plain')




# ------------------------------------------------------------------



# ------------------------------------------------------------------
# Legal & Contact
# ------------------------------------------------------------------

def terms_view(request):
    return render(request, 'legal/terms.html')

def privacy_view(request):
    return render(request, 'legal/privacy.html')

def contact_view(request):
    if request.method == "POST":
        # Handle contact form
        pass
    return render(request, 'core/contact.html')


# ------------------------------------------------------------------

@user_passes_test(lambda u: u.is_superuser)
def revenue_report(request):
    """Revenue insights for owners: money in, recurring revenue, renewals, mix and forecast."""
    from core import revenue_report as rr

    include_team = request.GET.get('team') == '1'
    # start_date / end_date are the old page's parameters; keep bookmarked links working.
    start = request.GET.get('start') or request.GET.get('start_date')
    end = request.GET.get('end') or request.GET.get('end_date')
    report = rr.build_report(request.GET.get('days', rr.DEFAULT_PERIOD), start=start, end=end,
                             include_team=include_team)
    period = report['period']
    if request.GET.get('export') == 'csv':
        return _revenue_csv(report)

    scope = ({'start': timezone.localtime(period.start).date().isoformat(),
              'end': (timezone.localtime(period.end) - timedelta(seconds=1)).date().isoformat()}
             if period.key == 'custom' else {'days': period.key})
    team = {'team': '1'} if include_team else {}
    links = {
        '#renewals': '#renewals',
        'review': reverse('manage_receipts'),
        'winback': reverse('user_activity_report') + '#contact',
        'funnel': reverse('manage_payment_tracking') + f'?days={period.key if period.key in ("30", "90") else "all"}',
        'codes': reverse('admin:core_discountcode_changelist'),
    }
    for item in report['insights']:
        item['href'] = links.get(item.get('link'))

    context = {
        **report,
        'period_links': [(label, '?' + urlencode({'days': key, **team}), period.key == key)
                         for key, label in rr.PERIOD_LABELS.items()],
        'is_custom': period.key == 'custom',
        'range_start': timezone.localtime(period.start).date(),
        'range_end': (timezone.localtime(period.end) - timedelta(seconds=1)).date(),
        'min_date': rr.REPORT_START_DATE,
        'today': timezone.localdate(),
        'compare_label': period.previous.label if period.previous else None,
        'team_toggle_query': urlencode({**scope, **({} if include_team else {'team': '1'})}),
        'export_query': urlencode({**scope, **team, 'export': 'csv'}),
        'time_zone': settings.TIME_ZONE,
        'chart_data': {
            'pace': report['pace'],
            'trend': report['trend'],
            'forecast': report['upcoming']['weeks'],
            'previousLabel': period.previous.label if period.previous else '',
        },
    }
    context.pop('ledger_all')
    return render(request, 'core/revenue_report.html', context)


def _revenue_csv(report):
    """Every payment in the selected period (paid and free passes), newest first."""
    import csv

    period = report['period']
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="skillifly-revenue-{period.key}-{timezone.now():%Y%m%d}.csv"')
    response.write('﻿')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)
    writer.writerow(['Date', 'Customer', 'Email', 'Type', 'Plan', 'Method', 'Coupon',
                     'List price (EGP)', 'Paid (EGP)', 'Discount (EGP)', 'Paid up until'])

    def stamp(dt):
        return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M') if dt else ''

    for r in report['ledger_all']:
        writer.writerow([stamp(r['date']), r['name'], r['email'], r['kind_label'], r['plan'], r['method'],
                         r['code'], r['list'] if r['list'] is not None else '', r['amount'], r['discount'],
                         stamp(r['end'])])
    return response


@user_passes_test(lambda u: u.is_superuser)
def admin_dashboard(request):
    """Executive overview: growth, what signups become, money, acquisition and the user base."""
    from core import growth_report as gr

    include_team = request.GET.get('team') == '1'
    # start_date / end_date are the old page's parameters; keep bookmarked links working.
    start = request.GET.get('start') or request.GET.get('start_date')
    end = request.GET.get('end') or request.GET.get('end_date')
    report = gr.build_report(request.GET.get('days', gr.DEFAULT_PERIOD), start=start, end=end,
                             include_team=include_team)
    period = report['period']
    if request.GET.get('export') == 'csv':
        return _signups_csv(report)

    scope = ({'start': timezone.localtime(period.start).date().isoformat(),
              'end': (timezone.localtime(period.end) - timedelta(seconds=1)).date().isoformat()}
             if period.key == 'custom' else {'days': period.key})
    team = {'team': '1'} if include_team else {}
    revenue_url = reverse('revenue_report') + '?' + urlencode({**scope, **team})
    activity_url = reverse('user_activity_report') + '?' + urlencode(
        {'days': period.key if period.key in ('30', '90', 'all') else 'all', **team})
    links = {
        '#renewals': revenue_url + '#renewals',
        'review': reverse('manage_receipts'),
        'winback': activity_url + '#contact',
        'funnel': reverse('manage_payment_tracking') + f'?days={period.key if period.key in ("30", "90") else "all"}',
        'codes': reverse('admin:core_discountcode_changelist'),
        'activity_contact': activity_url + '#contact',
        'activity_setup': activity_url + '#setup',
        'activity_cohorts': activity_url + '#cohorts',
        'heard': reverse('manage_heard_about'),
    }
    for item in report['insights']:
        item['href'] = links.get(item.get('link'))

    context = {
        **report,
        'period_links': [(label, '?' + urlencode({'days': key, **team}), period.key == key)
                         for key, label in gr.PERIOD_LABELS.items()],
        'is_custom': period.key == 'custom',
        'range_start': timezone.localtime(period.start).date(),
        'range_end': (timezone.localtime(period.end) - timedelta(seconds=1)).date(),
        'min_date': gr.rr.REPORT_START_DATE,
        'today': timezone.localdate(),
        'compare_label': period.previous.label if period.previous else None,
        'team_toggle_query': urlencode({**scope, **({} if include_team else {'team': '1'})}),
        'export_query': urlencode({**scope, **team, 'export': 'csv'}),
        'revenue_url': revenue_url,
        'activity_url': activity_url,
        'time_zone': settings.TIME_ZONE,
        'chart_data': {
            'signups': report['trend']['points'],
            'money': report['money_trend']['points'],
        },
    }
    context.pop('members')
    return render(request, 'core/admin_dashboard.html', context)


def _signups_csv(report):
    """Everyone who signed up in the selected period, newest first, with how to reach them."""
    import csv
    from core import growth_report as gr

    period = report['period']
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="skillifly-signups-{period.key}-{timezone.now():%Y%m%d}.csv"')
    response.write('﻿')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)
    writer.writerow(['Signed up', 'Name', 'Username', 'Email', 'Phone', 'Signed up with', 'Heard about us on',
                     'Setup XP', 'Videos', 'Plan', 'Paid (EGP)', 'Portfolio live', 'Last active'])

    def stamp(dt):
        return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M') if dt else ''

    for p in gr.signup_rows(report['members']):
        writer.writerow([stamp(p['joined']), p['name'], p['username'], p['email'], p['phone'], p['method'],
                         p['source'], p['xp'], p['videos'], p['plan_state_label'], p['spent_label'],
                         'Yes' if p['live'] else 'No', stamp(p['last_active'])])
    return response


@user_passes_test(lambda u: u.is_superuser)
def manage_dashboard(request):
    """Admin hub for superusers to access all management pages."""
    from .models import DiscountCode, SiteSettings, Theme as ThemeModel
    from .forms import DiscountCodeForm, SiteSettingsForm, ShowcaseSettingsForm
    from core import survey

    discount_codes = DiscountCode.objects.all().order_by('-created_at')
    site_settings = SiteSettings.objects.first()
    if not site_settings:
        site_settings = SiteSettings.objects.create()
        
    discount_form = DiscountCodeForm()
    banner_form = SiteSettingsForm(instance=site_settings)

    # Homepage hero showcase controls
    _, showcase_themes, default_theme, showcase_zoom, auto_rotate, overrides = _showcase_settings()

    # Candidate portfolios per theme for the override dropdowns (public + paid)
    active_user_ids = _active_paid_user_ids()
    theme_options = {}
    for profile in Profile.objects.filter(is_public=True).select_related('user', 'theme'):
        if profile.user_id not in active_user_ids:
            continue
        slug = _theme_slug(profile.theme) or 'default'
        label = profile.user.username
        if profile.user.get_full_name().strip():
            label += ' — ' + profile.user.get_full_name().strip()
        theme_options.setdefault(slug, []).append((profile.user.username, label))

    # Every known theme slug, so new tabs can be added from the manage page
    known_slugs = []
    for t in ThemeModel.objects.all():
        slug = _theme_slug(t)
        if slug and slug not in known_slugs:
            known_slugs.append(slug)
    for slug in DEFAULT_SHOWCASE_THEMES:
        if slug not in known_slugs:
            known_slugs.append(slug)

    theme_choices = [(s, SHOWCASE_THEME_LABELS.get(s, s.replace('_', ' ').title())) for s in known_slugs]
    showcase_form = ShowcaseSettingsForm(
        instance=site_settings,
        theme_choices=theme_choices,
    )

    theme_rows = []
    for slug in showcase_themes:
        theme_rows.append({
            'slug': slug,
            'label': SHOWCASE_THEME_LABELS.get(slug, slug.replace('_', ' ').title()),
            'current_override': (overrides.get(slug) or ''),
            'options': theme_options.get(slug, []),
        })

    # 'Made with Skillifly' section entries (who appears on the landing page)
    from .models import Showcase
    showcases = Showcase.objects.select_related('profile__user', 'profile__theme').all()
    showcase_candidates = (
        Profile.objects.filter(is_public=True)
        .exclude(showcase__isnull=False)
        .select_related('user', 'theme')
        .order_by('user__username')
    )

    # Headline numbers + what is waiting: taken from Revenue insights so the hub always agrees with it.
    from core import revenue_report
    money = revenue_report.build_report('30')
    kpis = {k['key']: k for k in money['kpis']}
    pulse_links = {'revenue': reverse('revenue_report'), 'mrr': reverse('revenue_report'),
                   'paying': reverse('revenue_report'), 'signup': reverse('admin_dashboard')}
    pulse = []
    for key in ('revenue', 'mrr', 'paying', 'signup'):
        kpi = dict(kpis[key], href=pulse_links[key])
        delta = kpi.get('delta')
        if delta and delta['dir'] != 'flat':
            kpi['tone'] = 'good' if (delta['dir'] == 'up') != bool(kpi.get('up_is_bad')) else 'bad'
        pulse.append(kpi)

    free_edits_waiting = (FreeEdit.objects.filter(status='requested').count()
                          + ClientService.objects.filter(status='pending').count())
    from core import receipts as rc
    receipts, due = rc.waiting(), money['upcoming']['next30']
    attention = [
        {'key': 'receipts', 'count': receipts['count'], 'title': 'Payment receipts to check',
         'body': f'EGP {receipts["value_label"]} already switched plans on. Make sure the money arrived.' if receipts['count']
                 else 'Every InstaPay and Vodafone Cash receipt has been checked.',
         'href': reverse('manage_receipts'), 'cta': 'Review receipts'},
        {'key': 'renewals', 'count': due['count'], 'title': 'Renewals due in 30 days',
         'body': (f'EGP {due["value_label"]} at stake'
                  + (f', {due["quiet"]} of them quiet for {revenue_report.QUIET_DAYS}+ days.' if due['quiet'] else '.'))
                 if due['count'] else 'No paid plan ends in the next 30 days.',
         'href': reverse('revenue_report') + '#renewals', 'cta': 'See who'},
        {'key': 'free_edits', 'count': free_edits_waiting, 'title': 'Free edits & service requests',
         'body': 'Clients are waiting on the team to confirm or schedule.' if free_edits_waiting
                 else 'No client request is waiting on the team.',
         'href': reverse('manage_free_edits'), 'cta': 'Open queue'},
    ]

    hour = timezone.localtime().hour
    context = {
        'greeting': 'Good morning' if hour < 12 else 'Good afternoon' if hour < 18 else 'Good evening',
        'pulse': pulse,
        'pulse_period': money['period'].label,
        'attention': attention,
        'attention_open': sum(1 for a in attention if a['count']),
        'discount_codes': discount_codes,
        'site_settings': site_settings,
        'discount_form': discount_form,
        'banner_form': banner_form,
        # Homepage hero showcase
        'showcase_form': showcase_form,
        'showcase_themes': showcase_themes,
        'showcase_rows': theme_rows,
        'showcase_themes_json': json.dumps(showcase_themes),
        'showcase_overrides_json': json.dumps(overrides),
        'showcase_default_theme': default_theme,
        'showcase_zoom': showcase_zoom,
        'showcase_auto_rotate': auto_rotate,
        'showcase_overrides': overrides,
        'theme_options': theme_options,
        'theme_options_json': json.dumps(theme_options),
        'theme_choices_raw': theme_choices,
        'showcase_labels': SHOWCASE_THEME_LABELS,
        # Made with Skillifly section
        'showcases': showcases,
        'showcase_candidates': showcase_candidates,
        'heard_about': survey.summary(),
        'free_edits_waiting': free_edits_waiting,
        'receipts_waiting': receipts['count'],
        'active_codes': sum(1 for c in discount_codes if c.is_active),
    }
    return render(request, 'core/manage.html', context)


@user_passes_test(lambda u: u.is_superuser)
def manage_heard_about(request):
    """Tracks the "how did you hear about Skillifly?" answers: counts per source + every individual answer."""
    from core import survey
    from core.models import HeardAboutResponse

    source = request.GET.get('source', '')
    if source not in survey.KEYS:
        source = ''
    q = request.GET.get('q', '').strip()

    responses = HeardAboutResponse.objects.select_related('user')
    if source:
        responses = responses.filter(source=source)
    if q:
        responses = responses.filter(
            Q(detail__icontains=q) | Q(user__username__icontains=q) | Q(user__email__icontains=q))

    # Instagram answers carry the creator's handle: rank them so you can see which creators bring users.
    creators = {}
    for detail in HeardAboutResponse.objects.filter(source='instagram').exclude(detail='').values_list('detail', flat=True):
        key = detail.strip().lstrip('@').lower()
        if key:
            creators[key] = creators.get(key, 0) + 1
    top_creators = sorted(creators.items(), key=lambda kv: (-kv[1], kv[0]))[:10]

    summary = survey.summary()
    shown = list(responses[:500])
    for r in shown:
        r.source_label = survey.LABELS.get(r.source, r.source)
    return render(request, 'core/manage_heard_about.html', {
        'summary': summary,
        'responses': shown,
        'result_count': responses.count(),
        'options': [{'key': k, 'label': v} for k, v in survey.LABELS.items()],
        'selected_source': source,
        'q': q,
        'top_creators': top_creators,
    })


@user_passes_test(lambda u: u.is_superuser)
def manage_payment_tracking(request):
    """Payment funnel + revenue report: where buyers drop off, what they pay, who to follow up."""
    from core import payment_report
    from payments.views import PAYMENT_PAGE_LABELS, PAYMENT_ACTION_LABELS

    include_team = request.GET.get('team') == '1'
    report = payment_report.build_report(request.GET.get('days', payment_report.DEFAULT_PERIOD),
                                         include_team=include_team)
    export = request.GET.get('export')
    if export in ('leads', 'events', 'payments'):
        return _payment_report_csv(export, report)

    period = report['period']
    max_trend = {
        key: max((pt[key] for pt in report['trend']['points']), default=0)
        for key in ('visitors', 'checkouts', 'revenue', 'subscriptions')
    }
    query = {'days': period.key}
    if include_team:
        query['team'] = '1'
    context = {
        **report,
        'days': period.key,
        'days_label': period.label,
        'compare_label': period.previous.label if period.previous else None,
        'max_trend': max_trend,
        'period_options': [('7', '7 days'), ('30', '30 days'), ('90', '90 days'), ('all', 'All time')],
        'time_zone': settings.TIME_ZONE,
        'base_query': urlencode(query),
        'team_toggle_query': urlencode({'days': period.key, **({} if include_team else {'team': '1'})}),
        'review_url': reverse('manage_receipts'),
    }
    for a in context['actions']:
        a['page_label'] = PAYMENT_PAGE_LABELS.get(a['page'], a['page'].replace('_', ' ').title())
        a['action_label'] = PAYMENT_ACTION_LABELS.get(a['action'], a['action'].replace('_', ' ').title())
    context.pop('core')
    return render(request, 'core/manage_payment_tracking.html', context)


@user_passes_test(lambda u: u.is_superuser)
def manage_user_lookup(request):
    """Find any user by name, username, email, phone, custom domain or id, then open their journey."""
    from core import user_journey as uj

    q = request.GET.get('q', '').strip()[:100]
    results = uj.search_users(q) if q else []
    if len(results) == 1:
        return redirect('manage_user_journey', user_id=results[0]['id'])
    active, newest = ([], []) if q else uj.recent_users()
    return render(request, 'core/manage_user_lookup.html', {
        'q': q,
        'results': results,
        'result_limit': uj.SEARCH_LIMIT,
        'recent_active': active,
        'recent_signups': newest,
    })


@user_passes_test(lambda u: u.is_superuser)
def manage_user_journey(request, user_id):
    """Everything one user did on Skillifly, with a verdict and the next best actions on top."""
    from collections import Counter
    from core import user_journey as uj

    subject = get_object_or_404(CustomUser, pk=user_id)
    journey = uj.build_journey(subject)
    cat = request.GET.get('cat', '')
    cat = cat if cat in uj.CATEGORY_LABELS else ''
    show_minor = request.GET.get('minor') == '1'  # routine page opens and autosaves are off by default
    show_all = request.GET.get('all') == '1'
    rows = uj.timeline(journey['events'], cat, show_minor)
    if request.GET.get('export') == 'csv':
        return _journey_csv(subject, rows)
    shown = rows if show_all else rows[:uj.TIMELINE_LIMIT]

    def link(anchor='#timeline', **changes):
        params = {'cat': cat, 'minor': '1' if show_minor else '', 'all': '1' if show_all else '', **changes}
        return '?' + urlencode({k: v for k, v in params.items() if v}) + anchor

    counts = Counter(e['cat'] for e in journey['events'] if show_minor or not e['minor'])
    filters = [{'key': '', 'label': 'Everything', 'count': sum(counts.values()), 'href': link(cat=''), 'on': not cat}]
    filters += [{'key': key, 'label': label, 'count': counts.get(key, 0), 'href': link(cat=key), 'on': cat == key}
                for key, label in uj.CATEGORIES]
    context = {
        **journey,
        'timeline_groups': uj.group_by_day(shown, journey['now']),
        'timeline_total': len(rows),
        'timeline_shown': len(shown),
        'show_all_href': link(all='1') if len(rows) > len(shown) else None,
        'filters': filters,
        'f_cat': cat,
        'show_minor': show_minor,
        'minor_toggle_href': link(minor='' if show_minor else '1'),
        'export_href': link('', export='csv'),
        'time_zone': settings.TIME_ZONE,
        'weekday_labels': ['Mon', '', 'Wed', '', 'Fri', '', 'Sun'],
    }
    context.pop('events')
    return render(request, 'core/manage_user_journey.html', context)


@user_passes_test(lambda u: u.is_superuser)
def manage_receipts(request):
    """Check InstaPay / Vodafone Cash receipts against the money that arrived; rejecting turns the plan off."""
    from core import receipts as rc

    tab = request.GET.get('tab', 'todo')
    tab = tab if tab in dict(rc.TABS) else 'todo'
    q = request.GET.get('q', '').strip()[:100]
    back = reverse('manage_receipts') + '?' + urlencode({k: v for k, v in {'tab': tab, 'q': q}.items() if v})

    if request.method == 'POST':
        receipt = get_object_or_404(ManualPayment.objects.select_related('user'), pk=request.POST.get('id') or 0)
        action = request.POST.get('action', '')
        who = f'@{receipt.user.username}'
        if action == 'approve':
            payment = rc.approve(receipt, request.user)
            until = f' Plan runs until {timezone.localtime(payment.expiration_date):%d %b %Y}.' if payment.is_active else ''
            messages.success(request, f'Approved the receipt from {who}.{until}')
        elif action == 'reject':
            reason = rc.reason_text(request.POST.get('reason', ''), request.POST.get('note', ''))
            if not reason:
                messages.error(request, 'Pick a reason before rejecting.')
            else:
                rc.reject(receipt, request.user, reason)
                messages.success(request, f'Rejected the receipt from {who}. Their plan from it is off.')
        elif action == 'reopen':
            rc.reopen(receipt)
            messages.success(request, f'The receipt from {who} is back in the queue.')
        return redirect(back)

    rows = rc.tab_queryset(tab)
    if q:
        rows = rc.search(rows, q)
    shown = rc.annotate(list(rows[:100]))
    counts = rc.counts()

    def tab_href(key):
        return reverse('manage_receipts') + '?' + urlencode({k: v for k, v in {'tab': key, 'q': q}.items() if v})

    return render(request, 'core/manage_receipts.html', {
        'rows': shown,
        'result_count': rows.count(),
        'tab': tab,
        'q': q,
        'tabs': [{'key': k, 'label': label, 'count': counts[k], 'on': tab == k, 'href': tab_href(k)}
                 for k, label in rc.TABS],
        'waiting': rc.waiting(),
        'counts': counts,
        'reasons': rc.REJECT_REASONS,
    })


_FREE_EDIT_TABS = [('', 'All'), ('requested', 'Needs action'), ('available', 'Unused'),
                   ('in_progress', 'In progress'), ('delivered', 'Delivered'), ('cancelled', 'Cancelled')]
_FREE_EDIT_ACTION_DONE = {
    'revoke': 'Free edit revoked.', 'start': 'Marked as in progress.', 'deliver': 'Marked as delivered.',
    'return': 'Request sent back: the client can choose again.', 'cancel': 'Free edit cancelled.',
    'restore': 'Free edit restored: the client can use it again.',
}


@user_passes_test(lambda u: u.is_superuser)
def manage_free_edits(request):
    """Grant clients a free edit they can use with any editor, run the requests they send, and run Rewards."""
    from core import client_hub as ch, rewards

    status = request.GET.get('status', '')
    status = status if status in dict(_FREE_EDIT_TABS) else ''
    back = reverse('manage_free_edits') + (f'?status={status}' if status else '')

    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'grant':
            handle = request.POST.get('client', '').strip().lstrip('@')
            client = (CustomUser.objects.filter(Q(username__iexact=handle) | Q(email__iexact=handle))
                      .select_related('user_account').first() if handle else None)
            try:
                count = int(request.POST.get('count') or 1)
            except ValueError:
                count = 1
            days = request.POST.get('days', '')
            days = int(days) if days in ('30', '60', '90') else None
            if client is None:
                messages.error(request, 'No user matches that username or email.')
            elif not ch.is_client(client):
                messages.error(request, f'@{client.username} is not a client account. Free edits are used from the client dashboard.')
            else:
                rows = ch.grant(client, request.user, count, days, request.POST.get('note', '').strip())
                messages.success(request, f'Granted {len(rows)} free edit{"s" if len(rows) != 1 else ""} to @{client.username}.')
            return redirect(back)

        if action == 'log_service':
            handle = request.POST.get('client', '').strip().lstrip('@')
            client = (CustomUser.objects.filter(Q(username__iexact=handle) | Q(email__iexact=handle))
                      .select_related('user_account').first() if handle else None)
            editor_handle = request.POST.get('editor', '').strip()
            editor = ch.find_editor(editor_handle) if editor_handle else None
            title = request.POST.get('title', '').strip()[:200]
            amount = request.POST.get('amount', '').replace(',', '').strip()
            if client is None or not ch.is_client(client):
                messages.error(request, 'Services can only be logged for a client account.')
            elif editor_handle and editor is None:
                messages.error(request, f'No editor called @{editor_handle.lstrip("@")}.')
            elif len(title) < 3:
                messages.error(request, 'Say what the service was.')
            else:
                service = ClientService.objects.create(
                    client=client, editor=editor, title=title, logged_by=request.user,
                    amount=int(amount) if amount.isdigit() and int(amount) < 10_000_000 else None)
                unlocked = rewards.confirm(service, request.user)
                messages.success(request, f'Logged for @{client.username}: {rewards.total_points(client)} points now.'
                                 + (' They unlocked a free service.' if unlocked else ''))
            return redirect(back)

        if action in ('confirm_service', 'reject_service'):
            service = get_object_or_404(ClientService, pk=request.POST.get('id') or 0, status='pending')
            if action == 'confirm_service':
                unlocked = rewards.confirm(service, request.user)
                messages.success(request, f'Confirmed: +{rewards.POINTS_PER_SERVICE} points for @{service.client.username}.'
                                 + (' They unlocked a free service.' if unlocked else ''))
            else:
                service.status = 'rejected'
                service.save(update_fields=['status'])
                messages.success(request, f'Claim from @{service.client.username} marked as not confirmed.')
            return redirect(back)

        grant = get_object_or_404(FreeEdit, pk=request.POST.get('id') or 0)
        delivered_url = _http_url(request.POST.get('delivered_url', ''))
        if action == 'deliver' and request.POST.get('delivered_url', '').strip() and not delivered_url:
            messages.error(request, 'The delivery link must be a full https:// link.')
        elif ch.apply_action(grant, action, delivered_url):
            messages.success(request, f'@{grant.client.username}: {_FREE_EDIT_ACTION_DONE[action]}')
        else:
            messages.error(request, 'That change is not possible from the current status.')
        return redirect(back)

    rows = FreeEdit.objects.select_related(
        'client', 'client__personal_info', 'editor', 'editor__personal_info', 'granted_by')
    counts = {key: 0 for key, _ in _FREE_EDIT_TABS}
    for s, n in FreeEdit.objects.order_by().values_list('status').annotate(n=Count('id')):
        counts[s] = n
    counts[''] = sum(counts.values())
    if status == 'requested':
        listed = rows.filter(status='requested').order_by('requested_at')  # oldest request first
    elif status:
        listed = rows.filter(status=status).order_by('-updated_at')
    else:  # requests waiting on the team first, then everything else newest first
        from django.db.models import Case, IntegerField, When
        listed = rows.order_by(Case(When(status='requested', then=0), default=1, output_field=IntegerField()),
                               '-updated_at')
    listed = list(listed[:300])
    for g in listed:
        g.client_name = _person_name(g.client)
        g.editor_name = _person_name(g.editor) if g.editor else ''
        g.actions = list(ch.TRANSITIONS.get(g.status, {}))
    clients = (CustomUser.objects.filter(user_account__account_type='client')
               .order_by('-date_joined').values_list('username', 'email')[:300])
    return render(request, 'core/manage_free_edits.html', {
        'rows': listed,
        'tabs': [{'key': k, 'label': lbl, 'count': counts.get(k, 0), 'on': status == k,
                  'href': reverse('manage_free_edits') + (f'?status={k}' if k else '')} for k, lbl in _FREE_EDIT_TABS],
        'status': status,
        'counts': counts,
        'client_options': clients,
        'pending_claims': list(ClientService.objects.filter(status='pending')
                               .select_related('client', 'editor').order_by('created_at')[:100]),
        'recent_services': list(ClientService.objects.filter(status='confirmed')
                                .select_related('client', 'editor').order_by('-confirmed_at')[:15]),
        'points_per_service': rewards.POINTS_PER_SERVICE,
        'reward_at': rewards.REWARD_AT,
        'service_waitlist': ActivationEvent.objects.filter(name='service_request_interest')
                            .values('user_id').distinct().count(),
        'prefill_client': request.GET.get('client', '').strip(),
        'max_grant': ch.MAX_GRANT,
    })


def _journey_csv(subject, rows):
    """CSV of one user's timeline, as currently filtered."""
    import csv

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="skillifly-user-{subject.pk}-activity-{timezone.now():%Y%m%d}.csv"')
    response.write('﻿')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)
    writer.writerow(['Time', 'Area', 'Action', 'Detail', 'Times'])
    for r in rows:
        writer.writerow([timezone.localtime(r['at']).strftime('%Y-%m-%d %H:%M'), r['cat_label'],
                         r['title'], r['detail'], r['count']])
    return response


def _payment_report_csv(kind, report):
    """CSV download of the report's leads, payments or raw events for the selected period."""
    import csv
    from core import payment_report
    from payments.views import PAYMENT_PAGE_LABELS, PAYMENT_ACTION_LABELS

    period = report['period']
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="skillifly-payment-{kind}-{period.key}-{timezone.now():%Y%m%d}.csv"')
    response.write('\ufeff')  # Excel needs the BOM to read UTF-8 (Arabic names)
    writer = csv.writer(response)

    def stamp(dt):
        return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M') if dt else ''

    if kind == 'leads':
        writer.writerow(['Name', 'Username', 'Email', 'Furthest step', 'Plan interest',
                         'Pricing opens', 'Card checkout pending', 'Last seen on site', 'Last payment page visit'])
        for r in report['leads']:
            writer.writerow([r['name'], r['username'], r['email'], r['stage_label'], r['plan'],
                             r['pricing_opens'], 'yes' if r['card_pending'] else '',
                             stamp(r['last_seen']), stamp(r['last_payment_visit'])])
    elif kind == 'payments':
        writer.writerow(['Date', 'Username', 'Email', 'Status', 'Plan', 'Method', 'Amount (EGP)', 'Coupon'])
        for p in report['core']['payments']:
            writer.writerow([stamp(p.date), p.user.username if p.user else '', p.user.email if p.user else '',
                             p.status, payment_report.PLAN_LABELS[payment_report.payment_plan(p)],
                             payment_report.METHOD_LABELS[payment_report.payment_method(p)],
                             p.amount, p.discount_code_used or ''])
    else:
        writer.writerow(['Time', 'Type', 'Page', 'Action', 'Plan', 'User id', 'Visitor id'])
        for sid, uid, etype, page, action, plan, created, _ua in report['core']['rows']:
            writer.writerow([stamp(created), 'Open' if etype == 'page_view' else 'Click',
                             PAYMENT_PAGE_LABELS.get(page, page),
                             PAYMENT_ACTION_LABELS.get(action, action) if action else '',
                             plan, uid or '', sid])
    return response


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_showcase_update(request):
    """Save the homepage hero-showcase settings (tabs, zoom, rotate, overrides)."""
    from .forms import ShowcaseSettingsForm

    settings = SiteSettings.objects.first()
    if not settings:
        settings = SiteSettings.objects.create()

    theme_choices = []
    for t in Theme.objects.all():
        slug = _theme_slug(t)
        if slug and slug not in [c[0] for c in theme_choices]:
            theme_choices.append((slug, SHOWCASE_THEME_LABELS.get(slug, slug.replace('_', ' ').title())))
    for slug in DEFAULT_SHOWCASE_THEMES:
        if slug not in [c[0] for c in theme_choices]:
            theme_choices.append((slug, SHOWCASE_THEME_LABELS.get(slug, slug.replace('_', ' ').title())))

    form = ShowcaseSettingsForm(request.POST, instance=settings, theme_choices=theme_choices)
    if form.is_valid():
        form.save()

        # Ordered theme tab list (JSON) — re-parsed so the JSONField never
        # receives the raw string.
        try:
            theme_list = json.loads(form.cleaned_data.get('showcase_themes') or '[]')
        except (ValueError, TypeError):
            theme_list = []
        theme_list = [str(s) for s in theme_list if isinstance(s, str)] if isinstance(theme_list, list) else []
        if not theme_list:
            theme_list = list(DEFAULT_SHOWCASE_THEMES)
        settings.showcase_themes = theme_list
        default = str(form.cleaned_data.get('showcase_default_theme') or '')
        settings.showcase_default_theme = default if default in theme_list else theme_list[0]
        settings.save(update_fields=['showcase_themes', 'showcase_default_theme'])

        raw = request.POST.get('showcase_overrides', '')
        try:
            overrides = json.loads(raw) if raw.strip() else {}
        except (ValueError, TypeError):
            overrides = {}
        if not isinstance(overrides, dict):
            overrides = {}
        settings.showcase_overrides = {str(k): (str(v) if v else '') for k, v in overrides.items()}
        settings.save(update_fields=['showcase_overrides'])
        messages.success(request, 'Homepage showcase settings saved.')
    else:
        messages.error(request, 'Could not save homepage showcase settings: %s' % dict(form.errors))
    return redirect('manage_dashboard')


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_showcase_entry_add(request):
    """Add a public profile to the landing page 'Made with Skillifly' section."""
    from django.db.models import Max
    from .models import Showcase

    username = (request.POST.get('username') or '').strip()
    if not username:
        messages.error(request, 'Choose a portfolio to add.')
        return redirect('manage_dashboard')
    profile = Profile.objects.filter(user__username=username, is_public=True).select_related('user').first()
    if not profile:
        messages.error(request, f"No public portfolio found for '{username}'.")
        return redirect('manage_dashboard')
    max_order = Showcase.objects.aggregate(m=Max('order'))['m'] or 0
    _, created = Showcase.objects.get_or_create(
        profile=profile,
        defaults={'is_active': True, 'order': max_order + 1},
    )
    if created:
        messages.success(request, f"Added {profile.user.username} to Made with Skillifly.")
    else:
        messages.success(request, f"{profile.user.username} was already in the showcase.")
    return redirect('manage_dashboard')


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_showcase_entry_toggle(request, pk):
    """Show/hide a single 'Made with Skillifly' entry."""
    from .models import Showcase

    entry = get_object_or_404(Showcase, pk=pk)
    entry.is_active = not entry.is_active
    entry.save(update_fields=['is_active'])
    username = entry.profile.user.username
    messages.success(request, f"{username} is now {'shown' if entry.is_active else 'hidden'} in Made with Skillifly.")
    return redirect('manage_dashboard')


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_showcase_entry_move(request, pk, direction):
    """Reorder entries by swapping the target with its adjacent neighbour."""
    from .models import Showcase

    entry = get_object_or_404(Showcase, pk=pk)
    ordered = list(Showcase.objects.order_by('order', '-created_at').select_related('profile__user'))
    idx = next((i for i, e in enumerate(ordered) if e.pk == entry.pk), None)
    if idx is None:
        return redirect('manage_dashboard')
    other = idx - 1 if direction == 'up' else idx + 1
    if other < 0 or other >= len(ordered):
        messages.error(request, 'This entry is already at the edge.')
        return redirect('manage_dashboard')
    ordered[idx], ordered[other] = ordered[other], ordered[idx]
    for i, e in enumerate(ordered):
        if e.order != i:
            Showcase.objects.filter(pk=e.pk).update(order=i)
    messages.success(request, 'Made with Skillifly order updated.')
    return redirect('manage_dashboard')


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_showcase_entry_delete(request, pk):
    """Remove an entry from the 'Made with Skillifly' section entirely."""
    from .models import Showcase

    entry = get_object_or_404(Showcase, pk=pk)
    username = entry.profile.user.username
    entry.delete()
    messages.success(request, f"Removed {username} from Made with Skillifly.")
    return redirect('manage_dashboard')


# ---------------------------------------------------------------------------
# Admin Experience Ordering
# ---------------------------------------------------------------------------

@user_passes_test(lambda u: u.is_superuser)
def manage_experience_order(request):
    """Exclusive admin page: select a user and reorder their portfolio experiences."""
    # Build a list of all users who have at least one experience entry.
    users_with_exp = (
        CustomUser.objects.filter(experiences__isnull=False)
        .distinct()
        .order_by('username')
        .only('id', 'username', 'first_name', 'last_name', 'email')
    )

    selected_user = None
    experiences = []
    username_param = request.GET.get('username', '').strip()

    if username_param:
        selected_user = CustomUser.objects.filter(username=username_param).first()
        if selected_user:
            experiences = list(
                Experience.objects.filter(user=selected_user)
                .order_by('order', '-start_date', '-id')
            )

    context = {
        'users_with_exp': users_with_exp,
        'selected_user': selected_user,
        'experiences': experiences,
    }
    return render(request, 'core/manage_experiences.html', context)


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_experience_order_save(request):
    """AJAX / form POST: save a new experience order for a given user.

    Expects JSON body: {"username": "...", "order": [exp_id, exp_id, ...]}
    """
    import json as _json

    try:
        data = _json.loads(request.body)
    except (ValueError, AttributeError):
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

    username = data.get('username', '').strip()
    ordered_ids = data.get('order', [])

    if not username or not isinstance(ordered_ids, list):
        return JsonResponse({'success': False, 'error': 'Missing username or order'}, status=400)

    target_user = CustomUser.objects.filter(username=username).first()
    if not target_user:
        return JsonResponse({'success': False, 'error': 'User not found'}, status=404)

    # Security: ensure all submitted IDs belong to the target user
    valid_ids = set(
        Experience.objects.filter(user=target_user).values_list('id', flat=True)
    )
    submitted_ids = []
    for raw_id in ordered_ids:
        try:
            submitted_ids.append(int(raw_id))
        except (ValueError, TypeError):
            return JsonResponse({'success': False, 'error': f'Invalid id: {raw_id}'}, status=400)

    foreign_ids = [i for i in submitted_ids if i not in valid_ids]
    if foreign_ids:
        return JsonResponse(
            {'success': False, 'error': 'Some IDs do not belong to this user'},
            status=403,
        )

    with transaction.atomic():
        for position, exp_id in enumerate(submitted_ids):
            Experience.objects.filter(pk=exp_id, user=target_user).update(order=position)

    return JsonResponse({'success': True, 'saved': len(submitted_ids)})


# ---------------------------------------------------------------------------
# Admin Theme Ordering
# ---------------------------------------------------------------------------

@user_passes_test(lambda u: u.is_superuser)
def manage_theme_order(request):
    """Exclusive admin page: drag themes into the order the gallery shows them."""
    return render(request, 'core/manage_themes.html', {
        'themes': list(_ordered_themes()),
        'has_manual_order': Theme.objects.filter(display_order__isnull=False).exists(),
    })


@user_passes_test(lambda u: u.is_superuser)
@require_POST
def manage_theme_order_save(request):
    """Save the gallery order.

    JSON body: {"order": [theme_id, ...]} to set it, or {"reset": true} to go back
    to the automatic order (Video Editor first, most used first).
    """
    import json as _json

    try:
        data = _json.loads(request.body)
    except (ValueError, AttributeError):
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

    if data.get('reset'):
        Theme.objects.update(display_order=None)
        return JsonResponse({'success': True, 'reset': True})

    ordered_ids = data.get('order')
    if not isinstance(ordered_ids, list):
        return JsonResponse({'success': False, 'error': 'Missing order'}, status=400)
    try:
        submitted_ids = [int(i) for i in ordered_ids]
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'error': 'Invalid id in order'}, status=400)
    if len(set(submitted_ids)) != len(submitted_ids):
        return JsonResponse({'success': False, 'error': 'Duplicate ids'}, status=400)

    valid_ids = set(Theme.objects.values_list('id', flat=True))
    if any(i not in valid_ids for i in submitted_ids):
        return JsonResponse({'success': False, 'error': 'Unknown theme id'}, status=404)

    with transaction.atomic():
        for position, theme_id in enumerate(submitted_ids):
            Theme.objects.filter(pk=theme_id).update(display_order=position)

    return JsonResponse({'success': True, 'saved': len(submitted_ids)})


@login_required
def affiliate_view(request):
    """Render the affiliate dashboard or landing page."""
    from .models import AffiliateProfile, DiscountCode
    affiliate_profile = AffiliateProfile.objects.filter(user=request.user).first()
    
    discount_code = None
    if affiliate_profile:
        # User is already an affiliate, find their specific 28% code
        discount_code = DiscountCode.objects.filter(owner=request.user, discount_percentage=28).first()

    context = {
        'affiliate': affiliate_profile,
        'discount_code': discount_code,
    }
    return render(request, 'core/affiliate.html', context)


@login_required
def join_affiliate(request):
    """Enroll the user in the affiliate program and generate their code."""
    if request.method == "POST":
        from .models import AffiliateProfile, DiscountCode
        
        # Check if already an affiliate
        if AffiliateProfile.objects.filter(user=request.user).exists():
            messages.info(request, "You are already enrolled in the affiliate program.")
            return redirect('affiliate')

        # 1. Create Affiliate Profile
        AffiliateProfile.objects.create(user=request.user)

        # 2. Generate Discount Code (username-based, 28% off)
        code_str = request.user.username.upper()
        
        # Ensure code is unique (append random chars if username taken as code)
        if DiscountCode.objects.filter(code=code_str).exists():
            code_str = f"{code_str}{uuid.uuid4().hex[:4].upper()}"
            
        DiscountCode.objects.create(
            code=code_str,
            discount_percentage=28,
            owner=request.user,
            is_active=True
        )

        messages.success(request, f"Welcome to the Affiliate Program! Your personal code {code_str} is now active.")
        return redirect('affiliate')
    
    return redirect('affiliate')


def process_affiliate_earning(upayment):
    """
    Helper to credit affiliates when their code is used for an annual plan.
    Reward: 100 EGP.
    """
    if not upayment.discount_code_used or upayment.status != 'paid':
        return

    # Check if it's an annual plan (365 days)
    if upayment.subscription and upayment.subscription.days == 365:
        from .models import DiscountCode, AffiliateProfile
        try:
            # Find the discount code and its owner
            discount = DiscountCode.objects.get(code=upayment.discount_code_used.upper())
            owner = discount.owner
            
            # Check if owner has an affiliate profile
            affiliate, created = AffiliateProfile.objects.get_or_create(user=owner)
            
            # Credit the affiliate
            earning_amount = 100.00
            affiliate.balance += Decimal(earning_amount)
            affiliate.total_earned += Decimal(earning_amount)
            affiliate.save()
            
            logger.info(f"Affiliate Earning: {owner.username} earned 100 EGP from {upayment.user.username}")
        except (DiscountCode.DoesNotExist, Exception) as e:
            logger.error(f"Error processing affiliate earning: {e}")


@user_passes_test(lambda u: u.is_superuser)
def manage_affiliates(request):
    """Admin view to manage all affiliates and their earnings."""
    from .models import AffiliateProfile, DiscountCode
    from django.db.models import Sum
    
    affiliates = AffiliateProfile.objects.select_related('user').all().order_by('-created_at')
    
    # Calculate summary stats
    total_affiliates = affiliates.count()
    total_balance = affiliates.aggregate(Sum('balance'))['balance__sum'] or 0
    total_lifetime = affiliates.aggregate(Sum('total_earned'))['total_earned__sum'] or 0
    
    # Pre-fetch 28% codes for these users to avoid N+1
    codes = DiscountCode.objects.filter(owner__in=[a.user for a in affiliates], discount_percentage=28)
    code_map = {c.owner_id: c.code for c in codes}
    
    for affiliate in affiliates:
        affiliate.promo_code = code_map.get(affiliate.user_id, "NO CODE")
        
    context = {
        'affiliates': affiliates,
        'total_affiliates': total_affiliates,
        'total_balance': total_balance,
        'total_lifetime': total_lifetime,
        'join_link': request.build_absolute_uri(reverse('affiliate')),
    }
    return render(request, 'core/manage_affiliates.html', context)






def portfolio_category_detail(request, username, category_id):
    user = get_object_or_404(CustomUser, username=username)
    profile = getattr(user, 'profile', None)
    
    if int(category_id) == 0:
        # Mock a category object
        class MockCategory:
            id = 0
            name = 'Other Videos'
            description = 'Uncategorized projects and videos.'
        category = MockCategory()
        projects = Project.objects.filter(user=user, category__isnull=True)
    else:
        from core.models import ProjectCategory
        category = get_object_or_404(ProjectCategory, user=user, id=category_id)
        projects = Project.objects.filter(user=user, category=category)
        
    # simple view tracking
    cat_key = f'viewed_category_{category.id}'
    if not request.session.get(cat_key, False):
        if profile and user.username != 'alex_mercer' and (not request.user.is_authenticated or request.user != user):
            profile.visits += 1
            profile.save(update_fields=['visits'])
        request.session[cat_key] = True
        
    category_slug = profile.theme.category.name.lower().replace(" ", "_") if profile and profile.theme and profile.theme.category else "video_editor"
    theme_name = profile.theme.name.lower().replace(" ", "_") if profile and profile.theme else "default"
    
    template = f"portfolios/{category_slug}/{category_slug}_{theme_name}_category.html"
    from django.template.exceptions import TemplateDoesNotExist
    from django.template.loader import get_template
    try:
        get_template(template)
    except TemplateDoesNotExist:
        template = f"portfolios/{category_slug}/{category_slug}_category.html"
        
    context = {
        'portfolio_user': user,
        'profile': profile,
        'category': category,
        'projects': projects,
    }
    return render(request, template, context)


def image_thumb(request, name, size):
    """
    Serve a downscaled, cached thumbnail of a media file.

    Portfolios link straight to full-resolution uploads (profile pics,
    project thumbnails, creator/review avatars) which are far bigger than the
    ~50-800px they're actually rendered at, so pages load slowly. This view
    resizes the original once with Pillow, caches the result under
    MEDIA_ROOT/_thumbs/<size>/..., and serves it with long-lived cache
    headers. On any failure it falls back to the original file.

    With MEDIA_STORAGE=r2 the thumbnail is cached in R2 and the browser is
    redirected to it on the media domain, instead of streaming it through
    this server.
    """
    from django.http import FileResponse, Http404, HttpResponseRedirect
    from django.core.files.storage import default_storage
    from PIL import Image
    import hashlib
    import io

    def thumb_response(thumb_name):
        if settings.MEDIA_STORAGE == "r2":
            resp = HttpResponseRedirect(default_storage.url(thumb_name))
            resp["Cache-Control"] = "public, max-age=86400"
            return resp
        resp = FileResponse(default_storage.open(thumb_name, "rb"))
        resp["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    try:
        size = int(size)
    except (TypeError, ValueError):
        raise Http404("Invalid size")
    if size < 16 or size > 2000:
        raise Http404("Size out of range")

    # Normalise + validate the storage path (no traversal, no absolute paths).
    rel = (name or "").replace("\\", "/").strip("/")
    parts = rel.split("/")
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise Http404("Bad path")
    ext = os.path.splitext(rel)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"):
        raise Http404("Bad file type")

    thumb_name = f"_thumbs/{size}/{rel}"

    # On R2 every exists() is a network round trip, so remember thumbnails we've seen for a day.
    from django.core.cache import cache
    seen_key = "thumb-seen:" + hashlib.sha1(thumb_name.encode("utf-8")).hexdigest()
    on_r2 = settings.MEDIA_STORAGE == "r2"
    if on_r2 and cache.get(seen_key):
        return thumb_response(thumb_name)

    if default_storage.exists(thumb_name):
        if on_r2:
            cache.set(seen_key, 1, 86400)
        return thumb_response(thumb_name)

    if not default_storage.exists(rel):
        raise Http404("File not found")

    try:
        with default_storage.open(rel, "rb") as src:
            img = Image.open(src)
            img.thumbnail((size, size), Image.LANCZOS)
            buf = io.BytesIO()
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                if img.mode != "RGBA":
                    img = img.convert("RGBA")
                img.save(buf, "PNG", optimize=True)
            else:
                img = img.convert("RGB")
                img.save(buf, "JPEG", quality=82, optimize=True, progressive=True)
            buf.seek(0)
            default_storage.save(thumb_name, buf)
        if on_r2:
            cache.set(seen_key, 1, 86400)
        return thumb_response(thumb_name)
    except Exception:
        logger.exception("image_thumb failed for %s (size=%s), serving original", rel, size)
        return HttpResponseRedirect(default_storage.url(rel))

# ===========================================================================
# Video uploads (Cloudflare Stream, direct-to-provider via tus)
# ===========================================================================
# The browser POSTs the file metadata here, Django asks Cloudflare for a
# one-time tus upload URL, and the browser then streams the bytes straight to
# Cloudflare. Neither the video nor the API token ever passes through Django.

# What the file picker offers. The browser turns whatever it can read into a 1080p MP4.
VIDEO_ALLOWED_MIME_TYPES = [
    'video/mp4',
    'video/quicktime',
    'video/x-matroska',
    'video/webm',
    'video/x-msvideo',
    'video/mpeg',
    'video/x-ms-wmv',
    'video/3gpp',
    'video/x-flv',
    'video/ogg',
]


def _format_bytes(num_bytes):
    """Human-readable byte size for quota copy."""
    if not num_bytes:
        return '0 B'
    step = 1024.0
    value = float(num_bytes)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < step:
            return f'{value:.0f} {unit}' if unit == 'B' else f'{value:.1f} {unit}'
        value /= step
    return f'{value:.1f} PB'


def _upload_plan_state(user):
    """'annual', 'monthly' (a running plan without uploads) or 'none'."""
    if user.has_active_annual_plan:
        return 'annual'
    return 'monthly' if user.has_active_subscription else 'none'


def _storage_packs(user):
    """Bought storage still running or recently ended, with whether it can be renewed now."""
    from datetime import timedelta

    from . import video_access
    now = timezone.now()
    packs = list(user.storage_packs.filter(status='paid', expires_at__gt=now - timedelta(days=settings.VIDEO_RETENTION_DAYS))
                 .order_by('expires_at'))
    for p in packs:
        p.upcoming = p.starts_at > now
        p.ended = p.expires_at <= now
        p.can_renew = video_access.renewable_pack(user, p.pk) is not None
        p.renewed = p.renewals.filter(status='paid').exists()
    # An ended pack that was renewed has nothing left to say.
    return [p for p in packs if not (p.ended and p.renewed)]


def _upload_video_context(request):
    """Shared context for the English and Arabic upload pages."""
    from . import r2_video, video_access

    user = request.user
    profile = Profile.objects.select_related('theme__category').filter(user=user).first()
    quota = user.video_quota
    used = user.videos_used
    has_plan = user.has_active_annual_plan

    # The owner can watch their own uploads from the list; the links are signed like the portfolio's.
    videos = list(user.videos.exclude(storage='r2', status='pending').select_related('project'))
    can_play = has_plan and r2_video.is_configured()
    for v in videos:
        ready = v.storage == 'r2' and v.status == 'ready' and v.r2_key
        v.play_src = r2_video.play_url(v.r2_key) if (can_play and ready) else ''

    # One cell per video the user may keep; past 30 the page shows a plain bar instead.
    slots = None
    if 0 < quota <= 30:
        slots = ['used'] * min(used, quota) + ['free'] * max(0, quota - used)
        if used < quota:
            slots[used] = 'next'

    return {
        'max_upload_bytes': settings.VIDEO_MAX_UPLOAD_BYTES,
        'max_duration_seconds': settings.VIDEO_MAX_DURATION_SECONDS,
        'allowed_mime_types': ','.join(VIDEO_ALLOWED_MIME_TYPES),
        'max_upload_label': _format_bytes(settings.VIDEO_MAX_UPLOAD_BYTES).replace('.0', ''),
        'max_minutes': settings.VIDEO_MAX_DURATION_SECONDS // 60,
        'video_quota': quota,
        'videos_used': used,
        'videos_left': max(0, quota - used),
        'videos_used_pct': min(100, int(round(100.0 * used / quota))) if quota else 0,
        'plan_videos': settings.VIDEO_ANNUAL_VIDEOS,
        'uploads_configured': r2_video.is_configured(),
        'has_annual_plan': has_plan,
        'video_slots': slots,
        'theme_plays_uploads': video_access.theme_plays_uploads(profile),
        'video_countdown': video_access.deletion_countdown(user),
        'storage_countdown': video_access.storage_countdown(user),
        'storage_packs': _storage_packs(user),
        'plan_state': _upload_plan_state(user),
        'projects': user.projects.all(),
        'my_videos': videos,
    }


@login_required
def upload_video_view(request):
    """Render the video upload page."""
    if _is_client_account(request.user):
        return redirect('client_dashboard')
    if _is_school_admin_account(request.user):
        return redirect('school_admin_dashboard')
    return render(request, 'dashboard/upload_video.html', _upload_video_context(request))


@login_required(login_url='arabic_signin')
def arabic_upload_video_view(request):
    """Render the Arabic video upload page variant for the language toggle."""
    if _is_client_account(request.user):
        return redirect('arabic_client_dashboard')
    if _is_school_admin_account(request.user):
        return redirect('arabic_school_admin_dashboard')
    context = _upload_video_context(request)
    context['is_arabic_page'] = True
    return render(request, 'dashboard/arabic_upload_video.html', context)


def _upload_error(request, code, status):
    """JSON error in the language of the page the user is on."""
    en, ar = {
        'bad_request': ('Could not read the upload request.', 'تعذّرت قراءة طلب الرفع.'),
        'annual_required': ('Video uploads are part of the annual plan.', 'رفع الفيديوهات متاح لمشتركي الباقة السنوية.'),
        'empty': ('That file looks empty.', 'يبدو أن هذا الملف فارغ.'),
        'too_big': (f'Videos can be up to {_format_bytes(settings.VIDEO_MAX_UPLOAD_BYTES).replace(".0", "")}.',
                    f'الحد الأقصى للفيديو هو {_format_bytes(settings.VIDEO_MAX_UPLOAD_BYTES).replace(".0", "")}.'),
        'too_long': (f'Videos can be up to {settings.VIDEO_MAX_DURATION_SECONDS // 60} minutes long.',
                     f'الحد الأقصى لمدة الفيديو هو {settings.VIDEO_MAX_DURATION_SECONDS // 60} دقيقة.'),
        'too_large_frame': ('Videos can be up to 1080p.', 'أعلى دقة مسموحة هي 1080p.'),
        'quota_exceeded': ('You have used all your videos. Delete one or add 10 more.',
                           'استخدمت كل رصيد الفيديوهات. احذف فيديو أو زوّد 10 فيديوهات.'),
        'unavailable': ('Video uploads are not available right now. Please try again later.',
                        'رفع الفيديو غير متاح حاليًا. من فضلك حاول لاحقًا.'),
        'project_missing': ('That project could not be found.', 'تعذّر العثور على هذا المشروع.'),
        'upload_incomplete': ('The upload did not arrive in full. Please try again.',
                              'لم يصل الملف كاملًا. من فضلك حاول مرة أخرى.'),
        'theme_unsupported': ('Your current theme cannot play uploaded videos yet.',
                              'تصميمك الحالي لا يشغّل الفيديوهات المرفوعة بعد.'),
        'delete_failed': ('The video could not be deleted. Please try again.',
                          'تعذّر حذف الفيديو. من فضلك حاول مرة أخرى.'),
    }[code]
    arabic = '/ar/' in request.headers.get('Referer', '')
    return JsonResponse({'error': ar if arabic else en, 'code': code}, status=status)


def _frame_size(data):
    """(width, height, duration) the browser measured, or None when missing or nonsense."""
    try:
        width, height, duration = int(data['width']), int(data['height']), float(data['duration'])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (0 < width <= 20000 and 0 < height <= 20000 and 0 < duration < 10 ** 6):
        return None
    return width, height, duration


@login_required
@require_POST
def create_video_upload(request):
    """Reserve a video slot and hand the browser one signed PUT link per part of the file.

    Plan, size and the video count are checked *before* R2 is contacted, so a user who may not upload
    never causes anything to be created there.
    """
    from . import r2_video

    try:
        data = json.loads(request.body or b'{}')
        filesize = int(data.get('filesize'))
    except (AttributeError, TypeError, ValueError):
        return _upload_error(request, 'bad_request', 400)
    frame = _frame_size(data)
    if frame is None:
        return _upload_error(request, 'bad_request', 400)
    width, height, duration = frame

    if not request.user.has_active_annual_plan:
        return _upload_error(request, 'annual_required', 403)
    if filesize <= 0:
        return _upload_error(request, 'empty', 400)
    if filesize > settings.VIDEO_MAX_UPLOAD_BYTES:
        return _upload_error(request, 'too_big', 400)
    if duration > settings.VIDEO_MAX_DURATION_SECONDS + 1:
        return _upload_error(request, 'too_long', 400)
    if min(width, height) > 1080 or max(width, height) > 1920:
        return _upload_error(request, 'too_large_frame', 400)
    if request.user.videos_left < 1:
        return _upload_error(request, 'quota_exceeded', 402)
    if not r2_video.is_configured():
        return _upload_error(request, 'unavailable', 503)

    uid, key = r2_video.new_key(request.user.id)
    try:
        upload_id, part_size, links = r2_video.start_upload(key, filesize)
    except r2_video.R2VideoError:
        return _upload_error(request, 'unavailable', 502)

    video = Video.objects.create(
        user=request.user, storage='r2', cloudflare_uid=uid, r2_key=key, r2_upload_id=upload_id,
        status='pending', title=str(data.get('filename') or '').strip()[:255], size_bytes=filesize,
        width=width, height=height, duration_seconds=duration,
    )
    return JsonResponse({'videoId': video.id, 'partSize': part_size, 'urls': links})


def _save_poster(video, upload):
    """Store the cover frame the browser captured. A bad image only means no cover."""
    from io import BytesIO

    from django.core.files.base import ContentFile
    from PIL import Image

    if not upload or upload.size > 3 * 1024 * 1024:
        return
    try:
        image = Image.open(upload)
        if max(image.size) > 4096:
            return
        image = image.convert('RGB')
        image.thumbnail((1920, 1920))
        buffer = BytesIO()
        image.save(buffer, 'JPEG', quality=84, optimize=True, progressive=True)
    except Exception:
        logger.warning('video %s: cover image could not be read', video.pk)
        return
    video.poster.save(f'{video.cloudflare_uid}.jpg', ContentFile(buffer.getvalue()), save=False)


def _attach_video(video, project):
    """Show the upload on a project. The project's own link and image are never replaced."""
    from django.core.files.base import ContentFile

    # One upload per project: the previous one stays in the user's videos.
    Video.objects.filter(project=project, storage='r2').exclude(pk=video.pk).update(project=None)
    video.project = project
    video.save(update_fields=['project', 'updated_at'])
    if video.poster and not project.image:
        # A copy, so deleting the video later leaves the project's image alone.
        with video.poster.open('rb') as source:
            project.image.save(f'{video.cloudflare_uid}.jpg', ContentFile(source.read()), save=False)
        project.save(update_fields=['image'])


def _finished_upload(video):
    from . import r2_video
    return JsonResponse({
        'src': r2_video.play_url(video.r2_key),
        'poster': video.poster.url if video.poster else '',
        'project': video.project.title if video.project else '',
    })


@login_required
@require_POST
def finish_video_upload(request, video_id):
    """All parts arrived: join them, check the real size, and put the video on a project."""
    from . import r2_video, video_access

    video = get_object_or_404(Video, pk=video_id, user=request.user, storage='r2')
    if video.status == 'ready':  # a retry after the first answer was lost
        return _finished_upload(video)

    try:
        etags = json.loads(request.POST.get('etags') or '')
    except ValueError:
        etags = None
    if not (isinstance(etags, list) and etags and all(isinstance(e, str) and 0 < len(e) < 200 for e in etags)):
        return _upload_error(request, 'bad_request', 400)

    # Everything about the target is checked before the upload is joined, so a refusal can be retried.
    target = request.POST.get('project', '')
    project = None
    if target == 'new':
        profile = Profile.objects.select_related('theme__category').filter(user=request.user).first()
        if not video_access.theme_plays_uploads(profile):
            return _upload_error(request, 'theme_unsupported', 400)
    elif target:
        project = request.user.projects.filter(pk=target).first() if target.isdigit() else None
        if project is None:
            return _upload_error(request, 'project_missing', 400)

    try:
        real_size = r2_video.finish_upload(video.r2_key, video.r2_upload_id, etags)
    except r2_video.R2VideoError:
        return _upload_error(request, 'upload_incomplete', 502)

    if real_size != video.size_bytes:
        # Not the file space was reserved for.
        video.r2_upload_id = ''
        try:
            r2_video.destroy(video)
        except r2_video.R2VideoError:
            video.status = 'error'
            video.save(update_fields=['r2_upload_id', 'status', 'updated_at'])
        return _upload_error(request, 'upload_incomplete', 400)

    title = request.POST.get('title', '').strip()[:255]
    if title:
        video.title = title
    video.status, video.r2_upload_id = 'ready', ''
    _save_poster(video, request.FILES.get('poster'))
    video.save()

    if target == 'new':
        last = request.user.projects.order_by('-order').values_list('order', flat=True).first()
        project = Project.objects.create(
            user=request.user, title=video.title or 'Video', order=(last or 0) + 1,
            video_type='reel' if video.height > video.width else 'long',
            media_width=video.width, media_height=video.height,
        )
    if project is not None:
        _attach_video(video, project)

    return _finished_upload(video)


@login_required
@require_POST
def attach_video(request, video_id):
    """Move a finished upload to another of the user's projects (or to none)."""
    video = get_object_or_404(Video, pk=video_id, user=request.user, storage='r2', status='ready')
    target = request.POST.get('project', '')
    if not target:
        video.project = None
        video.save(update_fields=['project', 'updated_at'])
        return JsonResponse({'project': ''})
    project = request.user.projects.filter(pk=target).first() if target.isdigit() else None
    if project is None:
        return _upload_error(request, 'project_missing', 400)
    _attach_video(video, project)
    return JsonResponse({'project': project.title})


@login_required
@require_POST
def delete_video(request, video_id):
    """Delete a finished upload for good and free its space."""
    from . import r2_video

    video = get_object_or_404(Video, pk=video_id, user=request.user, storage='r2')
    try:
        r2_video.destroy(video)
    except r2_video.R2VideoError:
        return _upload_error(request, 'delete_failed', 502)
    return JsonResponse({'deleted': True})


def video_cleanup_task(request):
    """Daily job (Vercel Cron): delete uploads past their countdown and abandoned uploads."""
    import hmac

    from . import video_access

    expected = f'Bearer {settings.CRON_SECRET}'
    if not settings.CRON_SECRET or not hmac.compare_digest(
            request.headers.get('Authorization', '').encode(), expected.encode()):
        return HttpResponseForbidden()
    return JsonResponse({'expired': video_access.purge_expired(), 'overflow': video_access.purge_overflow(),
                         'abandoned': video_access.purge_abandoned()})


@login_required
@require_POST
def cancel_video_upload(request, video_id):
    """Abandon an upload and give the space back.

    A 'pending' row holds a reservation against the user's storage allowance, so
    if a user cancels in the browser (or simply closes the tab) and nothing
    releases it, their quota shrinks permanently. Deleting the row frees the
    space; deleting the Cloudflare video stops the bytes being transcoded and
    billed for.
    """
    from . import cloudflare_stream

    video = get_object_or_404(Video, pk=video_id, user=request.user)

    if video.storage == 'r2' and video.status == 'pending':
        from . import r2_video
        try:
            r2_video.destroy(video)
            return JsonResponse({'cancelled': True})
        except r2_video.R2VideoError:
            # The daily cleanup retries; the row keeps holding its space until then.
            return JsonResponse({'cancelled': False}, status=502)

    # Once Cloudflare has finished processing, the video is real content the
    # user may have published, so cancelling must not silently destroy it.
    if video.status in ('ready', 'error'):
        return JsonResponse({
            'error': 'This video has already finished processing and cannot be cancelled.',
        }, status=409)

    uid = video.cloudflare_uid
    video.delete()

    # Best effort: the local row is already gone, so a provider hiccup here must
    # not fail the request. The reaper command cleans up any leftovers.
    deleted = False
    if uid:
        try:
            deleted = cloudflare_stream.delete_video(uid)
        except cloudflare_stream.CloudflareStreamError:
            deleted = False

    return JsonResponse({'cancelled': True, 'cloudflareDeleted': deleted})


@login_required
def video_status(request, video_id):
    """Report a video's processing state.

    The webhook is the primary path; this is the fallback for when it is
    delayed or not configured yet. Scoped to the owner, so guessing an id
    returns 404 rather than someone else's video.
    """
    from . import cloudflare_stream

    video = get_object_or_404(Video, pk=video_id, user=request.user)

    # Only still-unfinished uploads need a Cloudflare round trip. The refresh is
    # best effort: if Cloudflare is unreachable or unconfigured we keep the
    # status we already have rather than failing the user's page.
    if video.storage == 'stream' and video.status in ('pending', 'processing'):
        try:
            result = cloudflare_stream.get_video(video.cloudflare_uid)
        except cloudflare_stream.CloudflareStreamError:
            result = None
        if result and cloudflare_stream.apply_stream_result(video, result):
            video.save(update_fields=[
                'status', 'duration_seconds', 'thumbnail_url',
                'playback_hls_url', 'playback_dash_url',
                'error_message', 'title', 'updated_at',
            ])

    return JsonResponse({
        'status': video.status,
        'title': video.title,
        'thumbnail': video.thumbnail_url,
        'hls': video.playback_hls_url,
        'dash': video.playback_dash_url,
        'duration': video.duration_seconds,
        'error_message': video.error_message,
        # Player URLs are built server-side so the browser never needs to know
        # Cloudflare's URL scheme.
        'embed': video.embed_url if video.is_ready and video.storage == 'stream' else '',
        'watch': video.watch_url if video.is_ready and video.storage == 'stream' else '',
    })


@csrf_exempt
@require_POST
def cloudflare_stream_webhook(request):
    """Receive Cloudflare's video state callbacks.

    CSRF-exempt because Cloudflare, not a browser session, calls this — but
    every request must carry a valid HMAC signature or it is rejected with
    403. Verification fails closed when no secret is configured.
    """
    from . import cloudflare_stream

    if not cloudflare_stream.verify_webhook_signature(
        request.headers.get('Webhook-Signature', ''), request.body
    ):
        return HttpResponseForbidden()

    try:
        payload = json.loads(request.body or b'{}')
    except ValueError:
        return HttpResponse(status=400)
    if not isinstance(payload, dict):
        return HttpResponse(status=400)

    uid = payload.get('uid')
    if not uid:
        return HttpResponse(status=400)

    # A callback for a video we do not know about is not an error — Cloudflare
    # retries on non-2xx, so acknowledge it.
    video = Video.objects.filter(cloudflare_uid=uid).first()
    if video is None:
        return HttpResponse(status=200)

    cloudflare_stream.apply_stream_result(video, payload)
    video.save()

    # Once a video is ready and attached to a project, point the project at the
    # Cloudflare player so every portfolio theme can render it via
    # Project.embed_url without needing theme-specific changes.
    if video.status == 'ready' and video.project and not video.project.url:
        video.project.url = video.embed_url
        video.project.save(update_fields=['url'])

    return HttpResponse(status=200)
