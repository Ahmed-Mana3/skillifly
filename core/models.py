from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator
from datetime import date
from django.utils.text import slugify
import uuid

from core.storage import private_storage

# 1. Custom User Model
class CustomUser(AbstractUser):
    email = models.EmailField(max_length=254, unique=True)

    def __str__(self):
        return self.username

    @property
    def has_active_subscription(self):
        """True when the most recent paid payment is still inside its window.

        Mirrors the ``UserPayment.objects.filter(user=..., status='paid').last()``
        check used across the app, in one place.
        """
        payment = UserPayment.objects.filter(user=self, status='paid').last()
        return bool(payment and payment.is_active)

    @property
    def annual_plan_ends_at(self):
        """When the latest paid annual plan ends (or ended); None if there never was one."""
        payments = UserPayment.objects.filter(
            user=self, status='paid', subscription__days__gte=365
        ).select_related('subscription')
        return max((p.expiration_date for p in payments), default=None)

    @property
    def has_active_annual_plan(self):
        """Video uploads (and playing them on the portfolio) come with the annual plan only."""
        from django.utils import timezone
        ends_at = self.annual_plan_ends_at
        return bool(ends_at and ends_at > timezone.now())

    @property
    def video_quota(self):
        """How many videos this user may keep uploaded: the annual plan's own, the packs running now,
        and any an admin granted by hand (``Profile.extra_videos``). 0 without an annual plan."""
        from django.conf import settings
        from django.db.models import Sum
        from django.utils import timezone
        if not self.has_active_annual_plan:
            return 0
        now = timezone.now()
        packs = self.storage_packs.filter(
            status='paid', starts_at__lte=now, expires_at__gt=now).aggregate(n=Sum('video_count'))['n'] or 0
        granted = getattr(getattr(self, 'profile', None), 'extra_videos', 0) or 0
        return settings.VIDEO_ANNUAL_VIDEOS + packs + granted

    @property
    def videos_used(self):
        """Uploads that are live or in flight. Counted from the Video rows, so it never drifts;
        a failed upload stops counting at once."""
        return Video.objects.filter(
            user=self, storage='r2', status__in=('pending', 'processing', 'ready')).count()

    @property
    def videos_left(self):
        return max(0, self.video_quota - self.videos_used)

    @property
    def storage_used_bytes(self):
        """Bytes the user's uploads take (shown to admins; the limit itself is a count)."""
        from django.db.models import Sum
        total = Video.objects.filter(
            user=self, status__in=('pending', 'processing', 'ready')
        ).aggregate(total=Sum('size_bytes'))['total']
        return total or 0

# 1b. User Account Type (kept separate from CustomUser so auth data stays clean)
class UserAccount(models.Model):
    ACCOUNT_TYPE_CHOICES = [
        ('editor', 'Editor'),
        ('client', 'Client'),
        ('school_admin', 'School Admin'),
    ]
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name='user_account')
    account_type = models.CharField(
        max_length=15,
        choices=ACCOUNT_TYPE_CHOICES,
        default='editor',
        help_text="editor = builds a portfolio, client = hires editors, school_admin = manages a school",
    )
    school = models.ForeignKey(
        'School',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='admins',
        help_text="Set only for school_admin accounts — the school this user manages",
    )
    signup_lang = models.CharField(
        max_length=2, blank=True, default='',
        help_text="Language the user signed up in ('en' | 'ar'); picks the language of emails.",
    )
    email_opt_out = models.BooleanField(
        default=False,
        help_text="User unsubscribed from onboarding nudge emails.",
    )
    # Full-screen launch checklist after signup (see core/launch.py).
    LAUNCH_STATUS_CHOICES = [
        ('', 'Not in the launch flow'),
        ('active', 'In progress'),
        ('done', 'Finished'),
    ]
    launch_status = models.CharField(
        max_length=10, blank=True, default='', choices=LAUNCH_STATUS_CHOICES,
        help_text="Launch checklist state. Set to 'In progress' at signup while the checklist is enabled; "
                  "accounts created before it stay empty and are never sent to it.",
    )
    launch_theme_picked = models.BooleanField(
        default=False,
        help_text="The user chose a theme during the launch checklist (the auto-assigned default doesn't count).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Account"
        verbose_name_plural = "User Accounts"

    def __str__(self):
        extra = f" @ {self.school}" if self.school else ""
        return f"{self.user.username} ({self.account_type}{extra})"

class HeardAboutResponse(models.Model):
    """One answer per user to "how did you hear about Skillifly?" (core/survey.py). Worth bonus XP."""
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name='heard_about_response')
    source = models.CharField(max_length=20)
    detail = models.CharField(max_length=200, blank=True, default='', help_text="Free text, used for 'Other' and 'A friend'.")
    xp_awarded = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "How-they-heard answer"
        verbose_name_plural = "How-they-heard answers"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username}: {self.source}"


class EmailOTP(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name='email_otp')
    otp = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    #: Wrong codes allowed before the user must request a fresh one.
    MAX_ATTEMPTS = 5
    #: Minutes a code stays valid. Paired with MAX_ATTEMPTS: a longer window is
    #: only safe because guesses are capped.
    LIFETIME_MINUTES = 30

    def is_expired(self):
        from django.utils import timezone
        import datetime
        return timezone.now() > self.created_at + datetime.timedelta(minutes=self.LIFETIME_MINUTES)

    @property
    def is_locked(self):
        return self.attempts >= self.MAX_ATTEMPTS

