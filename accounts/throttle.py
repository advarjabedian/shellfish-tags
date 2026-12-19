"""Slows down password guessing on every sign-in form (the app's and the admin's).

After LIMIT failed attempts within WINDOW seconds, for one username or from one address, further
attempts are refused as if the password were wrong, until the window passes. Counts live in the
cache, so they reset when the server restarts; that is enough to make guessing slow.
"""

from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.signals import user_login_failed
from django.core.cache import cache
from django.dispatch import receiver

from config.client import client_address

LIMIT = 10
WINDOW = 15 * 60


def _keys(request, username):
    keys = [f"login-fail:user:{(username or '').strip().lower()}"]
    if request is not None:
        keys.append(f"login-fail:ip:{client_address(request)}")
    return keys


def locked(request, username):
    return any((cache.get(key) or 0) >= LIMIT for key in _keys(request, username))


class ThrottledModelBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if locked(request, username):
            return None
        return super().authenticate(request, username=username, password=password, **kwargs)


@receiver(user_login_failed)
def count_failure(sender, credentials, request=None, **kwargs):
    for key in _keys(request, credentials.get("username")):
        cache.add(key, 0, WINDOW)
        try:
            cache.incr(key)
        except ValueError:          # expired between add and incr
            cache.set(key, 1, WINDOW)
