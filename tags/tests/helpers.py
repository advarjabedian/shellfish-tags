import io
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from PIL import Image

from accounts.models import Company, Profile


def photo_bytes(color=(200, 180, 120), size=(640, 480), fmt="JPEG"):
    """A small solid picture. Different colours give different files (and different hashes)."""
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format=fmt)
    return out.getvalue()


def make_login(email="buyer@example.com", company_name="Harbor Fish", kind=Company.DEALER, state="CA", plan="dealer"):
    # A paid plan set by hand (no Stripe subscription), so the app opens without a card.
    company = Company.objects.create(name=company_name, kind=kind, state=state, plan=plan)
    user = get_user_model().objects.create_user(username=email, email=email, password="correct horse 9")
    Profile.objects.create(user=user, company=company)
    return user, company


class StubClient:
    """Stands in for anthropic.Anthropic(). Records each request and returns `text` as the answer."""

    def __init__(self, text, stop_reason="end_turn", raises=None):
        self.text, self.stop_reason, self.raises = text, stop_reason, raises
        self.calls = []
        self.messages = SimpleNamespace(create=self._create("stable"))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create("beta")))

    def _create(self, surface):
        def create(**kwargs):
            self.calls.append((surface, kwargs))
            if self.raises:
                raise self.raises
            return SimpleNamespace(
                stop_reason=self.stop_reason,
                content=[SimpleNamespace(type="thinking", thinking=""),
                         SimpleNamespace(type="text", text=self.text)],
                model=kwargs["model"],
                usage=SimpleNamespace(input_tokens=1500, output_tokens=200),
            )
        return create
