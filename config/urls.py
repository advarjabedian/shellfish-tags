from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect
from django.urls import include, path

from accounts import billing
from accounts import views as account_views

urlpatterns = [
    path("", lambda request: redirect("tags:dashboard")),
    path("app/billing/", billing.billing_page, name="billing"),
    path("app/billing/checkout/", billing.checkout, name="billing_checkout"),
    path("app/billing/portal/", billing.portal, name="billing_portal"),
    path("stripe/webhook/", billing.webhook, name="stripe_webhook"),
    path("app/", include("tags.urls")),
    path("app/recalls/", include("recalls.urls")),
    path("signup/", account_views.signup, name="signup"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
]
