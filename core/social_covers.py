"""Fetch a listing's cover photo from the social media post it was published in.

Staff often post a property on YouTube, TikTok, Instagram or Facebook before they
have photos to upload. When a listing has a post link but no main image, the
admin fetches the post's cover picture and stores it as the main image, so the
listing never shows up on the site as a blank card.

How each platform is read:
- YouTube: thumbnails sit at fixed addresses derived from the video id.
- TikTok: the public oEmbed thumbnail, or else the video page's og:image tag.
- Instagram, Facebook and anything else on the list: the page's og:image tag,
  which is the picture those sites themselves use for link previews.

TikTok and Instagram thumbnail addresses expire after a few days, so the picture
is downloaded, checked with Pillow, re-encoded as a JPEG and stored like any
uploaded photo (in Cloudinary on the hosted site).
"""

import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

from django.core.files.base import ContentFile
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

YOUTUBE_HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'}
TIKTOK_HOSTS = {'tiktok.com', 'www.tiktok.com', 'm.tiktok.com', 'vm.tiktok.com', 'vt.tiktok.com'}
INSTAGRAM_HOSTS = {'instagram.com', 'www.instagram.com'}
FACEBOOK_HOSTS = {'facebook.com', 'www.facebook.com', 'm.facebook.com', 'web.facebook.com', 'fb.watch'}
# Only links to these sites are fetched: the field is typed by staff, but a page
# fetch must never be pointed at an arbitrary server.
SUPPORTED_HOSTS = YOUTUBE_HOSTS | TIKTOK_HOSTS | INSTAGRAM_HOSTS | FACEBOOK_HOSTS

TIMEOUT = 8  # seconds per request
MAX_PAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_SIDE = 2000
MIN_SIDE = 200  # anything smaller is an icon or placeholder, not a cover
# Social sites serve their link-preview tags to their own crawlers; a browser
# user agent often gets a login page instead.
CRAWLER_UA = 'facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)'
BROWSER_UA = 'Mozilla/5.0 (compatible; EmanHomesCoverFetcher/1.0)'


class CoverError(Exception):
    """The link's cover picture could not be fetched. The message is safe to show staff."""


def platform_of(link):
    """'youtube', 'tiktok', 'instagram', 'facebook' or None."""
    host = _host(link)
    for name, hosts in (('youtube', YOUTUBE_HOSTS), ('tiktok', TIKTOK_HOSTS),
                        ('instagram', INSTAGRAM_HOSTS), ('facebook', FACEBOOK_HOSTS)):
        if host in hosts:
            return name
    return None


def youtube_video_id(link):
    try:
        url = urlparse(link)
    except ValueError:
        return None
    host = (url.hostname or '').lower()
    if host not in YOUTUBE_HOSTS:
        return None
    parts = [part for part in url.path.split('/') if part]
    if host == 'youtu.be':
        video_id = parts[0] if parts else ''
    elif parts[:1] == ['watch']:
        video_id = parse_qs(url.query).get('v', [''])[0]
    elif len(parts) >= 2 and parts[0] in ('embed', 'shorts', 'live'):
        video_id = parts[1]
    else:
        video_id = ''
    return video_id if re.fullmatch(r'[A-Za-z0-9_-]{6,20}', video_id) else None


def tiktok_video_id(link):
    """The numeric id in a full TikTok video link; short vm.tiktok.com links have none."""
    match = re.search(r'/video/(\d{8,25})', urlparse(link).path or '') if _host(link) in TIKTOK_HOSTS else None
    return match.group(1) if match else None


def fetch_cover(link):
    """Download the cover picture for a post link as a JPEG ContentFile, or raise CoverError."""
    platform = platform_of(link)
    if platform is None:
        raise CoverError('Covers can only be fetched from YouTube, TikTok, Instagram or Facebook links.')

    if platform == 'youtube':
        video_id = youtube_video_id(link)
        if not video_id:
            raise CoverError('That YouTube link does not point to a video.')
        # maxresdefault only exists for HD uploads; hqdefault always exists.
        candidates = [f'https://i.ytimg.com/vi/{video_id}/{name}.jpg' for name in ('maxresdefault', 'hqdefault')]
        name = f'youtube-{video_id}'
    elif platform == 'tiktok':
        candidates = [_tiktok_thumbnail(link)]
        name = f'tiktok-{tiktok_video_id(link) or "post"}'
    else:
        candidates = [_og_image(link)]
        name = f'{platform}-post'

    last_error = None
    for candidate in candidates:
        try:
            return ContentFile(_to_jpeg(_download(candidate, MAX_IMAGE_BYTES, image=True)), name=f'{name}.jpg')
        except CoverError as error:
            last_error = error
    raise last_error


