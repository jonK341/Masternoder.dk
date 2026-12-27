from django.urls import path

from . import views

app_name = "rpc"

urlpatterns = [
    path("withdrawals/", views.withdrawals, name="withdrawals"),
    path("withdrawals/<uuid:withdrawal_id>/approve/", views.approve_withdrawal_view, name="approve_withdrawal"),
    path("withdrawals/<uuid:withdrawal_id>/reject/", views.reject_withdrawal_view, name="reject_withdrawal"),
]
