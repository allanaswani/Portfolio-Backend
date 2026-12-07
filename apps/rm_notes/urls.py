from django.urls import path

from . import views as v

urlpatterns = [
    path("notes/due/",       v.NoteDueView.as_view()),
    path("notes/<int:pk>/",  v.NoteDetailView.as_view()),
    path("notes/",           v.NoteListCreateView.as_view()),
]
