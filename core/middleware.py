"""Send visitors on Vercel's own addresses to the site's main address."""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect

# Vercel's health checks and our deployment checks read this on the raw
# deployment address, so it must answer there instead of redirecting.
EXEMPT_PATHS = ('/healthz/',)


class PrimaryDomainRedirectMiddleware:
    """In production, redirect *.vercel.app hosts to SITE_URL, keeping the path.

    Vercel gives every project an address such as emanhomes.vercel.app that
    cannot be removed. Redirecting it keeps old shared links working while
    everyone ends up on the main domain. Previews are left alone.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            settings.REDIRECT_VERCEL_HOSTS
            and request.get_host().split(':')[0].endswith('.vercel.app')
            and request.path not in EXEMPT_PATHS
        ):
            return HttpResponsePermanentRedirect(f'{settings.SITE_URL}{request.get_full_path()}')
        return self.get_response(request)
