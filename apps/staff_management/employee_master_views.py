"""Employee master upload — the HR staff workbook (``employee_table``).

Port of the old backend's ``staff_management.views.UploadAndProcessEmployeeData``,
still mounted at the same path: ``employee-data/upload-csv/``.

WHAT THE OLD ENDPOINT ACTUALLY DID
----------------------------------
It saved the upload into ``../etls/temp_files`` and ran
``initiate_update_employee_information.sh``, which is a thin wrapper around the
data team's ``cleaning_and_updating_staff_information.py`` (``datawarehouse-etls``).
That script is the real contract, and this module is a port of it. The shell-out
itself cannot survive the move: this backend runs in a container with neither the
``etls`` tree nor the host's python3.6, so a verbatim port of the *view* would
answer "Failed to execute processing script" on every upload. (The
queue-a-request-file pattern in ``core/script_trigger`` is for the report
scripts, which email their own output; this button has to report how many rows
landed, so it does the load itself.)

THE FILE HR UPLOADS
-------------------
An Excel workbook with up to three sheets, each carrying the same header row:

* ``full_list``   — the whole company. Only people **not already in**
  ``employee_table`` are INSERTED from it. Nobody is updated from this sheet and
  nobody is ever deleted, which is why re-uploading last month's file is safe.
* ``exits``       — people who have left.
* ``promotions``  — people who moved role.

``exits`` and ``promotions`` are combined and UPDATE ten columns on the existing
row: ``exit``, ``staff_exit_date``, ``promotion``, ``promotion_date``,
``service_code``, ``department``, ``unit``, ``org_unit``, ``grade``,
``job_title``. A lone CSV is read as a single ``full_list`` sheet.

Headers are HR's own, not the database's — ``staffid``, ``idno``, ``date of
employement`` (sic), ``service yrs``, ``org unit``, ``effective date`` — and
several columns are DERIVED rather than read: ``age`` and ``service_years`` are
recomputed from the dates, ``exit`` / ``promotion`` / ``new`` are flags off those
dates, ``grade`` is normalised to two digits, and ``division`` is forced to match
``department`` for HFBI and HFDI. All of that is ported from the script, so a
file that loaded before loads the same way.

The script also maintains ``hfdi_employee_data`` from the HFDI rows of the same
workbook (insert the new ones, mark the exits inactive); that runs here too.

HR'S NEWER LISTING
------------------
Since Oct 2026 HR also sends ``Employee_Listing_Report``: an .xls with one sheet and
different headers. It is the current staff, so it is read as a ``full_list``. See
:data:`LISTING_COLUMNS` for how its columns map. It says nothing about who has left:
"End Of Contract" is a contract date, not an exit. So nobody is marked as an exit from
it, and those on the roster but not in the file are counted for a person to look at.

Two production quirks the host script never had to think about are handled:

* ``employee_table.id`` may have no sequence or identity default (see
  [[prod-schema-drift]]) — Postgres then substitutes NULL and only INSERTs fail.
  The view checks once and supplies the id itself when there is no default.
* the router reads unmanaged models from ``datawarehouse`` and writes them to
  ``default``. Those are one physical database on production, but "insert the
  people who are not already there" reads and writes in a single pass, which is
  only correct if both halves see the same table — so both are pinned.
"""

import re
from datetime import date, datetime, timezone as dt_timezone

from django.conf import settings
from django.db import DatabaseError, connections, router, transaction
from django.db.models import Max
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
import pandas as pd

from apps.gceo_dashboard.models import EmployeeTable
from apps.hfdi.models import HfdiEmployeeData
from core.permissions import DataManagementPermissions

TAG = ["Staff Management — Employee Master"]

# ── The workbook, exactly as the ETL script expects it ────────────────────────
SHEET_FULL_LIST = "full_list"
SHEET_EXITS = "exits"
SHEET_PROMOTIONS = "promotions"
SHEETS = (SHEET_FULL_LIST, SHEET_EXITS, SHEET_PROMOTIONS)

# HR's own header row (lower-cased and stripped, which is all the script does).
# "date of employement" is misspelled in the source file — kept, or the column
# would stop matching.
WORKBOOK_COLUMNS = [
    "staffid", "name", "idno", "email", "date of birth", "age", "gender",
    "date of employement", "service code", "service yrs", "division",
    "department", "unit", "org unit", "grade", "job title", "staff_exit_date",
    "effective date",
]

# Header -> model field. "new job title" is the alternative spelling the script
# also accepts on the promotions sheet.
COLUMN_MAPPING = {
    "staffid": "staff_id",
    "idno": "national_id",
    "date of birth": "date_of_birth",
    "date of employement": "date_of_employment",
    "service code": "service_code",
    "service yrs": "service_years",
    "org unit": "org_unit",
    "job title": "job_title",
    "new job title": "job_title",
    "effective date": "promotion_date",
}

