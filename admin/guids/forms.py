from django import forms
from osf.utils.guid_redirect import MAX_GUID_REDIRECT_BATCH_SIZE, parse_guid_redirect_csv


MAX_GUID_REDIRECT_CSV_BYTES = 2 * 1024 * 1024  # 2 MB; 2,000 rows


class GuidRedirectCsvUploadForm(forms.Form):
    csv_file = forms.FileField(
        label='CSV file',
        widget=forms.ClearableFileInput(attrs={'accept': '.csv,text/csv', 'class': 'form-control'}),
    )

    def clean_csv_file(self):
        upload = self.cleaned_data['csv_file']
        if upload.size > MAX_GUID_REDIRECT_CSV_BYTES:
            raise forms.ValidationError('The file is larger than 2 MB.')
        try:
            rows = parse_guid_redirect_csv(upload.read())
        except ValueError as error:
            raise forms.ValidationError(str(error))
        if len(rows) > MAX_GUID_REDIRECT_BATCH_SIZE:
            raise forms.ValidationError(
                f'The file has {len(rows)} rows; the maximum is {MAX_GUID_REDIRECT_BATCH_SIZE}.'
            )
        self.cleaned_data['rows'] = rows
        return upload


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
