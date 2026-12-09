"""Linking Boma Yangu "assisted by" spellings to staff in afh_seller_mapping.

The card and the AFH Applications report credit an application on
lower(afh_name) = lower(assisted_by); a mapping row is a person's when its
staff_id is their sales code or PF. A spelling with no row credits nobody -
Eric Mukami and Abed Lelgo (9 Dec 2026).
"""

PLACEHOLDERS = {"", "0", "nan", "none"}


def _branch_name(branch):
    branch = str(branch or "").strip()
    if branch.upper().endswith(" BRANCH"):
        branch = branch[:-7]
    return branch.title()


def plan(pf, afh_name, name="", branch="", org_unit="", code="", properties=None):
    """What linking ``afh_name`` to this person would do ->
    ("linked", row) | ("fill", row) | ("new", fields).

    ``properties``: (staff_unit) for HFCB-Properties staff off
    hfdi_employee_data, whose new row is subsidiary "HFCB Properties" with
    the unit as org_unit too, as their rows carry it (Rosalia Mugo's row:
    org_unit 'Property Sales')."""
    from apps.hfdi.models import AFHSellerMapping
    from apps.staff_management.models import StaffEmployeeData

    pf = str(pf or "").strip()
    keys = {k.upper() for k in (code, pf, f"{pf}.0" if pf.isdigit() else "") if k}
    rows = [r for r in AFHSellerMapping.objects.order_by("id")
            if str(r.staff_id or "").strip().upper() in keys]
    if any(str(r.afh_name or "").strip().lower() == afh_name.lower() for r in rows):
        return "linked", next(r for r in rows
                              if str(r.afh_name or "").strip().lower() == afh_name.lower())
    blank = next((r for r in rows
                  if str(r.afh_name or "").strip().lower() in PLACEHOLDERS), None)
    if blank is not None:
        return "fill", blank
    like = rows[0] if rows else None
    if like is None and properties is not None:
        unit = str(properties or "").strip()
        return "new", dict(staff_id=pf, afh_name=afh_name, name=str(name or "").title(),
                           staff_subsidiary="HFCB Properties", staff_unit=unit,
                           org_unit=org_unit or unit)
    staff = (StaffEmployeeData.objects.filter(staff_pf_number=int(pf)).first()
             if pf.isdigit() else None)
    return "new", dict(
        staff_id=pf, afh_name=afh_name,
        name=str(name or (like.name if like else "") or "").title(),
        staff_subsidiary=(like.staff_subsidiary if like else "HFCB Limited"),
        staff_unit=(like.staff_unit if like else (getattr(staff, "staff_unit", "") or "")),
        org_unit=(org_unit or (like.org_unit if like else _branch_name(branch))),
    )


def apply(action, target, afh_name):
    from apps.hfdi.models import AFHSellerMapping

    if action == "fill":
        target.afh_name = afh_name
        target.save(update_fields=["afh_name"])
    elif action == "new":
        AFHSellerMapping.objects.create(**target)


def describe(action, target):
    if action == "linked":
        return f"already linked on row id {target.id}"
    if action == "fill":
        return (f"set afh_name of row id {target.id} (staff_id {target.staff_id!r}, "
                f"name {target.name!r}, org_unit {target.org_unit!r}; was "
                f"{target.afh_name!r})")
    return f"new row {target}"
