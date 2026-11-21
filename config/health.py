"""Answer the hosting health check before anything else looks at the request.

Render's health checker reaches the service by an internal address, so its Host header is not one
of ALLOWED_HOSTS and it comes over plain http. Django would answer 400 (unknown host) or redirect
to https, and Render would never make the deploy live. This middleware sits first and answers
/healthz (and Render's checker on any path, e.g. a health check path set to /closures/) after
confirming the database responds, without reading the Host header.
"""

from django.db import connection
from django.http import HttpResponse

HEALTH_PATHS = {"/healthz", "/healthz/"}


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from_render = request.META.get("HTTP_USER_AGENT", "").startswith("Render/")
        if request.path in HEALTH_PATHS or from_render:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("select 1")
            except Exception:
                return HttpResponse("database unavailable", status=503, content_type="text/plain")
            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)
