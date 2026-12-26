import logging
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import F, Prefetch, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .forms import ContactForm
from .models import Article, LegalPage, Property, PropertyImage, Service, SiteConfiguration, TeamMember
from .spam import client_ip, form_started_token, rate_limit_exceeded
from .structured_data import article_data, organization, property_breadcrumbs
from .templatetags.media import cloudinary_variant

logger = logging.getLogger(__name__)


@never_cache
@require_safe
def health_check(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except Exception:
        logger.exception('Health check database query failed')
        return JsonResponse({'status': 'error'}, status=503)
    return JsonResponse({'status': 'ok'})


MAX_PRICE_FILTER = Decimal('9999999999.99')  # largest value Property.price can hold


def _decimal_param(value):
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number < 0:
        return None
    return min(number, MAX_PRICE_FILTER)


def _int_param(value):
    # ASCII digits only: str.isdigit() also accepts characters such as '²' that int() rejects.
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 3 else None


def filter_properties(params):
    """Published listings matching the search parameters (a dict or QueryDict)."""
    properties = Property.objects.public().available_first()
    query = params.get('q', '').strip()
    category = params.get('category', '').strip()
    status = params.get('status', '').strip()
    location = params.get('location', '').strip()
    currency = params.get('currency', '').strip()
    min_price = _decimal_param(params.get('min_price', '').strip())
    max_price = _decimal_param(params.get('max_price', '').strip())
    bedrooms = _int_param(params.get('bedrooms', '').strip())

    if query:
        properties = properties.filter(
            Q(title__icontains=query) |
            Q(location__icontains=query) |
            Q(description__icontains=query) |
            Q(reference_number__iexact=query)
        )
    if category and category != 'all':
        properties = properties.filter(category=category)
    if status and status != 'all':
        properties = properties.filter(status=status)
    if location:
        properties = properties.filter(location__icontains=location)
    if currency in dict(Property.CURRENCY_CHOICES):
        properties = properties.filter(currency=currency)
    if min_price is not None:
        properties = properties.filter(price__gte=min_price)
    if max_price is not None:
        properties = properties.filter(price__lte=max_price)
    if bedrooms is not None:
        properties = properties.filter(bedrooms__gte=bedrooms)
    return sort_properties(properties, params.get('sort', ''))


SORT_CHOICES = (
    ('', 'Recommended'),
    ('newest', 'Newest'),
    ('price_asc', 'Price: low to high'),
    ('price_desc', 'Price: high to low'),
)


def sort_properties(properties, sort):
    """Available listings always come before sold/rented ones.

    Prices are in GHS or USD, so price sorts group by currency and sort within each
    group; "Contact for price" listings go last.
    """
    if sort == 'newest':
        return properties.order_by('closed_rank', '-created_at', 'pk')
    if sort in ('price_asc', 'price_desc'):
        price = F('price').asc(nulls_last=True) if sort == 'price_asc' else F('price').desc(nulls_last=True)
        return properties.order_by('closed_rank', 'currency', price, '-created_at', 'pk')
    return properties  # recommended: featured first, then newest (available_first)

def home(request):
    query = request.GET.get('q', '').strip()
    category = request.GET.get('category', '').strip()
    properties = filter_properties(request.GET).prefetch_related('gallery')[:6]
    services = Service.objects.filter(is_active=True)
    public_properties = Property.objects.public()
    categories = [
        {
            'key': key,
            'label': label,
            'count': public_properties.filter(category=key).count(),
            'image': _category_image(public_properties.filter(category=key)),
        }
        for key, label in Property.CATEGORY_CHOICES
    ]

    context = {
        'properties': properties,
        'services': services,
        'search_query': query,
        'search_category': category,
        'categories': categories,
        'hero_slides': hero_slides(),
        'organization': organization(SiteConfiguration.objects.first()),
        'recent_articles': Article.objects.published()[:3],
    }
    return render(request, 'core/home.html', context)

HERO_SLIDE_LIMIT = 12


def hero_slides():
    """Photos of current listings for the homepage carousel (listings with no photo are skipped)."""
    first_gallery_photo = Prefetch(
        'gallery',
        queryset=PropertyImage.objects.exclude(image='').order_by('display_order', 'id')[:1],
        to_attr='hero_photos',
    )
    listings = (
        Property.objects.public()
        .exclude(status__in=Property.CLOSED_STATUSES)
        # Only rows with a real file count, so empty gallery rows cannot take a slot.
        .filter(Q(main_image__gt='') | Q(gallery__image__gt=''))
        .distinct()
        .order_by('-is_featured', '-created_at', 'pk')
        .prefetch_related(first_gallery_photo)[:HERO_SLIDE_LIMIT]
    )
    slides = []
    for listing in listings:
        image = listing.main_image or (listing.hero_photos[0].image if listing.hero_photos else None)
        if image:
            # Full-width background: 1600px is plenty even on large screens.
            slides.append({'property': listing, 'image_url': cloudinary_variant(image.url, 1600)})
    return slides


def _category_image(listings):
    """A real listing photo for a category tile, or None to use the brand gradient."""
    with_image = listings.exclude(main_image='').exclude(main_image__isnull=True).order_by('-is_featured', '-created_at')
    listing = with_image.first()
    return cloudinary_variant(listing.main_image.url, 800) if listing else None


def about(request):
    team_members = TeamMember.objects.all()
    services = Service.objects.filter(is_active=True)
    return render(request, 'core/about.html', {'team_members': team_members, 'services': services})


def services(request):
    return render(request, 'core/services.html', {'services': Service.objects.filter(is_active=True)})


# Landing pages for each kind of listing: a fixed filter plus page copy.
COLLECTIONS = {
    'land': {
        'filters': {'category': 'land'},
        'title': 'Land and plots in Ghana',
        'heading': 'Land',
        'intro': 'Plots and land for homes, investment and commercial use.',
        'description': 'Browse land and plots listed by EmanHomes. Filter by price and status, '
                       'then contact us about documentation and viewings.',
    },
    'houses': {
        'filters': {'category': 'residential'},
        'title': 'Houses in Ghana',
        'heading': 'Houses',
        'intro': 'Houses and residential property listed by EmanHomes.',
        'description': 'Browse houses listed by EmanHomes. Filter by bedrooms, price and status, '
                       'then contact us to arrange a viewing.',
    },
    'rentals': {
        'filters': {'status': 'for_rent'},
        'title': 'Property for rent in Ghana',
        'heading': 'Rentals',
        'intro': 'Homes and commercial property available to rent.',
        'description': 'Browse property for rent listed by EmanHomes and contact us to arrange a viewing.',
    },
}


FILTER_KEYS = ('q', 'location', 'category', 'status', 'bedrooms', 'currency', 'min_price', 'max_price')
CURRENCY_SYMBOLS = {'GHS': 'GH₵', 'USD': '$'}


def _filter_chip_label(key, value, currency):
    """Human label for an active filter, or None if the value is not a real filter."""
    if value in ('', 'all'):
        return None
    if key == 'q':
        return f'"{value}"'
    if key == 'location':
        return f'Location: {value}'
    if key == 'category':
        return dict(Property.CATEGORY_CHOICES).get(value)
    if key == 'status':
        return dict(Property.STATUS_CHOICES).get(value)
    if key == 'bedrooms':
        return f'{value}+ bedrooms' if _int_param(value) is not None else None
    if key == 'currency':
        return {'GHS': 'Prices in GH₵', 'USD': 'Prices in US$'}.get(value)
    amount = _decimal_param(value)
    if amount is None:
        return None
    price = f"{CURRENCY_SYMBOLS.get(currency, '')}{amount:,.0f}"
    return f'From {price}' if key == 'min_price' else f'Up to {price}'


def active_filter_chips(request, locked):
    """Removable chips for the visitor's filters; the landing page's own filter is not a chip."""
    current = {key: request.GET.get(key, '').strip() for key in (*FILTER_KEYS, 'sort')}
    chips = []
    for key in FILTER_KEYS:
        if key in locked:
            continue
        label = _filter_chip_label(key, current[key], current['currency'])
        if label:
            remaining = {k: v for k, v in current.items() if v and k != key}
            chips.append({'label': label, 'url': f'{request.path}?{urlencode(remaining)}'.rstrip('?')})
    return chips


def properties_list(request, collection=None):
    page = COLLECTIONS[collection] if collection else None
    params = request.GET.copy()
    if page:
        for key, value in page['filters'].items():
            params[key] = value  # the landing page's own filter always applies
    properties = Paginator(filter_properties(params), 9).get_page(params.get('page'))
    locked = set(page['filters']) if page else set()
    sort = request.GET.get('sort', '')

    context = {
        'locked_filters': locked,
        'filter_chips': active_filter_chips(request, locked),
        'clear_filters_url': f'{request.path}?{urlencode({"sort": sort})}' if sort else request.path,
        'search_location': params.get('location', ''),
        'search_currency': params.get('currency', ''),
        'location_suggestions': list(
            Property.objects.public().exclude(location='').order_by('location')
            .values_list('location', flat=True).distinct()[:60]
        ),
        'properties': properties,
        'collection': page,
        'search_query': params.get('q', ''),
        'search_category': params.get('category', ''),
        'search_status': params.get('status', ''),
        'search_min_price': params.get('min_price', ''),
        'search_max_price': params.get('max_price', ''),
        'search_bedrooms': params.get('bedrooms', ''),
        'search_sort': params.get('sort', ''),
        'sort_choices': SORT_CHOICES,
        'filter_params': {key: request.GET.get(key) for key in FILTER_KEYS if request.GET.get(key)},
        'query_string': urlencode({key: value for key, value in request.GET.items() if key != 'page' and value}),
    }
    return render(request, 'core/properties.html', context)

def property_detail(request, slug):
    property = get_object_or_404(Property.objects.public().prefetch_related('gallery'), slug=slug)
    related_properties = Property.objects.public().filter(
        category=property.category, status__in=('for_sale', 'for_rent')
    ).exclude(pk=property.pk).order_by('-created_at')[:3]
    return render(request, 'core/property_detail.html', {
        'property': property, 'related_properties': related_properties,
        'enquiry_token': form_started_token(),
        'breadcrumbs': property_breadcrumbs(property),
    })


def _single_line(value):
    return ' '.join(str(value).split())


def notify_staff_of_enquiry(request, inquiry):
    """Email staff about a saved enquiry. Never raises: the enquiry is already stored."""
    lines = [
        f"Name: {inquiry.name}",
        f"Email: {inquiry.email}",
        f"Phone: {inquiry.phone or '-'}",
        f"Type: {inquiry.get_inquiry_type_display()}",
        f"Preferred contact: {inquiry.get_preferred_contact_display()}",
    ]
    if inquiry.property:
        listing_url = request.build_absolute_uri(reverse('property_detail', args=[inquiry.property.slug]))
        lines += [
            f"Property: {inquiry.property.title} ({inquiry.property.reference_number})",
            f"Listing: {listing_url}",
        ]
    admin_url = request.build_absolute_uri(reverse('admin:core_contactmessage_change', args=[inquiry.pk]))
    lines += [f"Admin: {admin_url}", "", "Message:", inquiry.message]
    about = f" about {inquiry.property.title}" if inquiry.property else ""
    subject = _single_line(f"New enquiry from {inquiry.name}{about} (EmanHomes)")[:200]
    try:
        send_mail(
            subject,
            "\n".join(lines),
            settings.EMAIL_HOST_USER,
            [settings.LEAD_NOTIFICATION_EMAIL],
            fail_silently=False,
        )
    except Exception as exc:
        logger.exception("Lead notification failed for enquiry %s", inquiry.pk)
        inquiry.notification_error = f"{type(exc).__name__} at {timezone.now():%Y-%m-%d %H:%M} UTC"[:255]
        inquiry.save(update_fields=['notification_error'])
    else:
        inquiry.notification_sent_at = timezone.now()
        inquiry.save(update_fields=['notification_sent_at'])


def contact(request):
    property_slug = request.GET.get('property')
    related_property = Property.objects.public().filter(slug=property_slug).first() if property_slug else None
    if request.method == 'POST':
        form = ContactForm(request.POST)
        valid = form.is_valid()
        if rate_limit_exceeded(request):
            logger.warning('Enquiry rate limit exceeded for %s', client_ip(request))
            form.add_error(None, 'We have received several enquiries from your connection in a short time. '
                                 'Please wait a few minutes, or call or WhatsApp us directly.')
            return render(request, 'core/contact.html',
                          {'form': form, 'related_property': related_property}, status=429)
        if valid:
            if form.is_likely_spam:
                # Look successful so bots learn nothing; save and email nothing.
                logger.info('Discarded likely spam enquiry from %s', client_ip(request))
                return redirect('enquiry_thanks')
            inquiry = form.save(commit=False)
            inquiry.property = related_property
            inquiry.source = form.cleaned_data.get('source') or 'website'
            inquiry.save()
            notify_staff_of_enquiry(request, inquiry)
            return redirect('enquiry_thanks')
    else:
        initial = {}
        if related_property:
            initial = {
                'subject': f'Inquiry about {related_property.title}',
                'message': f'I am interested in {related_property.title} in {related_property.location}.',
                'inquiry_type': 'property',
            }
        service = Service.objects.filter(is_active=True, pk=_int_param(request.GET.get('service', ''))).first()
        if service:
            initial.update({
                'subject': f'Enquiry about {service.title.lower()}',
                'inquiry_type': 'general',
            })
        if request.GET.get('type') == 'listing':
            initial.update({
                'subject': 'Property listing consultation',
                'inquiry_type': 'listing',
                'message': 'I would like to discuss listing a property with EmanHomes.',
            })
        initial['form_started'] = form_started_token()
        form = ContactForm(initial=initial)
    return render(request, 'core/contact.html', {'form': form, 'related_property': related_property})


def enquiry_thanks(request):
    return render(request, 'core/enquiry_thanks.html')


def legal_page(request, slug):
    page = get_object_or_404(LegalPage, slug=slug)
    if not page.is_published and not request.user.is_staff:
        # Drafts are not legally approved: the public must not see them.
        raise Http404
    return render(request, 'core/legal_page.html', {'page': page})


def insights(request):
    articles = Paginator(Article.objects.published(), 9).get_page(request.GET.get('page'))
    return render(request, 'core/insights.html', {'articles': articles})


def article_detail(request, slug):
    article = get_object_or_404(Article, slug=slug)
    if not article.is_live and not request.user.is_staff:
        raise Http404  # drafts, archived and scheduled articles are private
    related = Article.objects.published().exclude(pk=article.pk)[:3]
    return render(request, 'core/article_detail.html', {
        'article': article, 'related_articles': related, 'article_jsonld': article_data(article),
    })
