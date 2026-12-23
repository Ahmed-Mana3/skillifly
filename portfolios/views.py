"""
portfolios/views.py

Public-facing portfolio rendering views, extracted from core.views.
All models are imported from core.models (zero-migration strategy).
"""

from django.shortcuts import render, get_object_or_404
from django.db.models import Count
from django.template import TemplateDoesNotExist
from django.template.loader import get_template

from core.models import (
    CustomUser,
    Profile,
    PersonalInfo,
    Experience,
    Education,
    Skill,
    Project,
    Link,
    Creator,
    ProjectCategory,
    UserPayment,
    Showcase,
    Theme,
    ClientReview,
)
from core.theme_colors import resolve_background_palette
from core.video_access import attach_uploads


def _is_site_admin(user):
    """Staff users and superusers may view private portfolios (and don't inflate visit counts)."""
    return bool(user.is_authenticated and (user.is_staff or user.is_superuser))


def _can_view_private(request, owner):
    return request.user == owner or owner.username == 'alex_mercer' or _is_site_admin(request.user)


# ------------------------------------------------------------------
# Examples Gallery
# ------------------------------------------------------------------


_MOCK_VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_MOCK_REEL_URL = "https://drive.google.com/file/d/1L65bwWPYhSfLHWCMWF9LM_Truoa1qtm9/preview"
# (title, slug, video_type, category name, url) - previews show no project descriptions.
_MOCK_PROJECTS = [
    ("Nike - Urban Run", "nike-urban-run", "long", "Commercials", _MOCK_VIDEO_URL),
    ("Tech Startup Promo", "tech-startup-promo", "long", "Commercials", _MOCK_VIDEO_URL),
    ("Fashion Brand Film", "fashion-brand-film", "long", "Commercials", _MOCK_VIDEO_URL),
    ("Fitness Reel", "fitness-reel", "reel", "Social Media", _MOCK_REEL_URL),
    ("Travel Vlog Teaser", "travel-vlog-teaser", "reel", "Social Media", _MOCK_REEL_URL),
    ("Product Launch Reel", "product-launch-reel", "reel", "Social Media", _MOCK_REEL_URL),
]


def _sync_mock_projects(user):
    """Make the demo user's projects match _MOCK_PROJECTS, also on databases seeded earlier."""
    slugs = [spec[1] for spec in _MOCK_PROJECTS]
    existing = Project.objects.filter(user=user)
    if (existing.filter(slug__in=slugs).count() == len(slugs)
            and not existing.exclude(details__isnull=True).exclude(details='').exists()):
        return
    categories = {
        name: ProjectCategory.objects.get_or_create(user=user, name=name)[0]
        for name in {spec[3] for spec in _MOCK_PROJECTS}
    }
    for order, (title, slug, video_type, category, url) in enumerate(_MOCK_PROJECTS):
        Project.objects.update_or_create(
            user=user, slug=slug,
            defaults={
                'title': title, 'video_type': video_type, 'category': categories[category],
                'url': url, 'image': "projects/preview_thumbnail.png", 'details': '', 'order': order,
            },
        )
    existing.exclude(details__isnull=True).exclude(details='').update(details='')


