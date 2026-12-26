import logging

import cloudinary.exceptions
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.forms.models import BaseInlineFormSet
from django.http import HttpResponseRedirect
from django.utils.html import format_html
from django.utils.text import slugify

from .image_uploads import WebImageField
from .models import (
    Article,
    ContactMessage,
    LegalPage,
    Property,
    PropertyImage,
    Service,
    SiteConfiguration,
    TeamMember,
)
from .social_covers import CoverError, fetch_cover

logger = logging.getLogger(__name__)

# Shrinks photos in the browser before upload: Vercel refuses requests over 4.5 MB.
IMAGE_UPLOAD_JS = ('js/admin-image-upload.js',)
# HEIC photos from iPhones are accepted and stored as JPEG.
WEB_IMAGE_FIELDS = {models.ImageField: {'form_class': WebImageField}}


@admin.register(SiteConfiguration)
class SiteConfigurationAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Company', {'fields': ('site_name', 'address', 'business_hours')}),
        ('Homepage', {'fields': ('hero_headline', 'hero_subheadline')}),
        ('Contact', {'fields': ('main_phone', 'secondary_phone', 'whatsapp_phone', 'email')}),
        ('Social profiles', {'fields': ('facebook', 'instagram', 'twitter', 'linkedin', 'tiktok', 'youtube', 'linktree')}),
        ('History', {'fields': ('updated_at',)}),
    )
    readonly_fields = ('updated_at',)

    def has_add_permission(self, request):
        if self.model.objects.exists():
            return False
        return super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(TeamMember)


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ('title', 'display_order', 'is_active')
    list_editable = ('display_order', 'is_active')


class LogRejectedFormsMixin:
    """Write the messages of a rejected admin form to the logs. Staff see them on the
    page, but the request log only shows a 200, which hides why a save failed."""

    def render_change_form(self, request, context, *args, **kwargs):
        if request.method == 'POST':
            problems = {}
            adminform = context.get('adminform')
            if adminform is not None and adminform.form.errors:
                problems.update({field: list(errors) for field, errors in adminform.form.errors.items()})
            for inline in context.get('inline_admin_formsets', []):
                formset = inline.formset
                if formset.non_form_errors():
                    problems[f'{formset.prefix} (all)'] = list(formset.non_form_errors())
                for index, errors in enumerate(formset.errors):
                    for field, messages_ in errors.items():
                        problems[f'{formset.prefix}-{index}-{field}'] = list(messages_)
            if problems:
                logger.warning('Admin %s form not saved: %s', self.model._meta.model_name, problems)
        return super().render_change_form(request, context, *args, **kwargs)


class PropertyAdminForm(forms.ModelForm):
    """The slug fills in from the title as staff type (prepopulated_fields). Two listings
    can share a title, so a slug that is already taken gets -2, -3... instead of an error."""

    class Meta:
        model = Property
        fields = '__all__'

    def clean_slug(self):
        slug = slugify(self.cleaned_data.get('slug') or '')[:240]
        if not slug:
            return ''  # Property.save() makes one from the title
        candidate, counter = slug, 2
        while Property.objects.filter(slug=candidate).exclude(pk=self.instance.pk).exists():
            candidate = f'{slug}-{counter}'
            counter += 1
        return candidate


class PropertyImageInlineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        listing = self.instance
        if listing.main_image or listing.video_url:
            return
        has_gallery_photo = any(
            form.cleaned_data.get('image') and not form.cleaned_data.get('DELETE')
            for form in self.forms if hasattr(form, 'cleaned_data')
        )
        if not has_gallery_photo:
            raise ValidationError('Add a main image, a gallery photo or a video link.')


class PropertyImageInline(admin.TabularInline):
    model = PropertyImage
    formset = PropertyImageInlineFormSet
    extra = 1
    fields = ('preview', 'image', 'alt_text', 'caption', 'display_order')
    readonly_fields = ('preview',)

    formfield_overrides = WEB_IMAGE_FIELDS

    class Media:
        js = IMAGE_UPLOAD_JS

    @admin.display(description='Preview')
    def preview(self, obj):
        if obj.pk and obj.image:
            return format_html('<img src="{}" alt="" style="height:60px;border-radius:4px">', obj.image.url)
        return '-'


