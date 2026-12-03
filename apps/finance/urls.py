from django.urls import path

from . import views

urlpatterns = [
    path("annex/reference/", views.AnnexReferenceView.as_view()),
    path("annex/template/", views.AnnexTemplateView.as_view()),
    path("annex/batches/", views.AnnexBatchesView.as_view()),
    path("annex/batches/<int:pk>/", views.AnnexBatchView.as_view()),
    path("annex/batches/<int:pk>/evidence/", views.AnnexEvidenceView.as_view()),
    path("annex/overrides/", views.AnnexOverridesView.as_view()),
    path("annex/accounts/", views.AnnexAccountsView.as_view()),
    path("annex/summary/", views.AnnexSummaryView.as_view()),
]