# 2. Categories for Themes (e.g., Creative, Corporate, Minimal)
class Category(models.Model):
    name = models.CharField(max_length=200, unique=True)
    
    class Meta:
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name

# 3. Themes available for the Portfolio
class Theme(models.Model):
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=254)
    use_num = models.IntegerField(default=0)
    # Manual position in the themes gallery (set from /manage/themes/).
    # NULL = not placed yet; those fall back to "Video Editor first, most used first".
    display_order = models.PositiveIntegerField(null=True, blank=True)
    preview_image = models.ImageField(upload_to='themes/', blank=True, null=True)

    def __str__(self):
        return f"{self.name} ({self.category})"

# 4. User Profile (Extends User Data)
class Profile(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="profile")
    theme = models.ForeignKey(Theme, null=True, blank=True, on_delete=models.SET_NULL)
    is_deleted = models.BooleanField(default=False)
    bio = models.TextField(blank=True, null=True)
    picture = models.ImageField(upload_to='profile_pics/', blank=True, null=True)
    phone_number = models.CharField(max_length=20, blank=True)
    visits = models.PositiveIntegerField(default=0)
    is_public = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True)
    section_order = models.JSONField(blank=True, default=list, help_text="Ordered list of section keys for portfolio display")
    section_visibility = models.JSONField(blank=True, default=dict, help_text="Map of section key -> bool controlling portfolio section visibility")
    section_names = models.JSONField(blank=True, default=dict, help_text="Map of section key -> custom display name(s) shown on the portfolio")
    theme_settings = models.JSONField(blank=True, default=dict, help_text="Per-theme appearance overrides, e.g. {'background': '#0A0E27'}. Only honoured by themes listed in core.theme_colors.BACKGROUND_ENABLED_THEMES.")

    # Uploads are counted in videos (CustomUser.video_quota): the plan's own, bought packs
    # (StoragePack) and this, granted by hand in the admin.
    extra_videos = models.PositiveSmallIntegerField(
        default=0,
        help_text="Extra uploaded videos granted by hand, on top of the annual plan and bought packs.",
    )
    storage_addon_bytes = models.BigIntegerField(
        default=0,
        help_text="No longer used: uploads are now counted in videos (see extra_videos).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile: {self.user.username}"


class PersonalInfo(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="personal_info")
    full_name = models.CharField(max_length=254)
    title =  models.CharField(max_length=500)
    email = models.EmailField()
    phone =  models.CharField(max_length=20)
    bio = models.TextField()
    booking_url = models.CharField(max_length=500, blank=True, null=True)
    # null: rows created before this field existed have an unknown creation time.
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    # The user chose this title (typed it, or kept the one filled in at signup). Lets the
    # signup default ("Video Editor") count as their real title once they confirm it.
    title_confirmed = models.BooleanField(default=False)

    def __str__(self):
        return f"PersonalInfo: {self.full_name}"

# 5. Work Experience
class Experience(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="experiences")
    title = models.CharField(max_length=254)
    company = models.CharField(max_length=254)
    start_date = models.DateField()
    still_working = models.BooleanField(default=False)
    end_date = models.DateField(blank=True, null=True)
    duration = models.DecimalField(max_digits=3 ,decimal_places=1)
    details = models.TextField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ['order', '-start_date', '-id']

    def __str__(self):
        return f"{self.title} at {self.company}"

# 6. Education
class Education(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="education")
    school = models.CharField(max_length=254)
    degree = models.CharField(max_length=254)
    field = models.CharField(max_length=254)
    grade_year = models.DateField()

    def __str__(self):
        return f"{self.degree} - {self.school}"

# 7. Skills
class Skill(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="skills")
    name = models.CharField(max_length=500)


    def __str__(self):
        return self.name

# 8. Portfolio Projects
class ProjectCategory(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="project_categories")
    name = models.CharField(max_length=254)
    thumbnail = models.ImageField(upload_to='project_categories/', blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Project Categories"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.user.username})"

class Project(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="projects")
    category = models.ForeignKey(ProjectCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')
    title = models.CharField(max_length=500)
    url = models.CharField(max_length=500, blank=True, null=True)
    details = models.TextField(null=True, blank=True)
    image = models.ImageField(upload_to='projects/', blank=True, null=True)
    video_type = models.CharField(
        max_length=10, 
        choices=[('long', 'Long Video'), ('reel', 'Short/Reel')], 
        default='long'
    )
    slug = models.SlugField(max_length=550, blank=True, null=True)
    media_width = models.PositiveIntegerField(null=True, blank=True, help_text="True video width in px (probed, used to size the player box)")
    media_height = models.PositiveIntegerField(null=True, blank=True, help_text="True video height in px (probed, used to size the player box)")
    order = models.PositiveIntegerField(default=0, db_index=True, help_text="Order of appearance on the portfolio")
    # null: rows created before this field existed have an unknown creation time.
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    class Meta:
        ordering = ['order', 'id']

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title) or "video"
            # Ensure slug is unique per user
            unique_slug = base_slug
            counter = 1
            while Project.objects.filter(user=self.user, slug=unique_slug).exists():
                unique_slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = unique_slug
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} ({self.get_video_type_display()})"

    @property
    def youtube_id(self):
        import re
        if not self.url: return None
        if 'youtu' in self.url:
            m = re.search(r'(?:youtu\.be\/|youtube\.com\/(?:shorts\/|(?:v|e(?:mbed)?)\/|.*[?&]v=))([^"&?\/\s]{11})', self.url)
            return m.group(1) if m else None
        return None

    @property
    def vimeo_id(self):
        import re
        if not self.url: return None
        if 'vimeo' in self.url:
            m = re.search(r'vimeo\.com\/(?:video\/)?([0-9]+)', self.url)
            return m.group(1) if m else None
        return None

    @property
    def embed_url(self):
        """Return an embeddable player URL for the project's video, or None."""
        import re
        if not self.url:
            return None
        # Videos uploaded through Cloudflare Stream (see the Video model).
        if 'cloudflarestream.com' in self.url:
            # A /watch link is a share page, not an embeddable player. Normalise
            # it so server-rendered themes that use embed_url directly still play.
            return re.sub(r'/watch(\?.*)?$', '/iframe', self.url)
        yt = self.youtube_id
        if yt:
            return f'https://www.youtube.com/embed/{yt}'
        vm = self.vimeo_id
        if vm:
            return f'https://player.vimeo.com/video/{vm}'
        if 'instagram.com' in self.url:
            m = re.search(r'instagram\.com\/reel\/([A-Za-z0-9_-]+)', self.url)
            if m:
                return f'https://www.instagram.com/reel/{m.group(1)}/embed/'
        if 'drive.google.com' in self.url:
            m = re.search(r'\/file\/d\/([A-Za-z0-9_-]+)', self.url)
            if m:
                return f'https://drive.google.com/file/d/{m.group(1)}/preview'
        if 'facebook.com' in self.url or 'fb.watch' in self.url:
            m = re.search(r'(?:facebook\.com\/|fb\.watch\/)([\w\.\/-]+)', self.url)
            if m:
                return f'https://www.facebook.com/plugins/video.php?href={self.url}'
        return None

    @property
    def uploaded_video(self):
        """The ready Cloudflare Stream upload attached to this project, if any."""
        video = self.videos.filter(status='ready', storage='stream').order_by('-updated_at').first()
        return video


# 8b. Uploaded videos
class Video(models.Model):
    """A video file the user uploaded. The bytes never pass through Django.

    ``storage='r2'`` (every new upload): a 1080p MP4 in the private R2 bucket, see
    :mod:`core.r2_video`. The browser compresses it, uploads it in parts with signed
    links, and visitors stream it with signed links (:mod:`core.video_access`).

    ``storage='stream'``: the earlier Cloudflare Stream uploads (:mod:`core.cloudflare_stream`).
    """

    STORAGE_CHOICES = [('stream', 'Cloudflare Stream'), ('r2', 'Cloudflare R2')]

    STATUS_CHOICES = [
        ('pending', 'Pending Upload'),
        ('processing', 'Processing'),
        ('ready', 'Ready'),
        ('error', 'Error'),
    ]

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='videos')
    project = models.ForeignKey(
        Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='videos'
    )
    cloudflare_uid = models.CharField(max_length=64, unique=True, db_index=True)  # 'r2-<hex>' for R2 uploads
    storage = models.CharField(max_length=10, choices=STORAGE_CHOICES, default='stream')
    r2_key = models.CharField(max_length=200, blank=True, default='')
    r2_upload_id = models.TextField(blank=True, default='')  # multipart upload in progress; cleared when done
    poster = models.ImageField(upload_to='video_posters/', blank=True, null=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    title = models.CharField(max_length=255, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    thumbnail_url = models.URLField(max_length=500, blank=True)
    playback_hls_url = models.URLField(max_length=500, blank=True)
    playback_dash_url = models.URLField(max_length=500, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title or self.cloudflare_uid} ({self.get_status_display()})"

    @property
    def is_ready(self):
        return self.status == 'ready'

    @property
    def embed_url(self):
        """Cloudflare's own iframe player — plays in every browser, no HLS.js."""
        from django.conf import settings
        return (
            f"https://{settings.CLOUDFLARE_STREAM_CUSTOMER_SUBDOMAIN}"
            f"/{self.cloudflare_uid}/iframe"
        )

    @property
    def watch_url(self):
        from django.conf import settings
        return f"https://{settings.CLOUDFLARE_STREAM_CUSTOMER_SUBDOMAIN}/{self.cloudflare_uid}"

    def duration_display(self):
        if not self.duration_seconds:
            return ''
        total = int(round(self.duration_seconds))
        minutes, seconds = divmod(total, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

# 9. Social/External Links

class Link(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="links")
    platform = models.CharField(max_length=254)
    url = models.CharField(max_length=500)

    def __str__(self):
        return f"{self.platform}: {self.user.username}"

class Subscription(models.Model):
    duration = models.IntegerField()
    days = models.IntegerField()
    name = models.CharField(max_length=254)

    def __str__(self):
        return f"{self.name}: {self.duration}"

class UserPayment(models.Model):
    user = models.ForeignKey(CustomUser, null=True, on_delete=models.SET_NULL)
    subscription = models.ForeignKey(Subscription, blank=True, null=True, on_delete=models.SET_NULL)
    amount = models.DecimalField(max_digits=8, decimal_places=2, default=0.00)
    status = models.CharField(max_length=20, default='pending')
    fawaterk_intent_key = models.CharField(max_length=255, unique=True, null=True, blank=True)
    discount_code_used = models.CharField(max_length=50, null=True, blank=True)
    date = models.DateTimeField(auto_now_add=True)
    # Time left on the user's running plan when this payment became paid.
    # Renewing early adds the new plan on top instead of restarting from today.
    carried_over = models.DurationField(null=True, blank=True)

    def __str__(self):
        user_name = self.user.username if self.user else "Unknown User"
        sub_duration = self.subscription.duration if self.subscription else "No Subscription"
        return f"{user_name} - {sub_duration} - {self.status}"

    @property
    def expiration_date(self):
        from datetime import timedelta
        if not (self.subscription and self.date):
            return None
        return self.date + timedelta(days=self.subscription.days) + (self.carried_over or timedelta(0))

    @property
    def is_active(self):
        from django.utils import timezone
        if self.status == 'paid' and self.subscription:
            return self.expiration_date > timezone.now()
        return False

    @property
    def total_days(self):
        """Length of this payment's whole window, carried-over time included."""
        if not self.subscription:
            return 0
        return self.subscription.days + (self.carried_over.days if self.carried_over else 0)

    def save(self, *args, **kwargs):
        if self.status == 'paid' and self.user_id and self._becoming_paid():
            self.carried_over = self._remaining_on_running_plan()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = {*kwargs['update_fields'], 'carried_over'}
        super().save(*args, **kwargs)

    def _becoming_paid(self):
        if self._state.adding:
            return True
        previous = UserPayment.objects.filter(pk=self.pk).values_list('status', flat=True).first()
        return previous != 'paid'

    def _remaining_on_running_plan(self):
        """Time between this payment's start and the latest end of the user's other paid plans."""
        from django.utils import timezone
        start = self.date or timezone.now()
        latest_end = None
        others = (UserPayment.objects.filter(user_id=self.user_id, status='paid')
                  .exclude(pk=self.pk).select_related('subscription'))
        for payment in others:
            end = payment.expiration_date
            if end and (latest_end is None or end > latest_end):
                latest_end = end
        if latest_end and latest_end > start:
            return latest_end - start
        return None
        
class StoragePack(models.Model):
    """10 extra uploaded videos an annual subscriber bought for a year.

    Kept apart from UserPayment on purpose: the app reads a user's latest UserPayment as their
    plan, so a purchase stored there would switch their portfolio off.
    When a pack ends, the newest videos over the remaining count are deleted after
    VIDEO_RETENTION_DAYS (core/video_access.py) unless the user renews.
    """
    STATUS_CHOICES = [('pending', 'Pending'), ('paid', 'Paid'), ('rejected', 'Rejected')]
    DAYS = 365

    user = models.ForeignKey(CustomUser, null=True, on_delete=models.SET_NULL, related_name='storage_packs')
    video_count = models.PositiveSmallIntegerField(default=10)
    size_bytes = models.BigIntegerField(null=True, blank=True, help_text="Only on packs sold as 10 GB, before 2026-12-18.")
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    renews = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='renewals')
    fawaterk_intent_key = models.CharField(max_length=255, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user} - {self.video_count} videos - {self.status}"

    @property
    def is_active(self):
        from django.utils import timezone
        return bool(self.status == 'paid' and self.starts_at <= timezone.now() < self.expires_at)

    def activate(self):
        """Start the year. Renewing early starts when the old pack ends, so no day is lost."""
        from datetime import timedelta
        from django.utils import timezone
        if self.starts_at is None:
            now = timezone.now()
            old_end = self.renews.expires_at if self.renews and self.renews.status == 'paid' else None
            self.starts_at = max(now, old_end) if old_end else now
        self.expires_at = self.starts_at + timedelta(days=self.DAYS)
        self.status = 'paid'
        self.save()

    def switch_off(self):
        """The receipt was rejected: the space stops now, with the usual grace period for the videos."""
        from django.utils import timezone
        now = timezone.now()
        self.status = 'rejected'
        self.expires_at = min(self.expires_at or now, now)
        self.save(update_fields=['status', 'expires_at'])


class DiscountCode(models.Model):
    code = models.CharField(max_length=50, unique=True)
    discount_percentage = models.PositiveIntegerField(default=0, help_text="Percentage discount (0-100)")
    owner = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="owned_coupons", help_text="The user who owns/generated this coupon")
    usage_count = models.PositiveIntegerField(default=0, help_text="Number of times this coupon has been used successfully")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.code = self.code.upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} ({self.discount_percentage}%) - Owner: {self.owner.username}"



