from django.urls import path
from . import views
from .bank_revenue import BankRevenueView

urlpatterns = [
    path("bank-revenue/",       BankRevenueView.as_view()),
    path("targets/",            views.TargetListCreateView.as_view()),
    path("targets/<int:pk>/",   views.TargetDetailView.as_view()),
    path("targets/matrix/",     views.TargetsMatrixView.as_view()),
    path("exec-brief/",         views.ExecBriefView.as_view()),
]