def get_or_create_mock_user():
    from datetime import date
    user, created = CustomUser.objects.get_or_create(
        username='alex_mercer',
        defaults={
            'first_name': 'Alex',
            'last_name': 'Mercer',
            'email': 'alex@example.com',
            'is_active': False,
        }
    )
    if created:
        Profile.objects.create(user=user, is_public=True, visits=0)
        PersonalInfo.objects.create(
            user=user,
            full_name="Alex Mercer",
            title="Creative Video Editor & Motion Designer",
            email="alex@example.com",
            phone="+1 234 567 8900",
            bio="I'm a passionate video editor with 5+ years of experience crafting compelling visual stories for brands and creators. I specialize in dynamic pacing, motion graphics, and color grading to bring ideas to life.",
            booking_url="https://calendly.com"
        )
        Link.objects.create(user=user, platform="Instagram", url="https://instagram.com")
        Link.objects.create(user=user, platform="LinkedIn", url="https://linkedin.com")
        Link.objects.create(user=user, platform="Twitter", url="https://twitter.com")

        Experience.objects.create(user=user, title="Senior Video Editor", company="Creative Studio", start_date=date(2021, 1, 1), still_working=True, duration=3.5, details="Led post-production for major ad campaigns, reducing turnaround time by 20%.")
        Experience.objects.create(user=user, title="Motion Designer", company="Freelance", start_date=date(2018, 5, 1), end_date=date(2020, 12, 31), duration=2.5, details="Created engaging motion graphics for various YouTube channels and social media pages.")

        Education.objects.create(user=user, school="Film Institute", degree="B.A. Film Production", field="Editing", grade_year=date(2018, 1, 1))

        Skill.objects.create(user=user, name="Premiere Pro")
        Skill.objects.create(user=user, name="After Effects")
        Skill.objects.create(user=user, name="DaVinci Resolve")
        Skill.objects.create(user=user, name="Color Grading")

        cat1 = ProjectCategory.objects.create(user=user, name="Commercials", description="High-end commercials for brands")
        cat2 = ProjectCategory.objects.create(user=user, name="Social Media", description="Fast-paced social media content")

        Creator.objects.create(user=user, name="MrBeast", url="https://youtube.com/@mrbeast", image="creators/creator_mrbeast.png")
        Creator.objects.create(user=user, name="Ali Abdaal", url="https://youtube.com/@aliabdaal", image="creators/creator_aliabdaal.png")
        Creator.objects.create(user=user, name="MKBHD", url="https://youtube.com/@mkbhd", image="creators/creator_mkbhd.png")
        Creator.objects.create(user=user, name="Peter McKinnon", url="https://youtube.com/@petermckinnon", image="creators/creator_petermckinnon.png")

    _sync_mock_projects(user)

    if not ClientReview.objects.filter(user=user).exists():
        ClientReview.objects.create(user=user, user_name="Sarah Mitchell", user_title="Content Strategist", content="Alex transformed our raw footage into a stunning brand story. The pacing, color grading, and attention to detail exceeded every expectation.", rating=5, order=0)
        ClientReview.objects.create(user=user, user_name="Omar Khaled", user_title="YouTube Creator · 2M Subscribers", content="Working with Alex was effortless. Fast turnaround, clear communication, and the final cut doubled our average watch time.", rating=5, order=1)
        ClientReview.objects.create(user=user, user_name="Jessica Lane", user_title="Marketing Lead", content="The most reliable editor we've worked with. Every project is delivered on time with a polished, cinematic finish. Highly recommended.", rating=5, order=2)
        ClientReview.objects.create(user=user, user_name="Daniel Ross", user_title="Documentary Filmmaker", content="Alex brought a real sense of rhythm and emotion to our documentary. The grade alone made the project feel world-class.", rating=4, order=3)
        ClientReview.objects.create(user=user, user_name="Lina Hassan", user_title="Social Media Manager", content="Our reels have never looked better. Alex understands short-form storytelling and made our content actually convert.", rating=5, order=4)

    return user


def examples_view(request):
    """Render the live examples page featuring showcased portfolios"""
    showcases = Showcase.published().select_related(
        'profile__user__personal_info', 'profile__theme',
    )
    return render(request, 'core/examples.html', {
        'showcases': showcases,
    })


def arabic_examples_view(request):
    """Render the Arabic examples page variant for the language toggle."""
    showcases = Showcase.published().select_related(
        'profile__user__personal_info', 'profile__theme',
    )
    return render(request, 'core/arabic_examples.html', {
        'showcases': showcases,
        'is_arabic_page': True,
    })


# ------------------------------------------------------------------
# Direct Theme Preview URL (skillifly.cloud/preview/theme_name)
# ------------------------------------------------------------------

def theme_preview_view(request, theme_name):
    """
    Render portfolio theme preview using consistent mock data.
    URL format: /preview/<theme_name>
    """
    normalized = theme_name.lower().replace("-", "_").replace(" ", "_")

    # Match theme from database
    theme = None
    all_themes = Theme.objects.select_related('category').all()
    for t in all_themes:
        t_slug = t.name.lower().replace("-", "_").replace(" ", "_")
        if t_slug == normalized or str(t.id) == theme_name:
            theme = t
            break

    if not theme:
        for t in all_themes:
            if normalized in t.name.lower().replace("-", "_").replace(" ", "_"):
                theme = t
                break

    if getattr(theme, 'id', 0) > 0:
        request.session['preview_theme'] = theme.id
        
    get_or_create_mock_user()
    
    return preview_view(request, 'alex_mercer')


