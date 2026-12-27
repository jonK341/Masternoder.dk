from django import forms


class WithdrawalRequestForm(forms.Form):
    destination_address = forms.CharField(max_length=128)
    amount_mn2 = forms.DecimalField(max_digits=24, decimal_places=8, min_value=0)
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput)
