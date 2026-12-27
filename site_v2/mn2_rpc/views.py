from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from mn2_user_auth.models import UserProfile
from mn2_user_auth.services import InsufficientBalance

from .client import RPCError
from .forms import WithdrawalRequestForm
from .models import WithdrawalRequest
from .transactions import (
    InvalidWithdrawalAddress,
    WithdrawalError,
    approve_withdrawal,
    create_withdrawal_request,
    reject_withdrawal,
)


@login_required
def withdrawals(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    if request.method == "POST" and settings.MN2_WITHDRAWALS_ENABLED:
        form = WithdrawalRequestForm(request.POST)
        if form.is_valid():
            try:
                withdrawal = create_withdrawal_request(
                    user=request.user,
                    destination_address=form.cleaned_data["destination_address"],
                    amount_mn2=form.cleaned_data["amount_mn2"],
                    idempotency_key=form.cleaned_data["idempotency_key"],
                )
            except InvalidWithdrawalAddress as exc:
                form.add_error("destination_address", str(exc))
            except RPCError:
                messages.error(request, "The MN2 daemon is unavailable; no balance was reserved.")
            except (WithdrawalError, InsufficientBalance) as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"Withdrawal status: {withdrawal.get_status_display()}.")
                return redirect("rpc:withdrawals")
    else:
        form = WithdrawalRequestForm(initial={"idempotency_key": uuid4()})

    return render(
        request,
        "rpc/withdrawals.html",
        {
            "form": form,
            "profile": profile,
            "withdrawals": WithdrawalRequest.objects.filter(profile=profile),
            "pending_approvals": (
                WithdrawalRequest.objects.filter(status=WithdrawalRequest.Status.PENDING_APPROVAL)
                if request.user.is_staff
                else ()
            ),
            "withdrawals_enabled": settings.MN2_WITHDRAWALS_ENABLED,
            "min_withdrawal": settings.MN2_MIN_WITHDRAWAL,
            "points_per_mn2": settings.POINTS_PER_MN2,
            "daily_limit": settings.MN2_DAILY_WITHDRAWAL_LIMIT,
            "cooldown_seconds": settings.MN2_WITHDRAWAL_COOLDOWN_SECONDS,
            "large_threshold": settings.MN2_LARGE_WITHDRAWAL_THRESHOLD,
        },
    )


@staff_member_required
@require_POST
def approve_withdrawal_view(request, withdrawal_id):
    withdrawal = get_object_or_404(WithdrawalRequest, pk=withdrawal_id)
    try:
        result = approve_withdrawal(withdrawal_id=withdrawal.pk, staff_user=request.user)
    except WithdrawalError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Withdrawal status: {result.get_status_display()}.")
    return redirect("admin:mn2_rpc_withdrawalrequest_changelist")


@staff_member_required
@require_POST
def reject_withdrawal_view(request, withdrawal_id):
    withdrawal = get_object_or_404(WithdrawalRequest, pk=withdrawal_id)
    try:
        result = reject_withdrawal(withdrawal_id=withdrawal.pk, staff_user=request.user)
    except WithdrawalError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Withdrawal status: {result.get_status_display()}; points were refunded.")
    return redirect("admin:mn2_rpc_withdrawalrequest_changelist")