def _inject_welcome_bar(request, response, user):
    """Owner-only "this is your portfolio" bar shown right after onboarding (?welcome=1).

    Rendered through a template (not an f-string) because the first name is
    user-controlled and must be HTML-escaped.
    """
    from django.middleware.csrf import get_token
    from django.template.loader import render_to_string
    from django.urls import reverse
    from core import activation, onboarding

    arabic = request.GET.get('lang') == 'ar' or request.COOKIES.get('skillifly_lang') == 'ar'
    profile = Profile.objects.filter(user=user).first()
    ready = onboarding.client_ready(user)
    looks = list(onboarding.look_choices())
    bar = render_to_string('onboarding/_welcome_bar.html', {
        'arabic': arabic,
        'first_name': user.first_name or user.username,
        'ready': ready,
        'looks': looks if len(looks) > 1 else [],
        'current_theme_id': profile.theme_id if profile else None,
        'csrf_token': get_token(request),
        'theme_action': reverse('welcome_set_theme'),
        'add_url': onboarding.welcome_url(arabic, add=1, ra='add'),
        'themes_url': reverse('arabic_themes' if arabic else 'themes') + '?ra=looks',
        'edit_url': reverse('arabic_update_portfolio' if arabic else 'update_portfolio') + '?ra=edit#identity',
        'live_url': reverse('arabic_payment' if arabic else 'payment') + '?ra=live',
    })
    activation.track(user, 'reveal_viewed', projects=Project.objects.filter(user=user).count())

    content = response.content.decode('utf-8')
    if '</body>' in content:
        content = content.replace('</body>', bar + '</body>', 1)
    else:
        content += bar
    response.content = content.encode('utf-8')
    return response


def _inject_launched_bar(request, response, user):
    """Owner-only celebration + "go to your dashboard" bar at the end of the launch checklist (?launched=1)."""
    from django.template.loader import render_to_string
    from django.urls import reverse
    from core import activation, launch

    arabic = request.GET.get('lang') == 'ar' or request.COOKIES.get('skillifly_lang') == 'ar'
    state = launch.progress(user, arabic)
    bar = render_to_string('launch/_launched_bar.html', {
        'arabic': arabic,
        'first_name': user.first_name or user.username,
        'launch': state,
        'is_live': state['done']['publish'],
        'portfolio_link': f"{request.get_host().split(':')[0].replace('www.', '')}/{user.username}",
        'dashboard_url': reverse('arabic_dashboard' if arabic else 'dashboard'),
        'publish_url': reverse('arabic_payment' if arabic else 'payment') + '?ra=live',
    })
    activation.track(user, 'reveal_viewed', projects=Project.objects.filter(user=user).count(), via='launch')

    content = response.content.decode('utf-8')
    if '</body>' in content:
        content = content.replace('</body>', bar + '</body>', 1)
    else:
        content += bar
    response.content = content.encode('utf-8')
    return response