def _tiktok_thumbnail(link):
    # oEmbed has returned thumbnail_url for years but now often leaves it out; the
    # video page's og:image (also reached from short vm.tiktok.com links) is the fallback.
    try:
        body = _download('https://www.tiktok.com/oembed?' + urlencode({'url': link}), MAX_PAGE_BYTES)
        thumbnail = json.loads(body).get('thumbnail_url')
    except (CoverError, ValueError, AttributeError):
        thumbnail = None
    if thumbnail:
        return thumbnail
    try:
        return _og_image(link)
    except CoverError as error:
        raise CoverError('TikTok did not return a cover for that link. Check the post is public.') from error


class _MetaImageParser(HTMLParser):
    """Collects og:image / twitter:image content from a page's <meta> tags."""

    KEYS = ('og:image:secure_url', 'og:image', 'og:image:url', 'twitter:image', 'twitter:image:src')

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'meta':
            return
        attrs = {key.lower(): value for key, value in attrs if value}
        key = (attrs.get('property') or attrs.get('name') or '').lower()
        if key in self.KEYS and attrs.get('content') and key not in self.found:
            self.found[key] = attrs['content']

    def best(self):
        return next((self.found[key] for key in self.KEYS if key in self.found), None)


def og_image_from_html(html, base_url):
    parser = _MetaImageParser()
    parser.feed(html)
    image = parser.best()
    return urljoin(base_url, image) if image else None


def _og_image(link):
    page = _download(link, MAX_PAGE_BYTES, user_agent=CRAWLER_UA).decode('utf-8', 'replace')
    image = og_image_from_html(page, link)
    if not image:
        raise CoverError("That post's page has no preview picture. It may be private, or the site "
                         "may be refusing automated requests. Upload a photo instead.")
    return image


def _to_jpeg(data):
    try:
        with Image.open(BytesIO(data)) as picture:
            picture.load()
            if min(picture.size) < MIN_SIDE:
                raise CoverError('The post only offers a very small preview picture. Upload a photo instead.')
            if picture.mode in ('RGBA', 'LA', 'P'):
                picture = picture.convert('RGBA')
                flat = Image.new('RGB', picture.size, 'white')
                flat.paste(picture, mask=picture.getchannel('A'))
                picture = flat
            else:
                picture = picture.convert('RGB')
            picture.thumbnail((MAX_SIDE, MAX_SIDE))
            out = BytesIO()
            picture.save(out, 'JPEG', quality=85, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise CoverError('The preview picture could not be read as an image.') from error


# --- network --------------------------------------------------------------

def _host(link):
    try:
        return (urlparse(link).hostname or '').lower()
    except ValueError:
        return ''


def _check_public(url):
    """Refuse anything but http(s) to a public internet address (no internal services)."""
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise CoverError('Only web links can be fetched.')
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443)}
    except (socket.gaierror, UnicodeError) as error:
        raise CoverError(f'Could not find the server for {parsed.hostname}.') from error
    for address in addresses:
        ip = ipaddress.ip_address(address.split('%')[0])
        if not ip.is_global:
            raise CoverError('That link points to a private network address.')


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirects)


def _download(url, limit, user_agent=BROWSER_UA, image=False):
    _check_public(url)
    request = urllib.request.Request(url, headers={'User-Agent': user_agent, 'Accept-Language': 'en'})
    try:
        with _opener.open(request, timeout=TIMEOUT) as response:
            if image and not response.headers.get_content_type().startswith('image/'):
                raise CoverError('The preview link did not return a picture.')
            data = response.read(limit + 1)
    except CoverError:
        raise
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise CoverError('The site is limiting requests right now. Wait a few minutes, then save again or use '
                             'the "Add missing main images from post links" action.') from error
        if error.code in (401, 403, 404, 410):
            raise CoverError('The post could not be opened. Check the link and that the post is public.') from error
        raise CoverError(f'The site answered with an error ({error.code}). Try again later.') from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        logger.info('Cover fetch failed for %s: %s', url, error)
        raise CoverError('The site could not be reached. Try again later, or upload a photo.') from error
    if len(data) > limit:
        raise CoverError('The file is too large to fetch.')
    return data
