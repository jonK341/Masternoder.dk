from django import forms


class CheckoutForm(forms.Form):
    checkout_key = forms.UUIDField(widget=forms.HiddenInput)
    payment_method = forms.ChoiceField(
        required=False,
        initial="internal_points",
        choices=(
            ("internal_points", "Internal points"),
            ("mn2_onchain", "Masternoder2 (on-chain)"),
        ),
    )
    shipping_full_name = forms.CharField(max_length=120, required=False)
    shipping_address1 = forms.CharField(max_length=180, required=False)
    shipping_address2 = forms.CharField(max_length=180, required=False)
    shipping_city = forms.CharField(max_length=100, required=False)
    shipping_postal_code = forms.CharField(max_length=24, required=False)
    shipping_country_code = forms.CharField(max_length=2, required=False)

    def __init__(self, *args, requires_shipping=False, onchain_enabled=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.requires_shipping = requires_shipping
        self.fields["payment_method"].choices = [("internal_points", "Internal points")]
        if onchain_enabled:
            self.fields["payment_method"].choices.append(("mn2_onchain", "Masternoder2 (on-chain)"))
        if requires_shipping:
            for name in (
                "shipping_full_name",
                "shipping_address1",
                "shipping_city",
                "shipping_postal_code",
                "shipping_country_code",
            ):
                self.fields[name].required = True

    def clean_shipping_country_code(self):
        country_code = self.cleaned_data["shipping_country_code"].strip().upper()
        if self.requires_shipping and len(country_code) != 2:
            raise forms.ValidationError("Enter a two-letter country code.")
        return country_code