# Columns the INSERT writes, in the script's order.
INSERT_COLUMNS = [
    "staff_id", "name", "national_id", "email", "date_of_birth", "age", "gender",
    "date_of_employment", "service_code", "service_years", "division", "department",
    "unit", "org_unit", "grade", "job_title", "exit", "promotion", "new",
    "staff_exit_date", "promotion_date", "hfdi_erp_id",
]

# Columns the exits/promotions UPDATE touches — and only these.
UPDATE_COLUMNS = [
    "exit", "staff_exit_date", "promotion", "promotion_date",
    "service_code", "department", "unit", "org_unit", "grade", "job_title",
]

# Department -> division override (the script's own two-entry map).
DEPARTMENT_TO_DIVISION = {"HFBI": "HFBI", "HFDI": "HFDI"}

DIVISION_RENAME = {"HFBI": "HFCB Insurance", "HFDI": "HFCB Properties", "HFC": "HFCB Limited", "HF Group": "HFCB Group"}

# Grade normalisation, then zero-padded to two characters.
GRADE_MAPPING = {"O2": "02", "UNC": "01", "O3": "03", "Tempor": "01", "O1": "01"}

HFDI_DEPARTMENT = "HFDI"
PROPERTIES_DIVISION = "HFCB Properties"

DATE_FIELDS = ["date_of_birth", "date_of_employment", "staff_exit_date", "promotion_date"]

# HR's Employee_Listing_Report -> the loader's headers. Its "Branch" holds what the
# roster calls department (Retail Banking, Credit), "Section" the entity the roster
# calls division (HFCB Limited), "Department" the finer unit (Mombasa Branch), and
# COST CENTER what the roster's org_unit is closest to. Everything else in the file,
# such as bank, emergency contact and membership, is deliberately not read.
LISTING_COLUMNS = {
    "employee code": "staffid", "employee name": "name", "branch": "department",
    "job": "job title", "grade": "grade", "department": "unit",
    "cost center": "org unit", "section": "division", "date hired": "date of employement",
    "birthdate": "date of birth", "gender": "gender", "email": "email",
}
LISTING_MARKS = {"employee code", "employee name", "date hired"}

# Every field the cleaner guarantees on a row, so a sheet missing an optional
# column loads with that column blank instead of raising.
GUARANTEED_FIELDS = [
    "staff_id", "national_id", "date_of_birth", "date_of_employment",
    "service_code", "service_years", "org_unit", "job_title", "promotion_date",
    "email", "age", "gender", "division", "department", "unit", "grade",
    "staff_exit_date",
]


def normalize_sheet_name(name):
    """"Full List", "full_list" and " FULL-LIST " are one sheet."""
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")


def normalize_header(name):
    """Lower-case and collapse whitespace, then apply the script's rename map."""
    text = str(name or "").replace("﻿", "").replace("​", "")
    text = " ".join(text.strip().strip('"').strip("'").lower().split())
    return COLUMN_MAPPING.get(text, text.replace(" ", "_"))


