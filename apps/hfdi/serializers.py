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


def hr_roster():
    """{PF: exit} off HR's employee_table - the bank's own roster. The
    hfdi_employee_data "active" flag is not kept up to date (only the exits
    sheet of an HR upload ever clears it), so who is still employed is read
    from HR instead."""
    from django.db import connection

    out = {}
    with connection.cursor() as cur:
        cur.execute("SELECT FLOOR(staff_id::numeric)::bigint, exit FROM employee_table "
                    "WHERE staff_id IS NOT NULL")
        for pf, gone in cur.fetchall():
            # A PF on the roster twice: still employed if any row says so.
            if out.get(pf) != 0:
                out[pf] = gone
    return out


class HfdiEmployeeDataSerializer(serializers.ModelSerializer):
    #: True still employed (HR exit = 0), False exited, None not on HR's
    #: roster by PF - from employee_table, not the stale "active" column.
    hr_active = serializers.SerializerMethodField()

    class Meta:
        model = HfdiEmployeeData
        fields = "__all__"

    def get_hr_active(self, obj):
        roster = self.context.get("_hr_roster")
        if roster is None:
            try:
                roster = hr_roster()
            except Exception:  # noqa: BLE001 - no HR table here: unknown
                roster = {}
            self.context["_hr_roster"] = roster
        gone = roster.get(obj.staff_pf_number)
        if gone is None:
            return None
        return int(gone) == 0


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