class ManualPayment(models.Model):
    """Tracks InstaPay / Vodafone Cash receipt submissions verified by Gemini AI."""
    STATUS_CHOICES = [
        ('pending',  'Pending Verification'),
        ('verified', 'Verified'),
        ('rejected', 'Rejected'),
        ('needs_review', 'Needs Manual Review'),
    ]
    PAYMENT_METHOD_CHOICES = [
        ('vodafone', 'Vodafone Cash'),
        ('instapay', 'InstaPay'),
    ]

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='manual_payments')
    plan_type = models.CharField(max_length=20)                   # 'monthly' | 'pro_annual' | 'storage_10gb' (legacy: 'pro_monthly')
    amount_expected = models.DecimalField(max_digits=8, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='vodafone')
    sender_identifier = models.CharField(max_length=500)          # phone number or instapay handle
    receipt_image = models.ImageField(upload_to='receipts/', storage=private_storage)  # private R2 bucket in production
    status = models.CharField(max_length=20, default='pending', choices=STATUS_CHOICES)
    rejection_reason = models.TextField(blank=True, null=True)
    discount_code_used = models.CharField(max_length=50, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # The plan this receipt switched on. Older receipts have none; core/receipts.py matches them by user, amount and time.
    user_payment = models.ForeignKey('UserPayment', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Set instead of user_payment when the receipt paid for extra storage.
    storage_pack = models.ForeignKey('StoragePack', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Set when someone on the team looked at the receipt on /manage/receipts/. Empty = still in the review queue.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    def __str__(self):
        return f"{self.user.username} | {self.payment_method} | {self.status}"


class SiteSettings(models.Model):
    banner_discount_percentage = models.PositiveIntegerField(default=25, help_text="Discount percentage to show in the dashboard banner.")
    banner_coupon_code = models.CharField(max_length=50, default="SKILLIFLY2026", help_text="Coupon code to show in the banner.")
    banner_is_active = models.BooleanField(default=True, help_text="Whether the payment banner is enabled globally.")

    # Homepage hero showcase — the fake-browser tabs under the hero CTAs.
    showcase_themes = models.JSONField(
        default=list, blank=True,
        help_text="Ordered list of theme slugs shown as tabs on the landing page, e.g. ['creative_white','animated_dark','monochrome','categories'].",
    )
    showcase_default_theme = models.CharField(
        max_length=100, blank=True, default='',
        help_text="Theme slug loaded first in the hero showcase (must be one of showcase_themes).",
    )
    showcase_auto_rotate = models.BooleanField(
        default=True,
        help_text="Automatically rotate through the shown themes until a visitor interacts.",
    )
    showcase_zoom = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(10), MaxValueValidator(100)],
        help_text="Zoom % of the embedded portfolio preview (100 = full size, 50 = zoomed out to half).",
    )
    showcase_overrides = models.JSONField(
        default=dict, blank=True,
        help_text="Map of theme slug to a username whose portfolio is pinned for that tab ('' or missing = auto-pick the best available).",
    )

    # Editor onboarding v2 (see ONBOARDING_V2_PLAN.md)
    onboarding_v2_enabled = models.BooleanField(
        default=False,
        help_text="New editor onboarding: welcome page, first-run dashboard, reveal bar.",
    )
    default_editor_theme = models.ForeignKey(
        'Theme', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        help_text="Theme auto-assigned to new editors. Must not need a profile photo "
                  "(not Animated / Animated Dark / Creative White). Empty = Video Editor > Creative.",
    )
    defer_email_verification = models.BooleanField(
        default=False,
        help_text="Let new editors in before they enter the email code; require it before publishing or paying.",
    )
    nudges_enabled = models.BooleanField(
        default=False,
        help_text="Send automated onboarding nudge emails (needs the send_onboarding_nudges timer).",
    )
    launch_checklist_enabled = models.BooleanField(
        default=True,
        help_text="Send new editors through the full-screen launch checklist after signup "
                  "(about you, first video, theme, skills, then their portfolio). Takes precedence over the welcome page.",
    )
    # See BUILDER_AUTOSAVE_PLAN.md
    builder_autosave_enabled = models.BooleanField(
        default=False,
        help_text="The portfolio builder saves each change as the user types, instead of a Save button.",
    )

    class Meta:
        verbose_name = "Site Settings"
        verbose_name_plural = "Site Settings"

    def __str__(self):
        return "Global Site Settings"


class Review(models.Model):
    """Website/platform reviews shown on the Skillifly landing page."""
    reviewer = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name="website_reviews", help_text="The authenticated user who submitted this review (null = admin/manual)")
    user_name = models.CharField(max_length=254)
    user_title = models.CharField(max_length=254, blank=True, null=True, help_text="e.g. Video Editor, Frontend Developer")
    user_image = models.ImageField(upload_to='reviews/', blank=True, null=True)
    content = models.TextField()
    rating = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="1 to 5 stars",
    )
    is_featured = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0, help_text="Order of appearance on landing page")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', '-created_at']

    def __str__(self):
        return f"Review by {self.user_name}"

    @property
    def image_url(self):
        if self.user_image and hasattr(self.user_image, 'url'):
            return self.user_image.url
        if self.reviewer_id:
            profile = getattr(self.reviewer, 'profile', None)
            if profile is not None and profile.picture and hasattr(profile.picture, 'url'):
                return profile.picture.url
        return None

    @property
    def image_name(self):
        if self.user_image:
            return self.user_image.name
        if self.reviewer_id:
            profile = getattr(self.reviewer, 'profile', None)
            if profile is not None and profile.picture:
                return profile.picture.name
        preview = getattr(self, 'preview_image', None)
        if preview:
            return preview
        return None

    @property
    def initials(self):
        if not self.user_name:
            return "SF"
        parts = self.user_name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return self.user_name[:2].upper()