@admin.register(Property)
class PropertyAdmin(LogRejectedFormsMixin, admin.ModelAdmin):
    def changeform_view(self, request, *args, **kwargs):
        # Uploads go to Cloudinary while saving. If it refuses them, the save is rolled
        # back; tell staff why instead of showing the generic error page.
        try:
            return super().changeform_view(request, *args, **kwargs)
        except cloudinary.exceptions.Error:
            logger.exception('Image upload to Cloudinary failed in the property admin')
            self.message_user(
                request,
                'The image storage service rejected the upload, so nothing was saved. '
                'Ask the site administrator to run "python manage.py check_media_storage".',
                messages.ERROR,
            )
            return HttpResponseRedirect(request.get_full_path())

    list_display = (
        'reference_number', 'title', 'price_display', 'status', 'publication_status',
        'category', 'location', 'is_featured', 'updated_at',
    )
    list_editable = ('status', 'publication_status', 'is_featured')
    list_filter = ('publication_status', 'status', 'category', 'is_featured', 'currency')
    search_fields = ('reference_number', 'title', 'location', 'description')
    readonly_fields = ('reference_number', 'cover_preview', 'created_at', 'updated_at')
    form = PropertyAdminForm
    prepopulated_fields = {'slug': ('title',)}
    inlines = [PropertyImageInline]

    formfield_overrides = WEB_IMAGE_FIELDS

    class Media:
        js = IMAGE_UPLOAD_JS

    actions = ('publish', 'unpublish_to_draft', 'archive', 'mark_sold', 'mark_rented', 'fetch_missing_covers')
    fieldsets = (
        ('Listing', {'fields': (
            'title', 'slug', 'reference_number', 'category', 'status', 'publication_status', 'is_featured',
        )}),
        ('Price', {'fields': ('currency', 'price')}),
        ('Details', {'fields': (
            'location', 'description', 'bedrooms', 'bathrooms',
            'property_size', 'property_size_unit', 'amenities',
        )}),
        ('Media', {
            'fields': ('main_image', 'video_url', 'cover_preview'),
            'description': 'No photos yet? Paste the YouTube, TikTok, Instagram or Facebook post link and '
                           'leave the main image empty: the post\'s cover picture is saved as the main image. '
                           'To fetch it again from a new link, tick "Clear" on the main image and save.',
        }),
        ('Search engines', {'classes': ('collapse',), 'fields': ('seo_title', 'seo_description')}),
        ('History', {'fields': ('created_at', 'updated_at')}),
    )

    @admin.display(description='Price', ordering='price')
    def price_display(self, obj):
        return obj.price_display

    @admin.display(description='Current cover')
    def cover_preview(self, obj):
        url = obj.cover_image_url if obj and obj.pk else None
        if not url:
            return 'No picture yet.'
        return format_html('<img src="{}" alt="" style="max-width:320px;max-height:200px;border-radius:6px">', url)

    def get_form(self, request, obj=None, **kwargs):
        kwargs.setdefault('help_texts', {})['video_url'] = (
            'Link to the post on YouTube, TikTok, Instagram or Facebook. YouTube and Instagram videos play '
            'on the listing page; TikTok and Facebook posts show their cover with a link to the post.'
        )
        return super().get_form(request, obj, **kwargs)

    def save_model(self, request, obj, form, change):
        if obj.video_url and not obj.main_image:
            self._attach_cover(request, obj)
        super().save_model(request, obj, form, change)

    def _attach_cover(self, request, obj):
        """Fill an empty main image from the post link. Returns True when a cover was saved."""
        try:
            cover = fetch_cover(obj.video_url)
        except CoverError as error:
            self.message_user(
                request, f'"{obj.title}": no cover picture was added from the post link. {error}', messages.WARNING,
            )
            return False
        obj.main_image.save(cover.name, cover, save=False)
        self.message_user(request, f'"{obj.title}": the cover picture from the post link is now the main image.',
                          messages.SUCCESS)
        return True

    def _bulk_update(self, request, queryset, message, **changes):
        # Save each object so updated_at changes.
        for obj in queryset:
            for field, value in changes.items():
                setattr(obj, field, value)
            obj.save(update_fields=[*changes, 'updated_at'])
        self.message_user(request, f"{queryset.count()} listing(s) {message}.", messages.SUCCESS)

    @admin.action(description='Publish selected listings')
    def publish(self, request, queryset):
        self._bulk_update(request, queryset, 'published', publication_status=Property.PUBLISHED)

    @admin.action(description='Move selected listings to draft (hide)')
    def unpublish_to_draft(self, request, queryset):
        self._bulk_update(request, queryset, 'moved to draft', publication_status=Property.DRAFT)

    @admin.action(description='Archive selected listings (hide)')
    def archive(self, request, queryset):
        self._bulk_update(request, queryset, 'archived', publication_status=Property.ARCHIVED)

    @admin.action(description='Mark selected listings as Sold')
    def mark_sold(self, request, queryset):
        self._bulk_update(request, queryset, 'marked as sold', status='sold')

    @admin.action(description='Mark selected listings as Rented')
    def mark_rented(self, request, queryset):
        self._bulk_update(request, queryset, 'marked as rented', status='rented')

    @admin.action(description='Add missing main images from post links')
    def fetch_missing_covers(self, request, queryset):
        # Listings that already have a main image are never changed.
        missing = queryset.exclude(video_url__isnull=True).exclude(video_url='').filter(
            Q(main_image='') | Q(main_image__isnull=True))
        missing = list(missing)
        added = 0
        for obj in missing:
            if self._attach_cover(request, obj):
                obj.save(update_fields=['main_image', 'updated_at'])
                added += 1
        skipped = queryset.count() - len(missing)
        note = f' {skipped} listing(s) skipped: they already have a main image or no post link.' if skipped else ''
        self.message_user(request, f'{added} cover picture(s) added.{note}', messages.INFO)


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'phone', 'email', 'inquiry_type', 'lead_status', 'preferred_contact',
        'property', 'notified', 'follow_up_at', 'created_at',
    )
    list_filter = ('lead_status', 'inquiry_type', 'preferred_contact', 'created_at')
    search_fields = ('name', 'email', 'phone', 'subject', 'message', 'property__title', 'property__reference_number')
    readonly_fields = (
        'name', 'email', 'phone', 'subject', 'message', 'inquiry_type', 'preferred_contact',
        'property', 'source', 'consent_to_contact', 'notification_sent_at', 'notification_error', 'created_at',
    )
    list_select_related = ('property',)
    ordering = ('-created_at',)
    fieldsets = (
        ('Enquiry', {'fields': (
            'name', 'email', 'phone', 'preferred_contact', 'inquiry_type', 'property', 'subject', 'message',
        )}),
        ('Follow-up', {'fields': ('lead_status', 'follow_up_at', 'internal_notes')}),
        ('Record', {'fields': (
            'source', 'consent_to_contact', 'notification_sent_at', 'notification_error', 'created_at',
        )}),
    )

    @admin.display(description='Emailed', boolean=True)
    def notified(self, obj):
        if obj.notification_error:
            return False
        return bool(obj.notification_sent_at) or None

    def has_add_permission(self, request):
        # Enquiries come from the website forms; staff update their status here.
        return False


