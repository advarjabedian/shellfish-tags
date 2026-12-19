"""Who is asking: the visitor's address behind Render's proxy."""


def client_address(request):
    """The visitor's address. Render's proxy appends the address it saw to X-Forwarded-For, so the
    last entry is the real one; anything before it was sent by the visitor and can be made up."""
    forwarded = [a.strip() for a in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if a.strip()]
    return forwarded[-1] if forwarded else request.META.get("REMOTE_ADDR", "")