def canon_staff_id(value):
    """``4022``, ``4022.0`` and ``4022.00000`` are all the same person -> 4022."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in ("nan", "none", "null"):
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def employee_db():
    """The one alias every ``employee_table`` statement here uses.

    The router reads unmanaged models from ``datawarehouse`` and returns ``None``
    for their writes, which falls through to ``default``. On production both
    aliases are the same database, so the split is invisible — but "insert the
    people who are not already there" reads and writes in one pass, and that is
    only correct if both halves see the same table.
    """
    return router.db_for_write(EmployeeTable) or "default"


def _id_is_database_generated():
    """Does ``employee_table.id`` fill itself in, or must we supply it?

    Postgres substitutes NULL when a NOT NULL pk has neither a ``nextval``
    default nor an identity, and BigAutoField deliberately omits id from the
    INSERT — the shape of the hfdi target 500 (see [[prod-schema-drift]]).
    """
    try:
        with connections[employee_db()].cursor() as cur:
            cur.execute(
                """
                SELECT (column_default IS NOT NULL)
                       OR (COALESCE(is_identity, 'NO') = 'YES')
                FROM   information_schema.columns
                WHERE  table_name = %s AND column_name = 'id'
                """,
                [EmployeeTable._meta.db_table],
            )
            row = cur.fetchone()
    except Exception:
        return True  # can't tell — let the database try
    return True if row is None else bool(row[0])


# ── Reading the workbook ──────────────────────────────────────────────────────

def read_sheets(upload, listing=None):
    """``{sheet_name: DataFrame}`` from an .xlsx/.xls workbook, or a lone .csv.

    A CSV has no sheets, so it is read as a single ``full_list`` — which is what
    a one-tab file means. ``grade`` is read as text, or "02" arrives as the
    number 2.
    """
    import pandas as pd  # heavy; only needed on an actual upload

    name = (getattr(upload, "name", "") or "").lower()
    try:
        upload.seek(0)
    except Exception:
        pass
    if name.endswith(".csv"):
        return {SHEET_FULL_LIST: pd.read_csv(upload, dtype={"grade": "str"})}
    # .xls is the older binary format HR's system exports, which openpyxl cannot read.
    engine = "xlrd" if name.endswith(".xls") else "openpyxl"
    sheets = pd.read_excel(upload, sheet_name=None, engine=engine, dtype={"grade": "str"})
    out = {}
    for sheet, frame in sheets.items():
        as_of = _listing_date(frame, getattr(upload, "name", ""))
        frame = _listing_from_titled(frame)
        if _is_listing(frame):
            out[SHEET_FULL_LIST] = listing_to_full_list(frame)
            # HR's current staff as at its date: kept as the listing snapshot
            # too, which is what says who is still employed (apps.hfdi.roster).
            if listing is not None:
                listing["snapshot"] = (as_of, listing_snapshot_rows(frame))
        else:
            out[normalize_sheet_name(sheet)] = frame
    return out


_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _listing_date(frame, filename=""):
    """The "Date : 20-Nov-2026" Aruti prints above the heading → date; else
    the month in the file's name ("Employee_Listing_Report-Oct 2026.xls" →
    31 Oct 2026); else today (the listing is current staff)."""
    import calendar

    from .hr_reports import _DATE, _date

    cells = [str(c) for c in frame.columns]
    for i in range(min(15, len(frame))):
        cells += [str(v) for v in frame.iloc[i].tolist()]
    for i, text in enumerate(cells):
        low = " ".join(text.lower().split())
        # Aruti's "Date : 20-Nov-2026" line - not the "Date Hired" heading.
        if low.startswith("date :") or low.startswith("date:") or low == "date":
            for probe in (text, cells[i + 1] if i + 1 < len(cells) else ""):
                found = _DATE.search(probe)
                if found and _date(found.group(1)):
                    return _date(found.group(1))
    named = re.search(r"(?<![a-z])(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
                      r"[\s_\-.]*(20\d\d)", str(filename or "").lower())
    if named:
        year, month = int(named.group(2)), _MONTHS[named.group(1)]
        return date(year, month, calendar.monthrange(year, month)[1])
    return date.today()


def listing_snapshot_rows(frame):
    """The listing's rows in hr_employee_listing's columns (hr_reports.LISTING_KEEP)."""
    from .hr_reports import LISTING_KEEP, _date
    from .models import HrEmployeeListing

    width = {f.name: f.max_length for f in HrEmployeeListing._meta.fields
             if getattr(f, "max_length", None)}
    cols = {}
    for column in frame.columns:
        key = LISTING_KEEP.get(" ".join(str(column).lower().split()))
        if key:
            cols[column] = key
    rows, seen = [], set()
    for record in frame[list(cols)].rename(columns=cols).to_dict("records"):
        pf = canon_staff_id(record.get("pf_number"))
        if pf is None or pf in seen:
            continue
        seen.add(pf)
        row = {"pf_number": pf}
        for key in set(cols.values()) - {"pf_number"}:
            value = record.get(key)
            if value is not None and not isinstance(value, str) and pd.isna(value):
                value = None
            if key in ("date_hired", "end_of_contract"):
                row[key] = _date(value) if isinstance(value, str) else _as_date(value)
            else:
                text = "" if value is None else str(value).strip()
                row[key] = text[:width.get(key, 200)]
        rows.append(row)
    return rows


def _is_listing(frame):
    return LISTING_MARKS <= {" ".join(str(c).lower().split()) for c in frame.columns}


def _listing_from_titled(frame):
    """Aruti's export as HR saves it straight from the system: "Printed By :", "Date :" and two blank rows sit above
    the real heading, so pandas takes "Printed By :" for the header and the sheet is not recognised (2 Dec 2026,
    Employee_Listing_Report_-Nov 2026.xlsx, heading on row 5). Re-head the sheet on the "Employee Code" row when the
    first 15 rows hold it; any other sheet comes back unchanged."""
    if _is_listing(frame):
        return frame
    for i in range(min(15, len(frame))):
        cells = [" ".join(str(v).lower().split()) for v in frame.iloc[i].tolist()]
        if LISTING_MARKS <= set(cells):
            body = frame.iloc[i + 1:].copy()
            body.columns = [str(v).strip() for v in frame.iloc[i].tolist()]
            return body.reset_index(drop=True)
    return frame


#: Headings that changed between Aruti exports, as the older names. "CostCenter" was "COST CENTER"; "Department
#: Group" carries what the older export's "Branch" did (Retail Banking, Credit, Debt Management & Collections), so it
#: is the roster's department when there is no "Branch" column.
LISTING_ALIASES = {"costcenter": "cost center"}


def listing_to_full_list(frame):
    """HR's Employee_Listing_Report as the loader's ``full_list``, its mapped columns only."""
    heads = {" ".join(str(c).lower().split()) for c in frame.columns}
    renamed = {}
    for column in frame.columns:
        key = " ".join(str(column).lower().split())
        key = LISTING_ALIASES.get(key, key)
        if key == "department group" and "branch" not in heads:
            key = "branch"
        target = LISTING_COLUMNS.get(key)
        if target:
            renamed[column] = target
    out = frame[list(renamed)].rename(columns=renamed)
    if "grade" in out.columns:
        out["grade"] = out["grade"].map(_whole_number_text)
    if "org unit" in out.columns:
        out["org unit"] = out["org unit"].map(_whole_number_text)
    return out


def _whole_number_text(value):
    """Excel stores 5 as 5.0, which is not the grade or cost centre "5"."""
    text = str(value).strip() if value is not None else ""
    if text.lower() in ("", "nan", "none"):
        return None
    if text.endswith(".0") and text[:-2].lstrip("-").isdigit():
        return text[:-2]
    return text


def clean_staff_list(frame):
    """The script's ``clean_staff_list``, for one sheet.

    Returns a list of row dicts keyed by model field name, every derived column
    already computed.
    """
    import numpy as np
    import pandas as pd

    frame = frame.copy()
    frame.columns = [normalize_header(c) for c in frame.columns]

    # A row with no name is a spacer or total line in HR's sheet, not a person.
    if "name" not in frame.columns:
        raise ValueError("the sheet has no 'name' column")
    frame = frame[~frame["name"].isna()].copy()

    # A missing optional column is added empty rather than raising: the script
    # would KeyError and abandon the whole file, which tells the uploader nothing.
    for field in GUARANTEED_FIELDS:
        if field not in frame.columns:
            frame[field] = None

    # Division follows the department for the two entities that are their own
    # division.
    frame["division"] = frame.apply(
        lambda row: DEPARTMENT_TO_DIVISION.get(str(row["department"]).strip(), row["division"]),
        axis=1,
    )

    frame["grade"] = frame["grade"].map(_normalize_grade)

    for field in DATE_FIELDS:
        frame[field] = pd.to_datetime(frame[field], errors="coerce")

    # age and service_years are RECOMPUTED — the sheet's own values are ignored,
    # exactly as the script does, so the roster cannot drift from the dates.
    now = pd.Timestamp.now()
    frame["age"] = (now - frame["date_of_birth"]).dt.days // 365
    frame["service_years"] = (now - frame["date_of_employment"]).dt.days // 365

    frame["national_id"] = (
        pd.to_numeric(frame["national_id"], errors="coerce")
        .replace([np.inf, -np.inf], np.nan)
        .astype("Int64").astype("object")
    )

    frame["hfdi_erp_id"] = 0
    frame["exit"] = frame["staff_exit_date"].notna().astype(int)
    frame["promotion"] = frame["promotion_date"].notna().astype(int)
    frame["new"] = (
        frame["date_of_employment"].notna()
        & (frame["date_of_employment"].dt.year == now.year)
    ).astype(int)

    rows = []
    for record in frame.to_dict("records"):
        row = {key: _py(value) for key, value in record.items()}
        row["staff_id"] = canon_staff_id(row.get("staff_id"))
        rows.append(row)
    return rows


def _normalize_grade(value):
    """``O2`` -> ``02``, ``5`` -> ``05`` — the script's map, then two digits."""
    import pandas as pd

    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if not text:
        return None
    return GRADE_MAPPING.get(text, text).zfill(2)


