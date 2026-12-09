"""Why are this person's affordable-housing sales not on their card?

    manage.py afh_doctor "Eric Mukami"
    manage.py afh_doctor AKL3116 --month 2026-11

Prints, read-only:

1. who the card belongs to (code, PF, role, branch);
2. every ``afh_seller_mapping`` row that is theirs (by staff_id = sales code
   or PF, the way the card picks them) and every row whose AFH name carries
   their surname - with the AFH name quoted, so a stray space shows;
3. every Boma Yangu application whose "assisted by" carries their surname,
   and for each one whether the card counts it and, if not, why;
4. what the card's own counting returns for the person (and for their
   branch), to the month end and to today;
5. the property lines of the month's card and of today's live card exactly
   as the scorecard page gets them, and whether the month's card is signed.

Nothing is written.
"""

from django.core.management.base import BaseCommand, CommandError


def _q(text):
    return repr(text) if text is not None else "None"


class Command(BaseCommand):
    help = "Explain why a person's affordable-housing sales do or do not reach their card."

    def add_arguments(self, parser):
        parser.add_argument("who", help='A sales code or a name ("Eric Mukami").')
        parser.add_argument(
            "--month", default="",
            help="YYYY-MM of the card to check. Default: last month.")
        parser.add_argument(
            "--like", default="",
            help="Text to look for in the AFH names and in 'assisted by'. "
                 "Default: the surname on the roster.")
        parser.add_argument("--project", default="",
                            help="An HFCB-Properties project to show units of (e.g. bongo).")
        parser.add_argument("--unit", default="", help="With --project: the unit/plot (e.g. 95).")

    def handle(self, **options):
        from apps.hfdi.models import AffordableHousingApplication, AFHSellerMapping
        from apps.staff_management import live_scorecard as ls
        from apps.staff_management.management.commands.card_doctor import _by_name
        from apps.staff_management.scorecard_archive import (
            card_for, closed_period, month_end)
        from apps.staff_management.scorecard_automation.models import ScorecardSignoff

        write = self.stdout.write
        who = options["who"].strip()

        # -- 1. who ------------------------------------------------------
        code = who
        person = ls.resolve_person(code)
        if person is None:
            found = _by_name(who)
            if len(found) == 1:
                code = found[0][0]
                person = ls.resolve_person(code)
            elif found:
                lines = "\n".join(f"      {c:<12} {n}" for c, n in found[:12])
                raise CommandError(
                    f"{who!r} matches {len(found)} people. Run it again with "
                    f"one of these codes:\n{lines}")
            else:
                raise CommandError(f"{who!r} is on no roster as a code or a name.")
        row = ls.roster_row(code)
        pf = str(ls.pf_for(code, row) or "").strip()
        name = person.name or ""
        period = options["month"].strip() or closed_period()
        end = month_end(period)
        year = end.year
        like = (options["like"].strip()
                or (name.split()[-1] if name.split() else code)).lower()

        write("")
        write(f"  {name}  |  code {code}  |  PF {pf or '(none)'}")
        write(f"  role {person.role_code or '(none)'}  |  branch "
              f"{person.branch or '(none)'}  |  roster {person.roster}")
        write(f"  card month {period} (to {end:%d %b %Y}); looking for {like!r}")

        # -- 2. mapping rows ---------------------------------------------
        keys = {k.upper() for k in (code, pf, f"{pf}.0" if pf.isdigit() else "") if k}
        maps = list(AFHSellerMapping.objects.order_by("id").values_list(
            "id", "staff_id", "afh_name", "name", "staff_subsidiary", "org_unit"))
        mine = [m for m in maps if str(m[1] or "").strip().upper() in keys]
        how = "staff_id = sales code or PF"
        if not mine and name:
            agree = [m for m in maps if ls.names_agree(m[3], name)]
            people = {frozenset(ls.name_tokens(m[3])) for m in agree}
            mine = agree if len(people) == 1 else []
            how = "mapping name agrees with the roster name"
        mine_ids = {m[0] for m in mine}
        similar = [m for m in maps if m[0] not in mine_ids
                   and like in str(m[2] or "").lower()]

        write("")
        write("  -- afh_seller_mapping --------------------------------------")
        if mine:
            write(f"  rows the card takes as this person's ({how}):")
        else:
            write(self.style.ERROR(
                "  NO row the card takes as this person's - every application "
                "is lost until one is added (staff_id = sales code or PF)."))
        for m in mine:
            write(f"    id {m[0]:<6} staff_id {_q(m[1]):<10} afh_name {_q(m[2])}  "
                  f"name {_q(m[3])}  subsidiary {_q(m[4])}  org_unit {_q(m[5])}")
        if similar:
            write(f"  other rows whose AFH name contains {like!r} (NOT counted for this person):")
            for m in similar:
                write(f"    id {m[0]:<6} staff_id {_q(m[1]):<10} afh_name {_q(m[2])}  "
                      f"name {_q(m[3])}  org_unit {_q(m[5])}")
        # The CSV upload upserts on staff_id: two rows on one staff_id make
        # it fail for that person, and one row on it is overwritten.
        for sid in sorted({str(m[1] or "").strip() for m in mine}):
            n = sum(1 for m in maps if str(m[1] or "").strip() == sid)
            if n > 1:
                write(self.style.WARNING(
                    f"  staff_id {sid!r} is on {n} rows: the mapping CSV upload "
                    f"upserts on staff_id, so re-uploading this person fails."))
        names = {str(m[2] or "").lower() for m in mine if m[2]}

        # -- 3. applications ---------------------------------------------
        # The same one-row-per-applicant rule as _afh_counted_applications.
        latest = {}
        for app in AffordableHousingApplication.objects.values_list(
                "name", "timestamp", "deposits", "id"):
            key = " ".join(str(app[0] or "").strip().lower().split())
            ts, dep = app[1], app[2]
            rank = (ts is not None, ts.timestamp() if ts else 0.0,
                    dep is not None, float(dep or 0))
            if key not in latest or rank >= latest[key][0]:
                latest[key] = (rank, app[3])
        winners = {v[1] for v in latest.values()}

        apps = list(AffordableHousingApplication.objects
                    .filter(assisted_by__icontains=like)
                    .order_by("timestamp")
                    .values_list("id", "application_id", "timestamp", "name",
                                 "status", "unit_price", "deposits", "assisted_by",
                                 "project_name"))
        write("")
        write(f"  -- applications with {like!r} in 'assisted by' ({len(apps)}) ----")
        for (pk, app_id, ts, applicant, status, price, dep, by, project) in apps:
            reasons = []
            if pk not in winners:
                reasons.append("a later row for the same applicant is the one kept")
            if ts is None or ts.year != year:
                reasons.append(f"not {year}")
            if str(status or "").strip().lower() in ls.AFH_NOT_SUBMITTED:
                reasons.append(f"status {status!r}")
            if str(by or "").lower() not in names:
                reasons.append("'assisted by' matches none of this person's AFH names exactly")
            month_ok = ts is not None and ts.date() <= end
            verdict = ("COUNTED" + ("" if month_ok else f" (after {end:%d %b})")
                       if not reasons else "not counted: " + "; ".join(reasons))
            style = self.style.SUCCESS if not reasons else self.style.WARNING
            write(style(
                f"    {ts:%Y-%m-%d %H:%M}  {app_id}  {applicant}  {project}  "
                f"status {status!r}  price {float(price or 0):,.0f}  "
                f"assisted_by {_q(by)}  -> {verdict}"
                if ts else
                f"    (no date)  {app_id}  {applicant}  assisted_by {_q(by)}  -> {verdict}"))

        # -- 3b. HFCB-Properties project units ---------------------------
        # The other half of the property line: units on the unit feeds,
        # credited on staff_name = the person's name or a mapped spelling
        # (live_scorecard._property_sales_ytd). Charline Audrey's Bongo
        # Gardens plot 95 (Dec 2026) is a project unit, not Boma Yangu.
        from django.db import connection

        spellings = [name] + ls.seller_spellings(code, pf)
        write("")
        write(f"  -- HFCB-Properties project units (credited on staff_name; this "
              f"person's spellings {spellings}) --")
        project = options["project"].strip().lower()
        unit = options["unit"].strip().lower()
        for table in tuple(ls.PROPERTY_UNIT_TABLES) + ("hfdi_weighted_dashboard_sales_data",):
            cols = ls._table_columns(table)
            if not cols:
                write(f"    {table}: not present")
                continue
            when = "sale_month" if "sale_month" in cols else "NULL"
            booked = "booking_date" if "booking_date" in cols else "NULL"
            where, params = [f"LOWER(COALESCE(staff_name, '')) LIKE %s"], [f"%{like}%"]
            if project:
                where = [f"(LOWER(COALESCE(staff_name, '')) LIKE %s OR "
                         f"(LOWER(COALESCE(project_name, '')) LIKE %s"
                         + (" AND LOWER(COALESCE(unit_name, '')) LIKE %s" if unit else "") + "))"]
                params += [f"%{project}%"] + ([f"%{unit}%"] if unit else [])
            with connection.cursor() as cur:
                cur.execute(
                    f"SELECT staff_name, project_name, unit_name, {when}, {booked}, unit_value "
                    f"FROM {table} WHERE {' AND '.join(where)} "
                    f"ORDER BY {when} DESC NULLS LAST LIMIT 40", params)
                rows = cur.fetchall()
            write(f"    {table}: {len(rows)} row(s)")
            for staff, proj, un, sold, book_d, value in rows:
                mine_ = any(" ".join(str(staff or "").split()).upper() == s.upper()
                            for s in spellings)
                verdict = ("THIS PERSON's (counted if sold this year)" if mine_
                           else "under someone else's name - not counted for this person")
                write(f"      {_q(staff)}  {proj}  unit {_q(un)}  sold {sold}  booked {book_d}  "
                      f"value {float(value or 0):,.0f}  -> {verdict}")
        units_, value_, seen, latest_, near = ls._property_sales_ytd(
            name, year, sales_code=code, staff_pf=pf)
        write(f"    card's project-unit count {year}: units {units_}  value {value_ or 0:,.0f}  "
              f"name on a feed {seen}  latest {latest_}  similar spellings {near}")

        # -- 4. the card's own counting ----------------------------------
        write("")
        write("  -- what the card's counting returns -----------------------")
        for label, up_to in ((f"to {end:%d %b %Y}", end), ("to today", None)):
            units, value, known = ls._afh_property_ytd(
                code, name, year, staff_pf=pf, up_to=up_to)
            write(f"    person {label:<16} units {units}  value {value:,.0f}  "
                  f"on the mapping {known}")
        branch = person.branch or ""
        if branch:
            units, value, known = ls._afh_property_ytd(
                code, name, year, branch=branch, up_to=end)
            write(f"    branch {branch!r} to {end:%d %b %Y}: units {units}  "
                  f"value {value:,.0f}  (rows with org_unit = branch, HFC staff)")
            for m in mine:
                if ls._afh_branch_key(m[5]) != ls._afh_branch_key(branch):
                    write(self.style.WARNING(
                        f"    row id {m[0]} has org_unit {m[5]!r}, not {branch!r}: "
                        f"it does not count for the branch."))
                elif str(m[4] or "").strip().upper() not in ls.AFH_BANK_SUBSIDIARY:
                    write(self.style.WARNING(
                        f"    row id {m[0]} has subsidiary {m[4]!r}: the branch "
                        f"counts only {sorted(ls.AFH_BANK_SUBSIDIARY)}."))

        # -- 5. the cards ------------------------------------------------
        write("")
        write("  -- property lines on the cards ----------------------------")
        signoff = ScorecardSignoff.objects.filter(sales_code=code, period=period).first()
        if signoff is not None and signoff.signed_at:
            write(self.style.WARNING(
                f"    {period} card SIGNED {signoff.signed_at:%d %b %Y}: the "
                f"signed copy is kept and does not change."))
        for label, get in ((period, lambda: card_for(code, period)[0]),
                           ("live today", lambda: ls.build_card(code))):
            try:
                card = get()
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                write(self.style.ERROR(f"    {label}: card failed - {type(exc).__name__}: {exc}"))
                continue
            if not card.get("has_card"):
                write(f"    {label}: no card - {card.get('reason')}: {card.get('detail')}")
                continue
            shown = 0
            for p in card.get("perspectives") or []:
                for line in p.get("lines") or []:
                    text = " ".join(str(line.get(k) or "") for k in
                                    ("kpi_code", "kpi_name", "measure_of_success")).lower()
                    if not any(w in text for w in ("propert", "plot", "afh", "ahb", "housing")):
                        continue
                    shown += 1
                    write(f"    {label}: {line.get('kpi_name')!r}  actual "
                          f"{line.get('ytd_actual')}  target {line.get('ytd_target')}  "
                          f"| {line.get('as_at') or ''} "
                          f"{line.get('pending_label') or ''} {line.get('diagnostic') or ''}".rstrip())
            if not shown:
                write(f"    {label}: the card has NO property line "
                      f"(book: {card.get('book') or card.get('source') or '?'})")
        write("")
