from rest_framework import serializers

from core.serializers import WarehouseModelSerializer
from .models import (
    Project, Targets, Sales, ObligationSummary, CrmProject, CrmSalesRecord,
    LegacyProject, LegacySalesRecord, HfdiManualFinanceEntry, HfdiTargets,
    HfdiEmployeeData, HfdiEmployeeDataSalesRecord, HfdiScorecardPerformanceRecord,
    WeightedDashboardManualSales, HfdiCustomersHfcMortgages,
    ProjectTitanDailyCollections, ProjectTitanPlotsAllocation, ProjectTitanPlotsAllocationFieldChange,
    ProjectTitanPlotsAgentAllocation,
    HfdiProjectsDailyCollectionsData, HfdiProjectsInventorySalesData,
    AffordableHousingApplication, AffordableHousingRegistrations,
    AffordableHousingProjectsPipeline, AFHSellerMapping,
    ProjectInventoryLegalDocumentsStatus,
)


class ProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Project
        fields = "__all__"


class TargetsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Targets
        fields = "__all__"


class SalesSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sales
        fields = "__all__"


class ObligationSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = ObligationSummary
        fields = "__all__"


class CrmProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = CrmProject
        fields = "__all__"


class CrmSalesRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = CrmSalesRecord
        fields = "__all__"


class LegacyProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = LegacyProject
        fields = "__all__"


class LegacySalesRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = LegacySalesRecord
        fields = "__all__"


class HfdiManualFinanceEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = HfdiManualFinanceEntry
        fields = "__all__"


class HfdiTargetsSerializer(serializers.ModelSerializer):
    class Meta:
        model = HfdiTargets
        fields = "__all__"


class HfdiEmployeeDataSerializer(serializers.ModelSerializer):
    #: True still employed, False exited, None HR has never had the PF - from
    #: exit dates and HR's latest listing (apps.hfdi.roster), not the stale
    #: "active" column. hr_status says why.
    hr_active = serializers.SerializerMethodField()
    hr_status = serializers.SerializerMethodField()

    class Meta:
        model = HfdiEmployeeData
        fields = "__all__"

    def _status(self, obj):
        roster = self.context.get("_hr_roster")
        if roster is None:
            from .roster import Roster

            try:
                roster = Roster()
            except Exception:  # noqa: BLE001 - no HR table here: unknown
                roster = False
            self.context["_hr_roster"] = roster
        if not roster:
            return None, "HR roster not available"
        state, why, _when = roster.status(obj.staff_pf_number, obj.exit_date)
        return state, why

    def get_hr_active(self, obj):
        return self._status(obj)[0]

    def get_hr_status(self, obj):
        return self._status(obj)[1]


class HfdiEmployeeDataSalesRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = HfdiEmployeeDataSalesRecord
        fields = "__all__"


class HfdiScorecardPerformanceRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = HfdiScorecardPerformanceRecord
        fields = "__all__"


class WeightedDashboardManualSalesSerializer(serializers.ModelSerializer):
    class Meta:
        model = WeightedDashboardManualSales
        fields = "__all__"


class HfdiCustomersHfcMortgagesSerializer(serializers.ModelSerializer):
    class Meta:
        model = HfdiCustomersHfcMortgages
        fields = "__all__"


class ProjectTitanDailyCollectionsSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectTitanDailyCollections
        fields = "__all__"


class ProjectTitanPlotsAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectTitanPlotsAllocation
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class ProjectTitanPlotsAllocationFieldChangeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectTitanPlotsAllocationFieldChange
        fields = "__all__"


class ProjectTitanPlotsAgentAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectTitanPlotsAgentAllocation
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class HfdiProjectsDailyCollectionsDataSerializer(WarehouseModelSerializer):
    class Meta:
        model = HfdiProjectsDailyCollectionsData
        fields = "__all__"


class HfdiProjectsInventorySalesDataSerializer(WarehouseModelSerializer):
    class Meta:
        model = HfdiProjectsInventorySalesData
        fields = "__all__"


class AffordableHousingApplicationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AffordableHousingApplication
        fields = "__all__"


class AffordableHousingRegistrationsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AffordableHousingRegistrations
        fields = "__all__"


class AffordableHousingProjectsPipelineSerializer(serializers.ModelSerializer):
    class Meta:
        model = AffordableHousingProjectsPipeline
        fields = "__all__"


class AFHSellerMappingSerializer(serializers.ModelSerializer):
    class Meta:
        model = AFHSellerMapping
        fields = "__all__"


class ProjectInventoryLegalDocumentsStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectInventoryLegalDocumentsStatus
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")