@admin.register(LegalPage)
class LegalPageAdmin(admin.ModelAdmin):
    list_display = ('title', 'status', 'approval_note', 'updated_at')
    fields = ('slug', 'title', 'status', 'approval_note', 'body', 'updated_at')
    readonly_fields = ('slug', 'updated_at')

    def get_readonly_fields(self, request, obj=None):
        # Publishing makes legal wording public, so only superusers may change the status.
        if request.user.is_superuser:
            return self.readonly_fields
        return (*self.readonly_fields, 'status', 'approval_note')

    def has_add_permission(self, request):
        return False  # The privacy policy and terms pages are created by migration.

    def has_delete_permission(self, request, obj=None):
        return False

    def view_on_site(self, obj):
        return f'/{obj.slug}/'


@admin.register(Article)
class ArticleAdmin(LogRejectedFormsMixin, admin.ModelAdmin):
    list_display = ('title', 'status', 'published_at', 'author_display_name', 'updated_at')
    list_filter = ('status',)
    search_fields = ('title', 'excerpt', 'body')
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ('created_at', 'updated_at')
    actions = ('publish', 'unpublish')

    formfield_overrides = WEB_IMAGE_FIELDS

    class Media:
        js = IMAGE_UPLOAD_JS

    fieldsets = (
        (None, {'fields': ('title', 'slug', 'excerpt', 'body')}),
        ('Cover photo', {'fields': ('cover_image', 'cover_alt')}),
        ('Publishing', {'fields': ('status', 'published_at', 'author_display_name')}),
        ('Search engines', {'classes': ('collapse',), 'fields': ('seo_title', 'seo_description')}),
        ('History', {'fields': ('created_at', 'updated_at')}),
    )

    def view_on_site(self, obj):
        return f'/insights/{obj.slug}/'

    @admin.action(description='Publish selected articles')
    def publish(self, request, queryset):
        for article in queryset:
            article.status = Article.PUBLISHED
            article.save()
        self.message_user(request, f'{queryset.count()} article(s) published.', messages.SUCCESS)

    @admin.action(description='Move selected articles to draft (hide)')
    def unpublish(self, request, queryset):
        for article in queryset:
            article.status = Article.DRAFT
            article.save()
        self.message_user(request, f'{queryset.count()} article(s) moved to draft.', messages.SUCCESS)
