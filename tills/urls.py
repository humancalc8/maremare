from django.urls import path

from . import views

urlpatterns = [
    path("remote-request/", views.remote_approval_request, name="pos-remote-request"),
    path("remote-status/", views.remote_approval_status, name="pos-remote-status"),
    path("remote-approval/queue/", views.manager_remote_approval_queue, name="pos-remote-approval-queue"),
    path("remote-approval/decision/", views.manager_remote_approval_decision, name="pos-remote-approval-dashboard-decision"),
    path("remote-decision/<str:token>/", views.remote_approval_decision, name="pos-remote-decision"),
    path("remote-action/request/", views.remote_action_request, name="pos-remote-action-request"),
    path("remote-action/status/", views.remote_action_status, name="pos-remote-action-status"),
    path("remote-action/decision/<str:token>/", views.remote_action_decision, name="pos-remote-action-decision"),
    path("state/", views.state, name="pos-state"),
    path("local-fallback/", views.local_fallback, name="pos-local-fallback"),
    path("authorize/", views.authorize, name="pos-authorize"),
    path("authorization/cancel/", views.cancel_authorization, name="pos-authorization-cancel"),
    path("till/change/", views.change_till, name="pos-till-change"),
    path("cashier-login/", views.cashier_login, name="pos-cashier-login"),
    path("cashier/change/", views.change_cashier, name="pos-cashier-change"),
    path("lock/", views.lock_pos, name="pos-lock"),
    path("unlock/", views.unlock_pos, name="pos-unlock"),
    path("shift/open/", views.open_shift, name="pos-shift-open"),
    path("shift/", views.shift_state, name="pos-shift"),
]
