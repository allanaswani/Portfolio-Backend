from rest_framework import serializers

from .models import ClientBrief


class ClientBriefSerializer(serializers.ModelSerializer):
    rm_name = serializers.SerializerMethodField()
    display_subject = serializers.CharField(read_only=True)

    class Meta:
        model = ClientBrief
        fields = "__all__"
        read_only_fields = ["rm", "created_at", "updated_at"]

    def get_rm_name(self, obj):
        if obj.rm:
            full = obj.rm.get_full_name().strip()
            return full or obj.rm.username
        return None

    def validate_status(self, value):
        """Only Administration (Director Review) signs a brief, or unsigns one.

        QA RM-CB-021/024 (Dec 2026): the RM's own form could set Signed and
        the server accepted it. An RM may still save a signed brief as long as
        the status itself is left alone."""
        from core.permissions import may_change_administration

        current = getattr(self.instance, "status", ClientBrief.STATUS_DRAFT)
        touches_signed = ClientBrief.STATUS_SIGNED in (value, current) and value != current
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if touches_signed and not may_change_administration(user):
            raise serializers.ValidationError(
                "A brief is signed on Administration > Client Briefs (Director Review).")
        return value

    def validate_opportunities(self, value):
        """Opportunities must be a list of {title, body} objects."""
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Expected a list of opportunities.")
        cleaned = []
        for i, item in enumerate(value):
            if not isinstance(item, dict):
                raise serializers.ValidationError(
                    f"Opportunity #{i + 1} must be an object with 'title' and 'body'."
                )
            cleaned.append({
                "title": str(item.get("title", "")).strip(),
                "body": str(item.get("body", "")).strip(),
            })
        return cleaned