def _py(value):
    """A pandas scalar -> a plain Python value the ORM will accept."""
    import pandas as pd

    if value is None or value is pd.NaT:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if hasattr(value, "item"):  # a numpy scalar
        value = value.item()
    if isinstance(value, str):
        return value.strip() or None
    return value


def _as_datetime(value):
    """A date-only value going into a timestamp column.

    Anchored to UTC midnight so the calendar day survives the round trip; local
    (EAT) midnight would be stored as 21:00 the PREVIOUS day and read back a day
    early.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    else:
        return None
    if settings.USE_TZ and timezone.is_naive(parsed):
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


# ── hfdi_employee_data ────────────────────────────────────────────────────────

def clean_division_staff_list(rows, division):
    """The script's ``clean_division_staff_list`` — one division's rows,
    reshaped into the ``hfdi_employee_data`` columns."""
    wanted = (division or "").strip().lower()
    today = date.today()
    out = []
    for row in rows:
        if str(row.get("division") or "").strip().lower() != wanted:
            continue
        employment_date = _as_date(row.get("date_of_employment"))
        exit_date = _as_date(row.get("staff_exit_date"))
        staff_id = row.get("staff_id")
        out.append({
            "staff_pf_number": staff_id,
            "lead_officer_id": 0,
            "staff_name": _proper_case(row.get("name")),
            "staff_unit": row.get("unit"),
            "staff_role": row.get("job_title"),
            "sales_code": None if staff_id is None else str(staff_id),
            "primary_project": "",
            "team_leader": "",
            "employment_date": employment_date,
            "start_date": _hfdi_start_date(employment_date, today),
            "exit_date": exit_date,
            "active": 0 if exit_date else 1,
            "staff_exit": 1 if exit_date else 0,
            "target_sales": 0,
            "target_collections": 0,
            "input_user": "Strategy Employee Update",
        })
    return out


def _proper_case(name):
    """" (the script's own cleanup)."""
    if not name:
        return None
    return " ".join(str(name).split()).title()


