from urllib.parse import urlsplit

from django import forms

from .models import Link


class LinkForm(forms.ModelForm):
    class Meta:
        model = Link
        fields = ["target"]
        labels = {"target": "Long link"}
        # "example.com" without https:// is fine, Django adds it.
        field_classes = {"target": forms.URLField}
        widgets = {"target": forms.URLInput(attrs={
            "placeholder": "https://example.com/a-very-long-address",
            "class": "input", "autocomplete": "off",
            # The browser would refuse "example.com" before we can fix it.
            "type": "text", "inputmode": "url",
        })}

    def __init__(self, *args, own_host="", **kwargs):
        super().__init__(*args, **kwargs)
        self.own_host = own_host
        self.fields["target"].assume_scheme = "https"

    def clean_target(self):
        target = self.cleaned_data["target"]
        # A short link to a short link could go round in a circle.
        if urlsplit(target).hostname == self.own_host.split(":")[0]:
            raise forms.ValidationError("This link already belongs to this site.")
        return target
