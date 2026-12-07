from django.utils import timezone
from rest_framework import serializers

from .models import Note


class NoteSerializer(serializers.ModelSerializer):
    is_due = serializers.SerializerMethodField()

    class Meta:
        model = Note
        fields = ["id", "title", "body", "cust_id", "customer_name", "remind_at",
                  "done", "done_at", "created_at", "updated_at", "is_due"]
        read_only_fields = ["done_at", "created_at", "updated_at", "is_due"]

    def get_is_due(self, note):
        return bool(note.remind_at and not note.done and note.remind_at <= timezone.now())

    def validate_title(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Give the note a title.")
        return value

    def update(self, instance, validated_data):
        # done_at follows done; reopening a note clears it.
        if "done" in validated_data and validated_data["done"] != instance.done:
            validated_data["done_at"] = timezone.now() if validated_data["done"] else None
        return super().update(instance, validated_data)

    def create(self, validated_data):
        if validated_data.get("done"):
            validated_data["done_at"] = timezone.now()
        return super().create(validated_data)
