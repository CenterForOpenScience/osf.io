from django import forms


class ReassignGuidForm(forms.Form):
    justification = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3, 'class': 'form-control'}),
        strip=True,
        label='Justification',
    )


class GuidRedirectUrlForm(forms.Form):
    """Edit a guid's redirect url. A justification is required whenever the url actually changes."""
    redirect_url = forms.URLField(required=False, label='Redirect URL', widget=forms.URLInput(attrs={'class': 'form-control'}))
    justification = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 3, 'class': 'form-control'}),
        strip=True,
        label='Justification',
    )

    def __init__(self, *args, current_redirect_url=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_redirect_url = current_redirect_url or None

    def clean_redirect_url(self):
        return self.cleaned_data['redirect_url'] or None  # empty clears the redirect

    def clean(self):
        cleaned_data = super().clean()
        if 'redirect_url' not in cleaned_data:
            return cleaned_data
        self.changed = cleaned_data['redirect_url'] != self.current_redirect_url
        if self.changed and not cleaned_data.get('justification'):
            self.add_error('justification', 'A justification is required when changing the redirect URL.')
        return cleaned_data