class ClientReview(models.Model):
    """Reviews clients leave on an editor's portfolio."""
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="reviews", help_text="The portfolio owner this review is about")
    reviewer = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviews_given", help_text="The client who wrote this review")
    user_name = models.CharField(max_length=254)
    user_title = models.CharField(max_length=254, blank=True, null=True, help_text="e.g. Video Editor, Frontend Developer")
    user_image = models.ImageField(upload_to='reviews/', blank=True, null=True)
    content = models.TextField()
    rating = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="1 to 5 stars",
    )
    is_featured = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0, help_text="Order of appearance on the portfolio")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', '-created_at']

    def __str__(self):
        return f"Review by {self.user_name}"

    @property
    def image_url(self):
        if self.user_image and self.user_image.storage.exists(self.user_image.name):
            return self.user_image.url
        if self.reviewer_id:
            profile = getattr(self.reviewer, 'profile', None)
            if profile is not None and profile.picture and profile.picture.storage.exists(profile.picture.name):
                return profile.picture.url
        return None

    @property
    def image_name(self):
        if self.user_image and self.user_image.storage.exists(self.user_image.name):
            return self.user_image.name
        if self.reviewer_id:
            profile = getattr(self.reviewer, 'profile', None)
            if profile is not None and profile.picture and profile.picture.storage.exists(profile.picture.name):
                return profile.picture.name
        preview = getattr(self, 'preview_image', None)
        if preview:
            return preview
        return None

    @property
    def initials(self):
        if not self.user_name:
            return "SF"
        parts = self.user_name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return self.user_name[:2].upper()


