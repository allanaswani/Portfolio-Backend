"""Commission input files: the monthly workbooks the DSR commission run needs
that arrive by email - the Telesales Agents Sales Dashboard, the insurers'
production and life files, the staff map, the paid list.

The run (HFCB_Commission.py) is on 128.2.1.25, reached only through VPN and a
jump server, so nobody can drop a file in its raw_dumps from a laptop. This
app is reachable, and both app tiers share the database on that host: a file
uploaded here is kept in bo_workbook_file (key ``cin:<hash of the name>``,
the file base64 in the payload) and the run writes every one of them into
raw_dumps before it reads its inputs. The run finds each by its sheet names,
so the file name does not matter.
"""
from __future__ import annotations

import base64
import hashlib

from drf_spectacular.utils import extend_schema
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .workbook_views import may_load

PREFIX = "cin:"
MAX_BYTES = 15 * 1024 * 1024
EXTENSIONS = (".xlsx", ".xlsm", ".xlsb", ".xls", ".csv")


def kind_for(name: str) -> str:
    """The row key for a file name (bo_workbook_file.kind is 40 characters)."""
    return PREFIX + hashlib.sha1(name.strip().lower().encode("utf-8")).hexdigest()[:24]


def listing():
    from .models import BoWorkbookFile

    rows = BoWorkbookFile.objects.filter(kind__startswith=PREFIX).order_by("-loaded_at")
    return [{"name": r.file_name, "size": (r.payload or {}).get("size"),
             "loaded_by": r.loaded_by, "loaded_at": r.loaded_at} for r in rows]


@extend_schema(tags=["Staff Management - Commission"])
class CommissionInputsView(APIView):
    """GET the files waiting for the commission run; POST ``file`` to add or
    replace one (same name replaces); DELETE ``?name=`` to take one away."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def _denied(self, request):
        if not may_load(request.user):
            return Response({"detail": "Only an administrator can load commission files."}, status=403)
        return None

    def get(self, request):
        return self._denied(request) or Response({"results": listing()})

    def post(self, request):
        denied = self._denied(request)
        if denied:
            return denied
        from .models import BoWorkbookFile

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"file": "Choose the file first."}, status=400)
        name = upload.name.replace("\\", "/").split("/")[-1].strip()
        if not name.lower().endswith(EXTENSIONS):
            return Response({"file": f"{name} is not an Excel or CSV file."}, status=400)
        if upload.size > MAX_BYTES:
            return Response({"file": f"That file is {upload.size / 1024 / 1024:.1f} MB; "
                                     f"the limit is {MAX_BYTES // 1024 // 1024} MB."}, status=400)
        data = upload.read()
        BoWorkbookFile.objects.update_or_create(kind=kind_for(name), defaults={
            "file_name": name,
            "payload": {"b64": base64.b64encode(data).decode("ascii"), "size": len(data)},
            "loaded_by": request.user.get_username(),
        })
        return Response({"saved": name, "results": listing()}, status=201)

    def delete(self, request):
        denied = self._denied(request)
        if denied:
            return denied
        from .models import BoWorkbookFile

        name = (request.query_params.get("name") or "").strip()
        if not name:
            return Response({"name": "Which file?"}, status=400)
        deleted, _ = BoWorkbookFile.objects.filter(kind=kind_for(name)).delete()
        if not deleted:
            return Response({"detail": f"{name} is not loaded."}, status=404)
        return Response({"deleted": name, "results": listing()})