def _inject_preview_bar(request, response, profile, user):
    """Helper to inject the preview bar HTML into the response for theme previews."""
    if user.username != 'alex_mercer':
        if request.user.is_authenticated and request.user.pk == user.pk:
            if request.GET.get('launched') == '1':
                return _inject_launched_bar(request, response, user)
            if request.GET.get('welcome') == '1':
                return _inject_welcome_bar(request, response, user)
        return response

    # Embedded in another page (landing hero, onboarding demo): no "Apply Theme" bar.
    if request.GET.get('embed') == '1':
        return response

    preview_theme_id = request.GET.get('preview_theme') or request.session.get('preview_theme')
    
    if preview_theme_id and hasattr(profile, 'theme') and profile.theme:
        from django.middleware.csrf import get_token
        csrf_token = get_token(request)
        theme_name = profile.theme.name
        lang_pref = request.COOKIES.get('skillifly_lang')
        referrer = request.META.get('HTTP_REFERER', '')
        is_arabic = (
            request.GET.get('lang') == 'ar'
            or lang_pref == 'ar'
            or '/ar/themes/' in referrer
        )

        themes_url = '/ar/themes/' if is_arabic else '/themes/'
        preview_mode_label = 'وضع المعاينة' if is_arabic else 'Preview Mode'
        theme_label = f"تصميم {theme_name}" if is_arabic else f"{theme_name} Theme"
        back_label = 'العودة للتصاميم' if is_arabic else 'Back to Themes'
        apply_label = 'تطبيق التصميم' if is_arabic else 'Apply Theme'
        text_dir = 'rtl' if is_arabic else 'ltr'
        font_stack = "'Inter', system-ui, sans-serif"
        arabic_button_font = "'Cairo', 'Tajawal', 'Segoe UI', Tahoma, Arial, sans-serif"
        button_font_stack = arabic_button_font if is_arabic else font_stack
        
        bar_html = f"""
        <style>
            .preview-bar-container {{
                position: fixed; bottom: 0; left: 0; right: 0; background: #0f172a; color: white; padding: 16px 24px; z-index: 999999; display: flex; justify-content: space-between; align-items: center; font-family: {font_stack}; box-shadow: 0 -10px 25px -5px rgba(0, 0, 0, 0.3);
            }}
            .preview-bar-left {{
                display: flex; align-items: center; gap: 16px;
            }}
            .preview-bar-right {{
                display: flex; gap: 12px; align-items: center;
            }}
            .preview-btn-back {{
                background: transparent; border: 1px solid #475569; color: white; padding: 10px 20px; border-radius: 99px; cursor: pointer; font-weight: 600; font-size: 14px; text-decoration: none; transition: all 0.2s; text-align: center; display: inline-block;
            }}
            .preview-btn-back:hover {{ background: #1e293b; }}
            .preview-btn-apply {{
                background: #3b82f6; border: none; color: white; padding: 10px 24px; border-radius: 99px; cursor: pointer; font-weight: 600; font-size: 14px; box-shadow: 0 4px 6px -1px rgba(59, 130, 246, 0.5); transition: all 0.2s; width: 100%;
                font-family: {button_font_stack};
            }}
            .preview-btn-apply:hover {{ transform: scale(1.05); }}
            .preview-btn-back {{
                font-family: {button_font_stack};
            }}
            
            @media (max-width: 640px) {{
                .preview-bar-container {{
                    flex-direction: column; padding: 12px 16px; gap: 12px;
                }}
                .preview-bar-left {{ width: 100%; justify-content: flex-start; }}
                .preview-bar-right {{ width: 100%; justify-content: center; }}
                .preview-bar-right form {{ flex: 1; }}
                .preview-btn-back {{ flex: 1; padding: 10px 12px; font-size: 13px; }}
                .preview-btn-apply {{ padding: 10px 12px; font-size: 13px; }}
            }}
        </style>
        <div class="preview-bar-container" dir="{text_dir}">
            <div class="preview-bar-left">
                <div style="width: 40px; height: 40px; background: linear-gradient(135deg, #3b82f6, #8b5cf6); border-radius: 8px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;">
                    <svg style="width: 20px; height: 20px; color: white;" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" /></svg>
                </div>
                <div>
                    <p style="margin: 0; font-size: 12px; color: #94a3b8; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px;">{preview_mode_label}</p>
                    <p style="margin: 0; font-size: 16px; font-weight: 700;">{theme_label}</p>
                </div>
            </div>
            <div class="preview-bar-right">
                <a href="{themes_url}" class="preview-btn-back">{back_label}</a>
                <form method="POST" action="{themes_url}" style="margin: 0; display: flex; flex: 1;">
                    <input type="hidden" name="csrfmiddlewaretoken" value="{csrf_token}">
                    <input type="hidden" name="theme" value="{profile.theme.id}">
                    <button type="submit" class="preview-btn-apply">{apply_label}</button>
                </form>
            </div>
        </div>
        """
        
        content = response.content.decode('utf-8')
        if '</body>' in content:
            content = content.replace('</body>', bar_html + '</body>')
        else:
            content += bar_html
            
        response.content = content.encode('utf-8')
        
    return response


# ------------------------------------------------------------------
# Main Portfolio Preview
# ------------------------------------------------------------------