class FreeEdit(models.Model):
    """One free edit the Skillifly team gives a client, paid for by Skillifly.

    The team grants it from /manage/free-edits/; the client spends it on any
    Skillifly editor from /client_dashboard/free-edit/ by sending a brief; the
    team then runs the job with that editor and marks it delivered. One row is
    one edit. Logic lives in core/client_hub.py.
    """
    STATUS_CHOICES = [
        ('available', 'Available'),
        ('requested', 'Requested'),
        ('in_progress', 'In progress'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    ]
    FORMAT_CHOICES = [
        ('reel', 'Short / Reel'),
        ('long', 'Long video'),
    ]

    SOURCE_CHOICES = [
        ('gift', 'Gift from the team'),
        ('loyalty', 'Rewards: 3rd service on us'),
    ]

    client = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='free_edits')
    granted_by = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='gift',
                              help_text="Loyalty rows are created automatically by core/rewards.py.")
    note = models.CharField(max_length=200, blank=True, default='', help_text="Internal: why it was granted. The client never sees it.")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='available', db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Empty = never expires. Only unused edits expire.")

    # Filled in when the client spends it.
    editor = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='free_edits_assigned')
    video_format = models.CharField(max_length=10, choices=FORMAT_CHOICES, blank=True, default='')
    brief = models.TextField(blank=True, default='')
    footage_url = models.URLField(max_length=500, blank=True, default='')
    delivered_url = models.URLField(max_length=500, blank=True, default='', help_text="Link to the finished video, shown to the client.")

    created_at = models.DateTimeField(auto_now_add=True)
    requested_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Free edit"
        verbose_name_plural = "Free edits"

    def __str__(self):
        return f"Free edit for {self.client.username} ({self.status})"

    @property
    def is_expired(self):
        from django.utils import timezone
        return self.status == 'available' and self.expires_at is not None and self.expires_at <= timezone.now()

    @property
    def is_usable(self):
        return self.status == 'available' and not self.is_expired


