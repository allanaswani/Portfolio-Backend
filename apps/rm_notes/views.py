from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Note
from .serializers import NoteSerializer


@extend_schema(tags=["My Notes"])
class NoteListCreateView(generics.ListCreateAPIView):
    """The caller's own notes. ?status=open|done|due|upcoming, ?q= searches title,
    body and customer."""

    permission_classes = [IsAuthenticated]
    serializer_class = NoteSerializer
    pagination_class = None

    def get_queryset(self):
        rows = Note.objects.filter(user=self.request.user)
        status = self.request.query_params.get("status")
        now = timezone.now()
        if status == "open":
            rows = rows.filter(done=False)
        elif status == "done":
            rows = rows.filter(done=True)
        elif status == "due":
            rows = rows.filter(done=False, remind_at__lte=now)
        elif status == "upcoming":
            rows = rows.filter(done=False, remind_at__gt=now)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            match = Q(title__icontains=q) | Q(body__icontains=q) | Q(customer_name__icontains=q)
            if q.isdigit():
                match |= Q(cust_id=int(q))
            rows = rows.filter(match)
        return rows

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


@extend_schema(tags=["My Notes"])
class NoteDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NoteSerializer

    def get_queryset(self):
        return Note.objects.filter(user=self.request.user)


@extend_schema(tags=["My Notes"])
class NoteDueView(APIView):
    """For the bell: the caller's reminders that are due now (not done)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = (Note.objects.filter(user=request.user, done=False, remind_at__lte=timezone.now())
                .order_by("remind_at"))
        return Response({"count": rows.count(),
                         "items": NoteSerializer(rows[:20], many=True).data})