def preview_view(request, username):
    # Handle optional @ prefix from sitemap or direct links
    clean_username = username.lstrip('@')

    user = get_object_or_404(CustomUser, username=clean_username)

    # Increment visit counter (update only the visits field to avoid a full model save)
    profile, created = Profile.objects.get_or_create(user=user)

    # Visibility Check
    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_subscription = payment and payment.is_active

    # Auto-flip to private if not subscribed
    if not has_active_subscription and profile.is_public and user.username != 'alex_mercer':
        profile.is_public = False
        profile.save(update_fields=['is_public'])

    if not profile.is_public and not _can_view_private(request, user):
        return render(request, 'errors/403_private.html', {'username': username}, status=403)

    # Don't log visits for mock user, owner visiting their own portfolio, site admins,
    # or landing-page embeds (?embed=1) so hero impressions don't inflate stats
    if (user.username != 'alex_mercer'
            and (not request.user.is_authenticated or request.user != user)
            and not _is_site_admin(request.user)
            and request.GET.get('embed') != '1'):
        profile.visits += 1
        profile.save(update_fields=['visits'])

    preview_theme_id = request.GET.get('preview_theme')
    if preview_theme_id:
        request.session['preview_theme'] = preview_theme_id
    elif user.username == 'alex_mercer':
        preview_theme_id = request.session.get('preview_theme')
    else:
        preview_theme_id = None

    personal_info = PersonalInfo.objects.filter(user=user).select_related('user').first()
    experiences = Experience.objects.filter(user=user).select_related('user').order_by('order', '-start_date', '-id')
    education = Education.objects.filter(user=user).select_related('user')
    skills = Skill.objects.filter(user=user).select_related('user')
    projects = Project.objects.filter(user=user).select_related('user', 'category')
    links = Link.objects.filter(user=user).select_related('user')
    creators = Creator.objects.filter(user=user).select_related('user')
    reviews = ClientReview.objects.filter(user=user, is_featured=True).order_by('order', '-created_at')

    # Clamp star ratings to 1-5 so malformed/legacy data can never render 0 or 6+ stars.
    reviews_list = list(reviews)
    for review in reviews_list:
        try:
            review.rating = max(1, min(5, review.rating))
        except TypeError:
            review.rating = 5

    # In theme previews, give reviews without a photo the pictures from the
    # "clients I worked with" (creators) section so avatars are never blank.
    if user.username == 'alex_mercer':
        creator_images = [c.image.name for c in creators if c.image]
        if creator_images:
            for idx, review in enumerate(reviews_list):
                if not review.image_url:
                    review.preview_image = creator_images[idx % len(creator_images)]
    reviews = reviews_list

    # Prefetch categories with annotated project counts in a SINGLE query — eliminates N+1
    project_categories = list(
        ProjectCategory.objects.filter(user=user)
        .annotate(project_count=Count('projects'))
        .order_by('id')
    )

    # Cinematic/video-editor themes need safe numeric highlights
    # Use cached querysets to avoid re-hitting the DB
    projects = projects_list = attach_uploads(projects, user, profile, show_paused=_can_view_private(request, user))
    project_count = len(projects_list)
    long_count = sum(1 for p in projects_list if p.video_type == 'long')
    reel_count = sum(1 for p in projects_list if p.video_type == 'reel')
    uncategorized_count = sum(1 for p in projects_list if getattr(p, 'category_id', None) is None)
    has_uncategorized_projects = uncategorized_count > 0

    # Build per-category project preview collages (up to 4 thumbnails each).
    # Reuses the already-materialized projects_list — no extra DB queries.
    # Identical images are skipped so a category never shows duplicate tiles;
    # projects without an image still fill a tile (rendered as a placeholder).
    previews_by_category = {}
    for p in projects_list:
        if p.category_id is not None:
            previews = previews_by_category.setdefault(p.category_id, [])
            if len(previews) < 4 and (not p.image or all(existing.image.name != p.image.name for existing in previews)):
                previews.append(p)
    for cat in project_categories:
        cat.preview_projects = previews_by_category.get(cat.id, [])
    uncategorized_previews = []
    for p in projects_list:
        if p.category_id is None:
            if len(uncategorized_previews) < 4 and (not p.image or all(existing.image.name != p.image.name for existing in uncategorized_previews)):
                uncategorized_previews.append(p)

    # Handle theme preview for demo portfolio only. This has to happen before
    # the section layout and colour palette are resolved, because both are
    # keyed by the theme in force — otherwise a preview of theme B renders
    # with theme A's registry entries (wrong accent tokens, wrong family).
    if preview_theme_id and user.username == 'alex_mercer':
        try:
            preview_theme = Theme.objects.get(id=preview_theme_id)
            if profile:
                profile.theme = preview_theme
            else:
                class MockProfile:
                    theme = preview_theme
                    is_public = True
                    visits = 0
                profile = MockProfile()
        except Theme.DoesNotExist:
            pass

    from core.section_order import resolve_section_layout, normalize_category
    category_name = (normalize_category(profile.theme.category.name)
                     if profile and profile.theme and profile.theme.category else None)
    section_layout = resolve_section_layout(profile, category_name)
    theme_background = resolve_background_palette(profile, category_name)

    context = {
        'personal_info': personal_info,
        'experiences': experiences,
        'education': education,
        'skills': skills,
        'projects': projects,
        'links': links,
        'creators': creators,
        'reviews': reviews,
        'username': clean_username,
        'project_count': project_count,
        'long_count': long_count,
        'reel_count': reel_count,
        'portfolio_user': user,
        'profile': profile,
        'uncategorized_count': uncategorized_count,
        'has_uncategorized_projects': has_uncategorized_projects,
        'uncategorized_previews': uncategorized_previews,
        # Pre-evaluated list with annotated counts — no extra DB queries in templates
        'project_categories': project_categories,
        'project_categories_count': len(project_categories),
        'is_noindex': False,
        # Without the query: ?from=instagram and campaign tags are the same page to a search engine
        'main_page_url': getattr(request, 'canonical_url', request.build_absolute_uri()).split('?')[0],
        'portfolio_canonical_url': request.build_absolute_uri(f'/{clean_username}/'),
        'section_layout': section_layout,
        'theme_background': theme_background,
        # ONLY the sections the user actually renamed — themes fall back to
        # their hard-coded headings via |default when a key is absent.
        'section_names': section_layout.get('saved_names', {}),
    }

    # Dynamic template selection based on theme
    template_name = 'portfolios/developer/developer_minimal.html'  # Default fallback

    if profile and profile.theme:
        category = profile.theme.category.name.lower().replace(" ", "_") if profile.theme.category else "theme"
        theme_name = profile.theme.name.lower().replace(" ", "_")
        # Template folder structure: portfolios/category/category_theme.html
        specific_template = f"portfolios/{category}/{category}_{theme_name}.html"

        try:
            # Check if template exists
            get_template(specific_template)
            template_name = specific_template
        except TemplateDoesNotExist:
            template_name = 'portfolios/developer/developer_minimal.html'

    response = render(request, template_name, context=context)
    return _inject_preview_bar(request, response, profile, user)


