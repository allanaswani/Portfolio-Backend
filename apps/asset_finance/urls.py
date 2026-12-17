from django.urls import path

from . import views

urlpatterns = [
    path("summary/", views.SummaryView.as_view()),
    path("list/<slug:name>/", views.ListView.as_view()),
    path("refresh/", views.RefreshView.as_view()),
    path("export/", views.ExportView.as_view()),
]