class ClientService(models.Model):
    """A paid service a client got from an editor: it earns Skillifly Rewards points once confirmed.

    Hires happen off-platform (WhatsApp, booking links), so a row starts either as a client's
    claim ('pending', from /client_dashboard/rewards/) or is logged straight away by the team
    ('confirmed', from /manage/free-edits/). Rules live in core/rewards.py.
    """
    STATUS_CHOICES = [
        ('pending', 'Waiting for confirmation'),
        ('confirmed', 'Confirmed'),
        ('rejected', 'Not confirmed'),
    ]

    client = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='services_received')
    editor = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    title = models.CharField(max_length=200, help_text="What was made, e.g. '3 reels for our coffee shop'.")
    amount = models.PositiveIntegerField(null=True, blank=True, help_text="Price in EGP, if known.")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True)
    logged_by = models.ForeignKey(CustomUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Client service"
        verbose_name_plural = "Client services"

    def __str__(self):
        return f"{self.client.username}: {self.title} ({self.status})"


# 11. Showcase / Live Examples
class Showcase(models.Model):
    profile = models.OneToOneField(Profile, on_delete=models.CASCADE, related_name="showcase")
    title = models.CharField(max_length=200, blank=True, help_text="Optional custom title for the showcase")
    description = models.TextField(blank=True, help_text="Short description of the user or their work")
    preview_image = models.ImageField(upload_to='showcase/', blank=True, null=True, help_text="Custom preview image (defaults to profile pic if empty)")
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', '-created_at']

    @classmethod
    def published(cls):
        """Showcases whose portfolio page is actually reachable.

        Used by every public surface that lists portfolios (/examples/,
        /ar/examples/, /hire/, /ar/hire/ and the landing page) so they never
        advertise a card that 403s: a hidden or deleted profile is private, and
        client accounts are buyers rather than talent.
        """
        return cls.objects.filter(
            is_active=True,
            profile__is_public=True,
            profile__is_deleted=False,
        ).exclude(profile__user__user_account__account_type='client')


# 12. SEO Settings
class SEOSettings(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="seo_settings")
    meta_title = models.CharField(max_length=255, blank=True, null=True, help_text="Custom browser title tag")
    meta_description = models.TextField(blank=True, null=True, help_text="Custom meta description for search engines")
    meta_keywords = models.CharField(max_length=500, blank=True, null=True, help_text="Comma-separated keywords")
    
    # social sharing
    og_title = models.CharField(max_length=255, blank=True, null=True, help_text="Title for social media sharing")
    og_description = models.TextField(blank=True, null=True, help_text="Description for social media sharing")
    og_image = models.ImageField(upload_to='seo_images/', blank=True, null=True, help_text="Custom image for social media sharing")

    def __str__(self):
        return f"SEO Settings: {self.user.username}"

class CustomDomain(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="custom_domain")
    domain = models.CharField(max_length=255, blank=True, default='', help_text="The custom domain name (e.g., example.com)")
    is_active = models.BooleanField(default=False)
    dns_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Only enforce uniqueness on non-empty domains so multiple users
        # can have an empty domain (no domain set yet).
        constraints = [
            models.UniqueConstraint(
                fields=['domain'],
                condition=models.Q(domain__gt=''),
                name='unique_nonempty_domain',
            )
        ]

    def __str__(self):
        return f"{self.domain} ({self.user.username})"

class AnalyticsVisit(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="analytics_visits")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    country = models.CharField(max_length=100, default="Unknown")
    city = models.CharField(max_length=100, default="Unknown")
    user_agent = models.TextField(null=True, blank=True)
    # The site the visitor came from. Rows with an empty landing_page are older: their referer is the
    # address of the portfolio page itself (analytics/sources.py reads both kinds).
    referer = models.TextField(null=True, blank=True)
    landing_page = models.CharField(max_length=500, blank=True, default="", db_default="")
    # One browser tab = one visit. visitor_id is a random id kept by the browser, so a second visit is recognised.
    session_id = models.CharField(max_length=255, db_index=True)
    visitor_id = models.CharField(max_length=64, blank=True, default="", db_default="")
    duration_seconds = models.PositiveIntegerField(default=0)
    page_views = models.PositiveIntegerField(default=1, db_default=1)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["user", "created_at"], name="visit_user_created_idx")]

    def __str__(self):
        return f"Visit to {self.user.username} from {self.country}"