# ------------------------------------------------------------------
# Portfolio Video Sub-pages
# ------------------------------------------------------------------

def portfolio_reels(request, username):
    clean_username = username.lstrip('@')
    user = get_object_or_404(CustomUser, username=clean_username)
    profile = getattr(user, 'profile', None)
    
    preview_theme_id = request.GET.get('preview_theme') or request.session.get('preview_theme')
    can_preview = (user.username == 'alex_mercer') or (request.user.is_authenticated and request.user == user)
    
    if preview_theme_id and can_preview:
        try:
            preview_theme = Theme.objects.get(id=preview_theme_id)
            if profile:
                profile.theme = preview_theme
            else:
                class MockProfile:
                    theme = preview_theme
                profile = MockProfile()
        except Theme.DoesNotExist:
            pass

    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_subscription = payment and payment.is_active

    if not has_active_subscription and profile and profile.is_public and user.username != 'alex_mercer':
        profile.is_public = False
        profile.save(update_fields=['is_public'])

    if profile and not profile.is_public and not _can_view_private(request, user):
        return render(request, 'errors/403_private.html', {'username': username}, status=403)

    if (user.username != 'alex_mercer' and profile and not _is_site_admin(request.user)
            and (not request.user.is_authenticated or request.user != user)):
        profile.visits += 1
        profile.save(update_fields=['visits'])

    category_id = request.GET.get('category_id')
    if category_id:
        if category_id == '0':
            projects = Project.objects.filter(user=user, video_type='reel', category__isnull=True)
        else:
            projects = Project.objects.filter(user=user, video_type='reel', category_id=category_id)
    else:
        projects = Project.objects.filter(user=user, video_type='reel')
    projects = attach_uploads(projects, user, profile, show_paused=_can_view_private(request, user))

    personal_info = PersonalInfo.objects.filter(user=user).first()
    links = Link.objects.filter(user=user)

    # Dynamic template selection
    category = profile.theme.category.name.lower().replace(" ", "_") if profile and profile.theme and profile.theme.category else "video_editor"
    theme_name = profile.theme.name.lower().replace(" ", "_") if profile and profile.theme else "default"

    template = f"portfolios/{category}/{category}_{theme_name}_reels.html"
    try:
        get_template(template)
    except TemplateDoesNotExist:
        try:
            template = f"portfolios/{category}/{category}_reels.html"
            get_template(template)
        except TemplateDoesNotExist:
            template = "portfolios/video_editor/video_editor_reels.html"

    context = {
        'projects': projects,
        'type': 'Reels',
        'profile_user': user,
        'username': username,
        'personal_info': personal_info,
        'links': links,
        'category_id': category_id,
        'is_noindex': True,
        'is_subpage': True,
        'theme_background': resolve_background_palette(profile, category),
        'portfolio_canonical_url': request.build_absolute_uri(f'/{clean_username}/'),
    }
    return render(request, template, context)


