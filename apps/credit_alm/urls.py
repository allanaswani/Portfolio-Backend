from django.urls import path

from . import views

urlpatterns = [
    path("overview/", views.OverviewView.as_view()),
    path("runs/", views.RunsView.as_view()),
    path("listing/", views.ListingView.as_view()),
    path("market-rates/", views.MarketRatesView.as_view()),
    path("restructure-source/", views.RestructureSourceView.as_view()),
    path("<str:kind>/", views.ResultView.as_view()),
    path("<str:kind>/run/", views.RunView.as_view()),
    path("<str:kind>/download/", views.DownloadView.as_view()),
    path("<str:kind>/sheet/<str:key>/", views.SheetView.as_view()),
]