class AnalyticsEvent(models.Model):
    visit = models.ForeignKey(AnalyticsVisit, on_delete=models.CASCADE, related_name="events")
    # 'project_click' (opened a video), 'video_watch' (metadata: {'pct': 0-100}, uploaded videos only) or
    # 'contact_click' (metadata: {'kind': 'whatsapp'}). At most one row per visit and video, or visit and kind.
    event_type = models.CharField(max_length=50)
    project = models.ForeignKey('Project', on_delete=models.SET_NULL, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_type} on {self.visit.user.username}'s portfolio"

class PaymentTrackingEvent(models.Model):
    """Payment-funnel tracking — every pricing-page open, payment page visit, and button click."""
    EVENT_TYPES = (
        ('page_view', 'Page View'),
        ('click', 'Click'),
    )
    user = models.ForeignKey(CustomUser, on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_tracking_events')
    session_id = models.CharField(max_length=255, db_index=True)
    event_type = models.CharField(max_length=20, choices=EVENT_TYPES, default='page_view')
    page = models.CharField(max_length=60, db_index=True)  # payment | manual_payment | fawaterk_checkout | payment_success | payment_failure | fawaterk_pending
    action = models.CharField(max_length=100, blank=True, default='')  # e.g. plan_monthly, plan_annual, continue, apply_coupon...
    plan_type = models.CharField(max_length=20, blank=True, default='')  # monthly | pro_annual
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Payment tracking event"
        verbose_name_plural = "Payment tracking events"

    def __str__(self):
        label = f"{self.event_type}:{self.page}"
        if self.action:
            label += f":{self.action}"
        if self.plan_type:
            label += f" ({self.plan_type})"
        return label


class ActivationEvent(models.Model):
    """One step of the editor activation funnel (signup -> first project -> paid).

    Written server-side by ``core.activation.track``; event names are
    whitelisted there.
    """
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='activation_events')
    name = models.CharField(max_length=40, db_index=True)
    props = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['name', 'created_at'])]

    def __str__(self):
        return f"{self.name} · {self.user_id}"


class NudgeLog(models.Model):
    """Records that an onboarding nudge email went to a user (each key at most once)."""
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='nudges')
    key = models.CharField(max_length=40)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-sent_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'key'], name='uniq_nudge_user_key'),
        ]

    def __str__(self):
        return f"{self.key} -> {self.user_id}"

class Creator(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="creators")
    name = models.CharField(max_length=255)
    image = models.ImageField(upload_to='creators/', blank=True, null=True)
    url = models.CharField(max_length=500, blank=True, null=True)

    def __str__(self):
        return f"{self.name} (for {self.user.username})"

class AffiliateProfile(models.Model):
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="affiliate_profile")
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_earned = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Affiliate: {self.user.username} (Balance: {self.balance} EGP)"