def _hfdi_start_date(employment_date, today):
    """1 January for anyone employed before this year, else the 1st of their
    employment month — the script's rule for where the sales year starts."""
    if employment_date is None:
        return None
    if employment_date.year < today.year:
        return date(today.year, 1, 1)
    return date(employment_date.year, employment_date.month, 1) + pd.DateOffset(months=1)


@extend_schema(tags=TAG)
class UploadAndProcessEmployeeData(APIView):
    """Load the HR staff workbook (multipart field ``file``).

    Response: ``{sheets, inserted, already_present, updated, not_found, hfdi,
    errors[:50], error_count}``.
    """

    permission_classes = [IsAuthenticated, DataManagementPermissions]
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, *args, **kwargs):
        upload = request.FILES.get("file")
        if not upload:
            return Response(
                {"error": "No file uploaded. Send the staff workbook in the 'file' field."},
                status=status.HTTP_400_BAD_REQUEST)
        if not upload.name.lower().endswith((".xlsx", ".xls", ".csv")):
            return Response(
                {"error": "File must be an .xlsx workbook (or a single-sheet .csv)."},
                status=status.HTTP_400_BAD_REQUEST)

        held = {}   # read_sheets puts HR's listing snapshot here, if the file is one
        try:
            sheets = read_sheets(upload, held)
        except Exception as exc:  # noqa: BLE001 — surface the parse failure
            return Response({"error": f"Could not read the file: {exc}"},
                            status=status.HTTP_400_BAD_REQUEST)

        recognised = {name: frame for name, frame in sheets.items() if name in SHEETS}
        if not recognised:
            return Response(
                {"error": f"No usable sheet. Expected one of {list(SHEETS)}; "
                          f"found {list(sheets)}."},
                status=status.HTTP_400_BAD_REQUEST)

        errors, error_count = [], 0
        cleaned = {}
        for name, frame in recognised.items():
            try:
                cleaned[name] = clean_staff_list(frame)
            except Exception as exc:  # noqa: BLE001 — one bad sheet, not the file
                error_count += 1
                errors.append({"sheet": name, "error": str(exc)[:300]})

        if not cleaned:
            return Response({"error": errors[0]["error"] if errors else "Nothing to load."},
                            status=status.HTTP_400_BAD_REQUEST)

        alias = employee_db()
        inserted, already_present, insert_errors = self._insert_new(
            cleaned.get(SHEET_FULL_LIST, []), alias)
        updated, not_found, update_errors = self._update_exits_and_promotions(
            cleaned.get(SHEET_EXITS, []) + cleaned.get(SHEET_PROMOTIONS, []), alias)

        for problem in insert_errors + update_errors:
            error_count += 1
            if len(errors) < 50:
                errors.append(problem)

        hfdi = self._sync_hfdi(cleaned)
        missing = self._active_but_not_on_file(cleaned.get(SHEET_FULL_LIST, []), alias)
        listing = None
        snap = held.get("snapshot")
        if snap and snap[1]:
            from .hr_reports import LISTING, replace_snapshot

            try:
                listing = {"as_of": snap[0].isoformat(),
                           "rows": replace_snapshot(LISTING, snap[0], snap[1])}
            except Exception as exc:  # noqa: BLE001 - the roster load stands
                error_count += 1
                errors.append({"sheet": "hr listing snapshot", "error": str(exc)[:300]})

        return Response(
            {
                "sheets": {"used": sorted(cleaned),
                           "ignored": sorted(set(sheets) - set(cleaned))},
                "inserted": inserted,
                "already_present": already_present,
                "updated": updated,
                "not_found": not_found,
                "active_not_on_file": missing,
                "hfdi": hfdi,
                "hr_listing": listing,
                "errors": errors[:50],
                "error_count": error_count,
            },
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _active_but_not_on_file(rows, alias):
        """How many the roster has as still here whom this list of current staff omits.

        A count for a person to look at. Nobody is marked as having left because of it.
        """
        ids = {r.get("staff_id") for r in rows} - {None}
        if not ids:
            return 0
        on_roster = {
            canon_staff_id(v) for v in EmployeeTable.objects.using(alias)
            .exclude(exit=1).exclude(staff_id=None).values_list("staff_id", flat=True)}
        on_roster.discard(None)
        return len(on_roster - ids)

    # ── full_list -> insert the people who are not already on the roster ─────
    def _insert_new(self, rows, alias):
        rows = [r for r in rows if r.get("staff_id") is not None]
        if not rows:
            return 0, 0, []

        # staff_id is decimal(990,5) on the warehouse mirror, so the roster
        # comes back as Decimal('4028.00000') -> str '4028.0'. int() rejects
        # that; canon_staff_id is the one place that knows the shape.
        existing = {
            canon_staff_id(v) for v in EmployeeTable.objects.using(alias)
            .exclude(staff_id=None).values_list("staff_id", flat=True)
        }
        existing.discard(None)

        db_generates_id = _id_is_database_generated()
        next_id = None
        if not db_generates_id:
            next_id = (EmployeeTable.objects.using(alias)
                       .aggregate(m=Max("id"))["m"] or 0) + 1

        inserted = already_present = 0
        errors = []
        seen = set()
        for row in rows:
            staff_id = row["staff_id"]
            if staff_id in existing or staff_id in seen:
                already_present += 1
                continue
            seen.add(staff_id)
            try:
                fields = self._employee_fields(row)
                # The script blanks promotion_date on the full_list insert — a
                # promotion is recorded from the promotions sheet, not here.
                fields["promotion_date"] = None
                fields["promotion"] = 0
                fields["updated_at"] = timezone.now()
                if not db_generates_id:
                    fields["id"] = next_id
                    next_id += 1
                with transaction.atomic(using=alias):
                    EmployeeTable(**fields).save(using=alias, force_insert=True)
                inserted += 1
            except Exception as exc:  # noqa: BLE001 — keep loading the rest
                if len(errors) < 50:
                    errors.append({"sheet": SHEET_FULL_LIST, "staff_id": staff_id,
                                   "error": str(exc)[:300]})
        return inserted, already_present, errors

    @staticmethod
    def _employee_fields(row):
        fields = {}
        for column in INSERT_COLUMNS:
            value = row.get(column)
            if column in ("date_of_birth", "date_of_employment"):
                value = _as_datetime(value)
            elif column in ("staff_exit_date", "promotion_date"):
                value = _as_date(value)
            elif column in ("staff_id", "age", "service_years", "exit",
                            "promotion", "new", "hfdi_erp_id"):
                value = None if value is None else int(value)
            elif value is not None and not isinstance(value, str):
                value = str(value)
            fields[column] = value
        return fields

    # ── exits + promotions -> update the ten columns, nothing else ───────────
    def _update_exits_and_promotions(self, rows, alias):
        rows = [r for r in rows if r.get("staff_id") is not None]
        if not rows:
            return 0, 0, []

        # One row per person: the flags take the max (present in either sheet
        # wins) and everything else takes the first non-null.
        merged = {}
        for row in rows:
            target = merged.setdefault(row["staff_id"], {})
            for column in UPDATE_COLUMNS:
                value = row.get(column)
                if column in ("exit", "promotion"):
                    target[column] = max(int(target.get(column) or 0), int(value or 0))
                elif target.get(column) is None and value is not None:
                    target[column] = value

        updated = not_found = 0
        errors = []
        for staff_id, values in merged.items():
            try:
                fields = {}
                for column in UPDATE_COLUMNS:
                    value = values.get(column)
                    if column in ("staff_exit_date", "promotion_date"):
                        value = _as_date(value)
                    elif column in ("exit", "promotion"):
                        value = int(value or 0)
                    elif value is not None and not isinstance(value, str):
                        value = str(value)
                    fields[column] = value
                fields["updated_at"] = timezone.now()
                with transaction.atomic(using=alias):
                    count = (EmployeeTable.objects.using(alias)
                             .filter(staff_id=staff_id).update(**fields))
                if count:
                    updated += count
                else:
                    not_found += 1
            except Exception as exc:  # noqa: BLE001
                if len(errors) < 50:
                    errors.append({"sheet": "exits/promotions", "staff_id": staff_id,
                                   "error": str(exc)[:300]})
        return updated, not_found, errors

    # ── the same workbook also maintains hfdi_employee_data ──────────────────
    def _sync_hfdi(self, cleaned):
        all_rows = [row for rows in cleaned.values() for row in rows]
        candidates = [c for c in clean_division_staff_list(all_rows, PROPERTIES_DIVISION)
                      if c["staff_pf_number"] is not None]

        existing = set(HfdiEmployeeData.objects.values_list("staff_pf_number", flat=True))
        inserted = 0
        seen = set()
        for row in candidates:
            pf = row["staff_pf_number"]
            if pf in existing or pf in seen:
                continue
            seen.add(pf)
            HfdiEmployeeData.objects.create(**row)
            inserted += 1

        # An exit marks the HFDI record inactive; only the exits sheet does this.
        exits = clean_division_staff_list(cleaned.get(SHEET_EXITS, []), PROPERTIES_DIVISION)
        updated = 0
        for row in exits:
            if row["staff_pf_number"] is None:
                continue
            updated += HfdiEmployeeData.objects.filter(
                staff_pf_number=row["staff_pf_number"]
            ).update(staff_exit=row["staff_exit"], exit_date=row["exit_date"],
                     active=row["active"])
        return {"inserted": inserted, "exits_updated": updated}


@extend_schema(tags=TAG)
class EmployeeMasterTemplateView(APIView):
    """The workbook shape the upload expects, so the template can never drift
    from the loader (the frontend keeps a copy for its offline header check)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({
            "columns": WORKBOOK_COLUMNS,
            "sheets": list(SHEETS),
            "required": ["staffid", "name"],
            "derived": ["age", "service_years", "exit", "promotion", "new",
                        "grade (padded to 2 digits)", "division (HFBI/HFDI)"],
            "note": "One .xlsx with a full_list sheet (inserts people not yet on "
                    "the roster) and optional exits / promotions sheets (which "
                    "update exit, promotion, service code, department, unit, org "
                    "unit, grade and job title). Nobody is ever deleted. A single "
                    "CSV is read as a lone full_list sheet.",
        })


# ── One record at a time: view, add, edit, delete ────────────────────────────
#
# The upload above is the bulk path. These let Administration correct or add a
# single person on ``employee_table`` from the All Employees screen - every
# column is editable. They read and write through ``employee_db()``, the same
# alias the upload uses, and supply the id themselves where the table has no
# sequence (see _id_is_database_generated). Every change is logged with who
# made it and which fields moved.

import logging

from rest_framework import serializers

from core.permissions import IsAdministrationUser

_change_log = logging.getLogger("staff_management.employee_table")


class _CalendarDate(serializers.Field):
    """A date-only value on a timestamp column (date_of_birth,
    date_of_employment): read back as YYYY-MM-DD, written at UTC midnight like
    the upload does, so the calendar day survives the round trip."""

    def to_representation(self, value):
        day = _as_date(value)
        return day.isoformat() if day else None

    def to_internal_value(self, data):
        if data in (None, ""):
            return None
        try:
            day = date.fromisoformat(str(data)[:10])
        except ValueError:
            raise serializers.ValidationError("Use a date as YYYY-MM-DD.")
        return _as_datetime(day)


class _StaffId(serializers.Field):
    """The PF number. Declared numeric on the model, but production's
    ``employee_table.staff_id`` is ``character varying`` - so it is read
    through canon_staff_id whatever it holds ("3439", "3439.0", 3439.00000)
    and written as the plain whole number's text."""

    def to_representation(self, value):
        return canon_staff_id(value)

    def to_internal_value(self, data):
        if data in (None, ""):
            return None
        number = canon_staff_id(data)
        if number is None:
            raise serializers.ValidationError("Staff ID must be a whole number.")
        return number


from apps.staff_management.staff_ids import staff_id_matches, with_staff_id  # noqa: E402


class EmployeeRecordSerializer(serializers.ModelSerializer):
    staff_id = _StaffId(allow_null=True, required=False)
    date_of_birth = _CalendarDate(allow_null=True, required=False)
    date_of_employment = _CalendarDate(allow_null=True, required=False)

    class Meta:
        model = EmployeeTable
        fields = [
            "id", "staff_id", "name", "national_id", "email", "gender",
            "date_of_birth", "age", "date_of_employment", "service_code",
            "service_years", "division", "department", "unit", "org_unit",
            "grade", "job_title", "hfdi_erp_id", "exit", "staff_exit_date",
            "promotion", "promotion_date", "new", "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]

    def validate(self, attrs):
        if self.instance is None and attrs.get("staff_id") is None:
            raise serializers.ValidationError(
                {"staff_id": "Staff ID (PF number) is required."})
        return attrs

    def validate_staff_id(self, value):
        if value is None:
            raise serializers.ValidationError("Staff ID (PF number) is required.")
        taken = with_staff_id(EmployeeTable.objects.using(employee_db()), value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError(
                f"Staff ID {value} is already on the roster.")
        return value


def _record_queryset():
    return EmployeeTable.objects.using(employee_db())


def _changed(before, after):
    return sorted(k for k in after if before.get(k) != after.get(k))


def _refused(exc, request, what):
    """A database refusal as a message the form can show, not a bare 500 page.
    The full traceback still goes to the log."""
    _change_log.exception("employee_table: %s could not %s", request.user.username, what)
    return Response(
        {"detail": f"The database refused this change: {str(exc).strip().splitlines()[0][:300]}"},
        status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@extend_schema(tags=["Staff Management — Employee master"])
class EmployeeRecordListCreateView(APIView):
    """``GET employee-data/`` - the roster, ``?search=`` on name, staff ID,
    national ID, e-mail, department or job title (``?limit=``, default 100).
    ``POST employee-data/`` - add one person."""

    permission_classes = [IsAuthenticated, IsAdministrationUser]

    def get(self, request):
        from django.db.models import Q

        qs = _record_queryset().order_by("name")
        search = (request.query_params.get("search") or "").strip()
        if search:
            match = (Q(name__icontains=search) | Q(email__icontains=search)
                     | Q(national_id__icontains=search)
                     | Q(department__icontains=search)
                     | Q(job_title__icontains=search))
            number = canon_staff_id(search)
            if number is not None:
                pf_match, cast = staff_id_matches(number)
                qs = qs.annotate(_sid=cast)
                match |= pf_match
            qs = qs.filter(match)
        try:
            limit = max(1, min(int(request.query_params.get("limit") or 100), 2000))
        except ValueError:
            limit = 100
        return Response(EmployeeRecordSerializer(qs[:limit], many=True).data)

    def post(self, request):
        try:
            return self._add(request)
        except DatabaseError as exc:
            return _refused(exc, request, "add an employee")

    def _add(self, request):
        serializer = EmployeeRecordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        alias = employee_db()
        fields = dict(serializer.validated_data, updated_at=timezone.now())
        if not _id_is_database_generated():
            fields["id"] = (_record_queryset().aggregate(m=Max("id"))["m"] or 0) + 1
        try:
            with transaction.atomic(using=alias):
                record = EmployeeTable(**fields)
                record.save(using=alias, force_insert=True)
        except DatabaseError as exc:
            return _refused(exc, request, "add an employee")
        _change_log.info("employee_table: %s added staff %s (id %s)",
                         request.user.username, record.staff_id, record.pk)
        return Response(EmployeeRecordSerializer(record).data,
                        status=status.HTTP_201_CREATED)


@extend_schema(tags=["Staff Management — Employee master"])
class EmployeeRecordDetailView(APIView):
    """``GET / PUT / PATCH / DELETE employee-data/<id>/`` - one person."""

    permission_classes = [IsAuthenticated, IsAdministrationUser]

    def _record(self, pk):
        return _record_queryset().filter(pk=pk).first()

    def get(self, request, pk):
        record = self._record(pk)
        if record is None:
            return Response({"detail": "No such employee."}, status=404)
        return Response(EmployeeRecordSerializer(record).data)

    def put(self, request, pk):
        try:
            return self._update(request, pk, partial=False)
        except DatabaseError as exc:
            return _refused(exc, request, f"edit employee {pk}")

    def patch(self, request, pk):
        try:
            return self._update(request, pk, partial=True)
        except DatabaseError as exc:
            return _refused(exc, request, f"edit employee {pk}")

    def _update(self, request, pk, partial):
        record = self._record(pk)
        if record is None:
            return Response({"detail": "No such employee."}, status=404)
        before = EmployeeRecordSerializer(record).data
        serializer = EmployeeRecordSerializer(record, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        for field, value in serializer.validated_data.items():
            setattr(record, field, value)
        record.updated_at = timezone.now()
        alias = employee_db()
        try:
            with transaction.atomic(using=alias):
                record.save(using=alias)
        except DatabaseError as exc:
            return _refused(exc, request, f"edit employee {pk}")
        after = EmployeeRecordSerializer(record).data
        _change_log.info("employee_table: %s edited staff %s (id %s): %s",
                         request.user.username, record.staff_id, record.pk,
                         ", ".join(_changed(before, after)) or "no change")
        return Response(after)

    def delete(self, request, pk):
        record = self._record(pk)
        if record is None:
            return Response({"detail": "No such employee."}, status=404)
        staff_id = record.staff_id
        alias = employee_db()
        try:
            with transaction.atomic(using=alias):
                record.delete(using=alias)
        except DatabaseError as exc:
            return _refused(exc, request, f"delete employee {pk}")
        _change_log.info("employee_table: %s deleted staff %s (id %s)",
                         request.user.username, staff_id, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)