def portfolio_long_videos(request, username):
    clean_username = username.lstrip('@')
    user = get_object_or_404(CustomUser, username=clean_username)
    profile = getattr(user, 'profile', None)
    
    preview_theme_id = request.GET.get('preview_theme') or request.session.get('preview_theme')
    can_preview = (user.username == 'alex_mercer') or (request.user.is_authenticated and request.user == user)
    
    if preview_theme_id and can_preview:
        try:
            preview_theme = Theme.objects.get(id=preview_theme_id)
            if profile:
                profile.theme = preview_theme
            else:
                class MockProfile:
                    theme = preview_theme
                profile = MockProfile()
        except Theme.DoesNotExist:
            pass

    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_subscription = payment and payment.is_active

    if not has_active_subscription and profile and profile.is_public and user.username != 'alex_mercer':
        profile.is_public = False
        profile.save(update_fields=['is_public'])

    if profile and not profile.is_public and not _can_view_private(request, user):
        return render(request, 'errors/403_private.html', {'username': username}, status=403)

    if (user.username != 'alex_mercer' and profile and not _is_site_admin(request.user)
            and (not request.user.is_authenticated or request.user != user)):
        profile.visits += 1
        profile.save(update_fields=['visits'])

    category_id = request.GET.get('category_id')
    if category_id:
        if category_id == '0':
            projects = Project.objects.filter(user=user, video_type='long', category__isnull=True)
        else:
            projects = Project.objects.filter(user=user, video_type='long', category_id=category_id)
    else:
        projects = Project.objects.filter(user=user, video_type='long')
    projects = attach_uploads(projects, user, profile, show_paused=_can_view_private(request, user))

    personal_info = PersonalInfo.objects.filter(user=user).first()
    links = Link.objects.filter(user=user)

    # Dynamic template selection
    category = profile.theme.category.name.lower().replace(" ", "_") if profile and profile.theme and profile.theme.category else "video_editor"
    theme_name = profile.theme.name.lower().replace(" ", "_") if profile and profile.theme else "default"

    template = f"portfolios/{category}/{category}_{theme_name}_long.html"
    try:
        get_template(template)
    except TemplateDoesNotExist:
        try:
            template = f"portfolios/{category}/{category}_long.html"
            get_template(template)
        except TemplateDoesNotExist:
            template = "portfolios/video_editor/video_editor_long.html"

    context = {
        'projects': projects,
        'type': 'Long Videos',
        'profile_user': user,
        'username': username,
        'personal_info': personal_info,
        'links': links,
        'category_id': category_id,
        'is_noindex': True,
        'is_subpage': True,
        'theme_background': resolve_background_palette(profile, category),
        'portfolio_canonical_url': request.build_absolute_uri(f'/{clean_username}/'),
    }
    return render(request, template, context)


