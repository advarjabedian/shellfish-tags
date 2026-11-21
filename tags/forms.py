from django import forms
from django.conf import settings
from django.utils import timezone

from .models import Movement, TagScan
from .reader import fields as tag_fields
from .reader.normalize import clean_state


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        return [super(MultipleFileField, self).clean(f, initial) for f in files if f]


class UploadForm(forms.Form):
    photos = MultipleFileField(
        label="Tag photos",
        widget=MultipleFileInput(attrs={"accept": "image/*"}),
        help_text="Take a photo of each tag, or choose pictures already on this device.",
    )
    received_on = forms.DateField(label="Received", widget=DateInput(), initial=timezone.localdate)
    supplier = forms.CharField(label="Bought from", max_length=200, required=False)
    invoice_ref = forms.CharField(label="Invoice or PO", max_length=80, required=False)

    def clean_photos(self):
        photos = self.cleaned_data["photos"]
        if not photos:
            raise forms.ValidationError("Choose at least one photo.")
        if len(photos) > settings.MAX_TAG_PHOTOS_PER_UPLOAD:
            raise forms.ValidationError(
                f"Upload at most {settings.MAX_TAG_PHOTOS_PER_UPLOAD} photos at a time."
            )
        for photo in photos:
            if photo.size > settings.MAX_TAG_PHOTO_BYTES:
                raise forms.ValidationError(f"{photo.name} is too large (over 25 MB).")
        return photos


class ScanForm(forms.ModelForm):
    """The review screen: every tag field plus the receiving details."""

    class Meta:
        model = TagScan
        fields = [
            "tag_type", *tag_fields.FIELD_KEYS,
            "received_on", "supplier", "invoice_ref", "emptied_on", "notes",
        ]
        widgets = {
            "harvest_date": DateInput(), "final_harvest_date": DateInput(), "ship_date": DateInput(),
            "received_on": DateInput(), "emptied_on": DateInput(),
            "other_text": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in tag_fields.FIELD_KEYS:
            self.fields[key].label = tag_fields.BY_KEY[key].label

    def clean_harvest_state(self):
        return clean_state(self.cleaned_data.get("harvest_state"))

    def clean(self):
        data = super().clean()
        harvest, received = data.get("harvest_date"), data.get("received_on")
        if harvest and received and harvest > received:
            self.add_error("harvest_date", "The harvest date is after the day it was received.")
        emptied = data.get("emptied_on")
        if emptied and received and emptied < received:
            self.add_error("emptied_on", "This is before the day the container was received.")
        return data


class MovementForm(forms.ModelForm):
    class Meta:
        model = Movement
        fields = ["kind", "moved_on", "customer", "quantity", "reference"]
        widgets = {"moved_on": DateInput()}