class School(models.Model):
    name = models.CharField(max_length=254, unique=True)
    slug = models.SlugField(max_length=254, unique=True, blank=True, help_text="URL slug, e.g. serb-skool")
    tagline = models.CharField(max_length=300, blank=True, help_text="Short tagline shown under the school name")
    logo = models.ImageField(upload_to='schools/', blank=True, null=True)
    discount_code = models.CharField(max_length=50, unique=True)
    number_of_students = models.PositiveIntegerField(default=0, help_text="Fallback count; live stats are computed from Student records")

    class Meta:
        verbose_name = "School"
        verbose_name_plural = "Schools"

    def save(self, *args, **kwargs):
        self.discount_code = self.discount_code.upper()
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class SchoolStudent(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='students')
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='school_students', help_text="Link to the student's portfolio account; their public Project records become their school videos")
    is_hidden = models.BooleanField(default=False, help_text="Hidden cards are revealed by the Show More button")
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "School Student"
        verbose_name_plural = "School Students"
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['school', 'user'], name='uniq_school_student_user'),
        ]

    def _personal_info(self):
        return getattr(self.user, 'personal_info', None)

    @property
    def name(self):
        pi = self._personal_info()
        if pi and pi.full_name:
            return pi.full_name
        full = self.user.get_full_name().strip()
        return full or self.user.username

    @property
    def slug(self):
        return self.user.username

    @property
    def specialty(self):
        pi = self._personal_info()
        if pi and pi.title:
            return pi.title
        return ''

    @property
    def bio(self):
        pi = self._personal_info()
        if pi and pi.bio:
            return pi.bio
        profile = getattr(self.user, 'profile', None)
        return (profile.bio or '') if profile else ''

    @property
    def avatar_url(self):
        profile = getattr(self.user, 'profile', None)
        if profile and profile.picture:
            return profile.picture.url
        return None

    @property
    def avatar_color(self):
        palette = ["#1D4ED8", "#6D28D9", "#059669", "#DC2626", "#334155", "#0EA5E9", "#B45309", "#BE185D"]
        return palette[(self.pk or self.user_id or 0) % len(palette)]

    def initials(self):
        parts = self.name.split()
        return ''.join(p[0] for p in parts[:2]).upper()

    def average_rating(self):
        from django.db.models import Avg
        return self.ratings.aggregate(a=Avg('value'))['a']

    def __str__(self):
        return f"{self.name} ({self.school.name})"


class SchoolVideoRating(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='school_video_ratings')
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='school_video_ratings', null=True, blank=True)
    value = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "School Video Rating"
        verbose_name_plural = "School Video Ratings"
        constraints = [
            models.UniqueConstraint(fields=['project', 'user'], name='uniq_video_rating_per_user', condition=models.Q(user__isnull=False)),
        ]

    def __str__(self):
        return f"{self.project.title} — {self.value}★"


class SchoolStudentRating(models.Model):
    student = models.ForeignKey(SchoolStudent, on_delete=models.CASCADE, related_name='ratings')
    value = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "School Student Rating"
        verbose_name_plural = "School Student Ratings"

    def __str__(self):
        return f"{self.student.name} — {self.value}★"


class SchoolVideoComment(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='school_video_comments')
    author_name = models.CharField(max_length=80)
    author_color = models.CharField(max_length=9, default='#6D28D9')
    body = models.TextField()
    stars = models.PositiveIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "School Video Comment"
        verbose_name_plural = "School Video Comments"
        ordering = ['-created_at', '-id']

    def time_label(self):
        from django.utils import timezone
        from datetime import timedelta
        diff = timezone.now() - self.created_at
        if diff < timedelta(hours=1):
            return f"{max(diff.seconds // 60, 1)}m"
        if diff < timedelta(days=1):
            return f"{diff.seconds // 3600}h"
        if diff < timedelta(days=7):
            return f"{diff.days}d"
        return f"{diff.days // 7}w"

    def __str__(self):
        return f"{self.author_name}: {self.body[:40]}"


# =============================================================================
# Agent Models
# =============================================================================
class AgentConversation(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='agent_conversations')
    title = models.CharField(max_length=255, default='Skillifly AI')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    workflow_state = models.JSONField(blank=True, null=True, help_text="Active guided AI workflow state (e.g. add_project, change_theme, bio wizard)")

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f"AgentConversation: {self.user.username} - {self.title}"


class AgentMessage(models.Model):
    conversation = models.ForeignKey(AgentConversation, on_delete=models.CASCADE, related_name='messages')
    sender = models.CharField(
        max_length=20,
        choices=[('user', 'User'), ('agent', 'Agent'), ('system', 'System')],
    )
    text = models.TextField()
    tool_calls = models.JSONField(blank=True, null=True)
    tool_results = models.JSONField(blank=True, null=True)
    actions_applied = models.JSONField(blank=True, null=True)
    quick_replies = models.JSONField(blank=True, null=True)
    user_rating = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        choices=[('up', 'Thumbs up'), ('down', 'Thumbs down')],
        help_text="User feedback on this agent response (feedback loop for quality tuning)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.sender}: {self.text[:50]}"


class PortfolioSnapshot(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='portfolio_snapshots')
    message = models.ForeignKey(AgentMessage, on_delete=models.SET_NULL, null=True, blank=True, related_name='snapshots')
    snapshot_data = models.JSONField()
    description = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Snapshot for {self.user.username} at {self.created_at}"