def portfolio_video_detail(request, username, slug):
    clean_username = username.lstrip('@')
    user = get_object_or_404(CustomUser, username=clean_username)
    profile = getattr(user, 'profile', None)
    
    preview_theme_id = request.GET.get('preview_theme') or request.session.get('preview_theme')
    can_preview = (user.username == 'alex_mercer') or (request.user.is_authenticated and request.user == user)
    
    if preview_theme_id and can_preview:
        try:
            preview_theme = Theme.objects.get(id=preview_theme_id)
            if profile:
                profile.theme = preview_theme
            else:
                class MockProfile:
                    theme = preview_theme
                profile = MockProfile()
        except Theme.DoesNotExist:
            pass

    payment = UserPayment.objects.filter(user=user, status='paid').last()
    has_active_subscription = payment and payment.is_active

    if not has_active_subscription and profile and profile.is_public and user.username != 'alex_mercer':
        profile.is_public = False
        profile.save(update_fields=['is_public'])

    if profile and not profile.is_public and not _can_view_private(request, user):
        return render(request, 'errors/403_private.html', {'username': username}, status=403)

    personal_info = PersonalInfo.objects.filter(user=user).first()
    category_id = request.GET.get('category_id')

    project = get_object_or_404(Project, user=user, slug=slug)
    if category_id:
        if category_id == '0':
            other_videos = Project.objects.filter(user=user, video_type='long', category__isnull=True).exclude(id=project.id)
        else:
            other_videos = Project.objects.filter(user=user, video_type='long', category_id=category_id).exclude(id=project.id)
    else:
        if project.category:
            other_videos = Project.objects.filter(user=user, video_type='long', category=project.category).exclude(id=project.id)
        else:
            other_videos = Project.objects.filter(user=user, video_type='long', category__isnull=True).exclude(id=project.id)

    attach_uploads([project], user, profile, show_paused=True)
    other_videos = attach_uploads(other_videos, user, profile, show_paused=_can_view_private(request, user))

    # Dynamic template selection
    category = profile.theme.category.name.lower().replace(" ", "_") if profile and profile.theme and profile.theme.category else "video_editor"
    theme_name = profile.theme.name.lower().replace(" ", "_") if profile and profile.theme else "default"

    template = f"portfolios/{category}/{category}_{theme_name}_detail.html"
    try:
        get_template(template)
    except TemplateDoesNotExist:
        try:
            template = f"portfolios/{category}/{category}_detail.html"
            get_template(template)
        except TemplateDoesNotExist:
            template = "portfolios/video_editor/video_editor_detail.html"

    context = {
        'project': project,
        'profile_user': user,
        'personal_info': personal_info,
        'other_videos': other_videos,
        'username': username,
        'category_id': category_id,
        'is_noindex': True,
        'is_subpage': True,
        'theme_background': resolve_background_palette(profile, category),
        'portfolio_canonical_url': request.build_absolute_uri(f'/{clean_username}/'),
    }
    return render(request, template, context)


def portfolio_category_detail(request, username, category_id):
    clean_username = username.lstrip('@')
    user = get_object_or_404(CustomUser, username=clean_username)
    profile = getattr(user, 'profile', None)

    preview_theme_id = request.GET.get('preview_theme') or request.session.get('preview_theme')
    can_preview = (user.username == 'alex_mercer') or (request.user.is_authenticated and request.user == user)
    
    if preview_theme_id and can_preview:
        try:
            preview_theme = Theme.objects.get(id=preview_theme_id)
            if profile:
                profile.theme = preview_theme
            else:
                class MockProfile:
                    theme = preview_theme
                profile = MockProfile()
        except Theme.DoesNotExist:
            pass

    personal_info = PersonalInfo.objects.filter(user=user).first()

    if int(category_id) == 0:
        class MockCategory:
            id = 0
            name = 'Other Videos'
            description = 'Uncategorized projects and videos.'
        category = MockCategory()
        projects = Project.objects.filter(user=user, category__isnull=True)
    else:
        category = get_object_or_404(ProjectCategory, user=user, id=category_id)
        projects = Project.objects.filter(user=user, category=category)
    projects = attach_uploads(projects, user, profile, show_paused=_can_view_private(request, user))

    # simple view tracking
    cat_key = f'viewed_category_{category.id}'
    if not request.session.get(cat_key, False):
        if profile and hasattr(profile, 'save') and user.username != 'alex_mercer' and (not request.user.is_authenticated or request.user != user):
            profile.visits += 1
            profile.save(update_fields=['visits'])
        request.session[cat_key] = True

    # Dynamic template selection
    category_slug = profile.theme.category.name.lower().replace(" ", "_") if profile and profile.theme and profile.theme.category else "video_editor"
    theme_name = profile.theme.name.lower().replace(" ", "_") if profile and profile.theme else "default"

    template = f"portfolios/{category_slug}/{category_slug}_{theme_name}_category.html"
    try:
        get_template(template)
    except TemplateDoesNotExist:
        try:
            template = f"portfolios/{category_slug}/{category_slug}_category.html"
            get_template(template)
        except TemplateDoesNotExist:
            template = "portfolios/video_editor/video_editor_categories_long.html"

    context = {
        'portfolio_user': user,
        'profile': profile,
        'category': category,
        'projects': projects,
        'personal_info': personal_info,
        'username': username,
        'is_noindex': True,
        'is_subpage': True,
        'theme_background': resolve_background_palette(profile, category_slug),
        'portfolio_canonical_url': request.build_absolute_uri(f'/{clean_username}/'),
    }
    return render(request, template, context)
