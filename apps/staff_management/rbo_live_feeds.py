"""Live figures for the Retail Back Office workbook's individual lines.

The workbook's "individual" lines read its actuals template (2026_Actual_
Template_Retail_Back_office.xlsx) by name, one sheet per line (column K). That
template is not loaded anywhere; these readers give the same figure from the
sources the platform already reads for the other cards:

* ``training_hrs`` - HR's training return, year to date, by PF
  (live_scorecard ``training_hours``);
* ``leave_management`` - Aruti's leave balance report, the share cleared
  (``leave_cleared``);
* ``VIC_life`` / ``VIC_non_life`` - VIC (Britam) policies with paid premiums,
  counted, by sales code (``vic_life_count`` / ``vic_non_life_count``) - the
  card's target is policies (2 a year), not premiums;
* ``HFDI_Volume`` / ``HFDI_Value`` - HFDI and affordable-housing property sold,
  units and value (``property_units`` / ``property_value``);
* ``Commercial_Contactability`` (Portfolio Engagement) - the CX survey's
  contactability averaged over the Commercial Banking RMs
  (``cx:commercial_average``, cx_metrics.commercial_average);
* ``Commercial_Accounts`` - accounts opened, year to date (``new_accounts``);
* ``Commercial_CRM`` - the CX team's CRM logs return, the person's running
  total (cx_returns);
* the credit analysts' lines - ``TOTAL_TAT``, ``RTS`` and the turnaround per
  product category (``UBL``, ``SME_below_20M``, ``SME_above_20M``, ``UPL``,
  ``SP``, ``TRADE``, ``IPF``, ``ASSET_FINANCE``) - the iApply loan TAT report
  (loan_tat_iapply_automation.py) read by the user who acted:
  its ``tat_vol_rts_role_view`` is, per ActionUserName and month, the mean of
  the non-zero step times and the count of returned actions (DecisionType
  containing "return"). The categories are the desk's own mapping
  (2026_loan_tat_mapping.xlsx, column I), SME split at an approved amount of
  KES 20,000,000.

None of these is taken on trust. :func:`prove` reads each against the desk's
own figures for the month the workbook was last run (the cached cells, see
workbook_cards.rbo_desk_actuals) and keeps, per line, how many people it gave
the desk's figure for. A line whose reader gave the desk's figure for every
person with one (:data:`PASS_SHARE`) is LIVE: from the next month it replaces
the desk's figure. A line not proven yet does not replace a desk figure; it
fills only a person the desk has no figure for, and says how far it matched.
"""
from __future__ import annotations

import datetime
import logging
import re

log = logging.getLogger(__name__)

STORE_KIND = "rbo_live_feeds"
PASS_SHARE = 0.9
#: At least this many people whose desk figure is not 0 must match: a reader
#: that agrees only on noughts has proven nothing.
MIN_EVIDENCE = 2
TOLERANCE = 0.01
RELATIVE = 0.005

ENGINE_KEYS = {
    "training_hrs": "training_hours",
    "leave_management": "leave_cleared",
    "VIC_life": "vic_life_count",
    "VIC_non_life": "vic_non_life_count",
    "HFDI_Volume": "property_units",
    "HFDI_Value": "property_value",
    "Commercial_Contactability": "cx_contactability",
    "Commercial_Accounts": "new_accounts",
}
CRM_FEEDS = {"Commercial_CRM"}

#: 2026_loan_tat_mapping.xlsx, ProductCategory -> credit_analyst_mapping,
#: verbatim (Sheet1 D:I).
PRODUCT_CATEGORY = {
    "AF": "Asset Finance loans", "AP": "Asset Finance loans",
    "BD": "Unsecured Business Loans", "BL": "sme", "CD": "sme", "CF": "trade",
    "CL": "Unsecured Business Loans", "DE": "sme", "HL": "Secured Personal",
    "IP": "ipf", "LC": "trade", "LG": "trade", "LL": "Asset Finance loans",
    "ML": "Secured Personal", "PL": "Secured Personal",
    "PU": "Unsecured Personal Loan", "RI": "Unsecured Personal Loan",
    "SA": "Unsecured Personal Loan", "SP": "sme",
}
SME_SPLIT = 20_000_000
#: The card's template sheet -> the analyst category it reads.
CATEGORY_FEEDS = {
    "UBL": "Unsecured Business Loans",
    "SME_below_20M": "sme<20m", "SME_above_20M": "sme>=20m",
    "UPL": "Unsecured Personal Loan", "SP": "Secured Personal",
    "TRADE": "trade", "IPF": "ipf", "ASSET_FINANCE": "Asset Finance loans",
}
IAPPLY_FEEDS = {"TOTAL_TAT", "RTS"} | set(CATEGORY_FEEDS)

# ── Which reader each template sheet uses: a SETTING, not code ─────────────
# The card names its template sheet in column K. These are the readers there
# are, and the default sheet -> reader; an administrator maps a new or renamed
# sheet to a reader with ``manage.py rbo_feed_source`` (asked 26 Nov 2026: "no
# code changes when KPIs change"). A sheet no reader is mapped to keeps the
# desk's own figure.
SOURCES_KIND = "rbo_feed_sources"
READERS = {
    **{f"engine:{key}": f"the platform's {key.replace('_', ' ')} reader"
       for key in sorted(set(ENGINE_KEYS.values()))},
    "cx_crm": "the CX team's CRM logs return, the person's running total",
    "cx:commercial_average": "the CX survey's contactability, averaged over the "
                             "Commercial Banking RMs (staff unit)",
    "iapply:total": "iApply loan TAT report by the analyst's sign-in: turnaround / actions",
    "iapply:returns": "iApply loan TAT report by the analyst's sign-in: returned actions",
    "iapply:category:<category>": "the same, for one analyst category of the TAT mapping",
}
DEFAULT_SOURCES = {
    **{sheet: f"engine:{key}" for sheet, key in ENGINE_KEYS.items()},
    **{sheet: "cx_crm" for sheet in CRM_FEEDS},
    # Portfolio Engagement: the commercial RMs' average, not the person's own
    # survey row (asked 11 Dec 2026). engine:cx_contactability stays a reader
    # an administrator can map back with rbo_feed_source.
    "Commercial_Contactability": "cx:commercial_average",
    "TOTAL_TAT": "iapply:total", "RTS": "iapply:returns",
    **{sheet: f"iapply:category:{cat}" for sheet, cat in CATEGORY_FEEDS.items()},
}


def sources():
    """{template sheet: reader} - the defaults with the administrator's own
    mappings over them (a mapping to "" removes a sheet)."""
    from .workbook_cards import saved

    try:
        mine = saved(SOURCES_KIND) or {}
    except Exception:  # noqa: BLE001 - before the table exists
        mine = {}
    out = dict(DEFAULT_SOURCES)
    for sheet, reader in mine.items():
        if reader:
            out[sheet] = reader
        else:
            out.pop(sheet, None)
    return out


def reader_of(feed):
    return sources().get(feed)


def valid_reader(reader):
    reader = str(reader or "")
    return (reader in READERS or reader.startswith("iapply:category:")
            and len(reader) > len("iapply:category:"))


def is_iapply(feed):
    return str(reader_of(feed) or "").startswith("iapply:")


def definitions_for(feed):
    reader = str(reader_of(feed) or "")
    if reader == "iapply:returns":
        return IAPPLY_DEFINITIONS
    if reader.startswith("iapply:"):
        return tuple(f"{d}/{m}" for d in IAPPLY_DEFINITIONS for m in MEASURES)
    return (None,)


# ── The desk's product -> analyst category mapping: an UPLOAD, not code ────
MAPPING_KIND = "rbo_tat_mapping"


def tat_mapping():
    """{"categories": {product code: category}, "split": {"category": c,
    "at": amount}} - the uploaded 2026_loan_tat_mapping.xlsx, else the copy
    of it the platform shipped with."""
    from .workbook_cards import saved

    try:
        found = saved(MAPPING_KIND)
    except Exception:  # noqa: BLE001
        found = None
    if found and found.get("categories"):
        return found
    return {"categories": dict(PRODUCT_CATEGORY),
            "split": {"category": "sme", "at": SME_SPLIT}}


def read_tat_mapping(data):
    """The loan TAT mapping workbook → tat_mapping()'s shape, or None when the
    file is not one. Its sheet has a ProductCategory column and a
    credit_analyst_mapping column; the split is the "<20m" / ">=20m" pair."""
    import io

    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        return None
    try:
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            head = next(((i, r) for i, r in enumerate(rows)
                         if "ProductCategory" in [str(v or "").strip() for v in r]
                         and "credit_analyst_mapping" in [str(v or "").strip() for v in r]),
                        None)
            if head is None:
                continue
            i, r = head
            labels = [str(v or "").strip() for v in r]
            pc, cat = labels.index("ProductCategory"), labels.index("credit_analyst_mapping")
            categories = {}
            for row in rows[i + 1:]:
                code = str(row[pc] or "").strip().upper() if pc < len(row) else ""
                name = str(row[cat] or "").strip() if cat < len(row) else ""
                if code and name:
                    categories[code] = name
            # The split: the category whose rows read "<20m" and ">=20m".
            split = {"category": "sme", "at": SME_SPLIT}
            for row in rows:
                for j, v in enumerate(row):
                    m = re.match(r"^\s*>=\s*(\d+(?:\.\d+)?)\s*m\s*$", str(v or ""), re.I)
                    if m:
                        split["at"] = float(m.group(1)) * 1_000_000
                        # The nearest cell to its left naming a category (the
                        # row also carries a product's own columns further left).
                        names = {c.lower(): c for c in categories.values()}
                        for x in reversed(row[:j]):
                            if str(x or "").strip().lower() in names:
                                split["category"] = names[str(x).strip().lower()]
                                break
            return {"categories": categories, "split": split} if categories else None
        return None
    finally:
        wb.close()
#: How a line's figure can be taken off a month of actions; the proof keeps
#: whichever gives the desk's figures.
#: "<span>/<rows>": the month's own figure or the year to date; every row
#: under the name or only the person's own actions.
IAPPLY_DEFINITIONS = ("month/own", "month/all", "year/own", "year/all")
#: What a TAT line's figure is: the report's turnaround in days ("tat", its
#: _tat), or a count - the actions (its _vol) or the applications. The desk's
#: September sheets hold 38 for Mwanzi Musyoka against 1.31 days of his own
#: steps, and 10 Asset Finance / 0 elsewhere for Brenda Akumu: counts are
#: tried beside days, and the proof keeps whichever gives the desk's figures.
MEASURES = ("tat", "actions", "apps")
DEFINITIONS = {"RTS": IAPPLY_DEFINITIONS}
for _feed in ("TOTAL_TAT", *CATEGORY_FEEDS):
    DEFINITIONS[_feed] = tuple(f"{d}/{m}" for d in IAPPLY_DEFINITIONS for m in MEASURES)


def handles(feed):
    return valid_reader(reader_of(feed))


def _month_end(year, month):
    nxt = datetime.date(year + (month == 12), month % 12 + 1, 1)
    return nxt - datetime.timedelta(days=1)


# ── iApply, by the user who acted ─────────────────────────────────────────

def _columns():
    from . import loan_tat_seller as lts

    extra = ["ActionUserName", "DecisionType", "ProductCategory", "ApprovedAmount"]
    return list(lts.COLUMNS) + [c for c in extra if c not in lts.COLUMNS]


def _split_names(split):
    at = f"{split['at'] / 1_000_000:g}m"
    return f"{split['category']}<{at}", f"{split['category']}>={at}"


def _category(product, approved, mapping=None):
    mapping = mapping or tat_mapping()
    code = str(product or "").strip().upper()
    category = mapping["categories"].get(code)
    split = mapping["split"]
    if category and category.lower() == str(split["category"]).lower():
        try:
            amount = float(str(approved).replace(",", ""))
        except (TypeError, ValueError):
            return None
        below, above = _split_names(split)
        return above if amount >= split["at"] else below
    return category


def user_month(rows, year, month):
    """The report's role view for one month → {ACTION USER NAME (upper):
    {"tat": days, "rts": count, "actions": count, "by_category": {category:
    days}}}."""
    from . import loan_tat_seller as lts

    cols = _columns()
    month_rows = lts._month_steps(rows, year, month, columns=cols)
    if month_rows is None or month_rows.empty:
        return {}
    mapping = tat_mapping()
    month_rows = month_rows.assign(
        category=[_category(p, a, mapping) for p, a in zip(month_rows["ProductCategory"],
                                                   month_rows["ApprovedAmount"])],
        returned=month_rows["DecisionType"].str.lower().str.contains("return", na=False))
    def figures(group):
        # tat: the report's _tat (mean of the non-zero step times); actions:
        # its _vol (rows counted); apps: distinct applications.
        entry = {"tat": lts._mean_non_zero(group["TAT"]),
                 "rts": int(group["returned"].sum()),
                 "actions": int(len(group)),
                 "apps": int(group["ApplicationId"].nunique()),
                 "by_category": {}, "by_category_actions": {}, "by_category_apps": {}}
        for category, part in group.groupby("category", sort=True):
            if category:
                entry["by_category"][category] = lts._mean_non_zero(part["TAT"])
                entry["by_category_actions"][category] = int(len(part))
                entry["by_category_apps"][category] = int(part["ApplicationId"].nunique())
        return entry

    out = {}
    for name, group in month_rows.groupby("ActionUserName", sort=True):
        key = " ".join(str(name).split()).upper()
        if not key or key in ("NONE", "NAN"):
            continue
        # "all": every row under the name, as the report's sheet sums them;
        # "own": only the actions the person took, without the rows the
        # report generates for an application's current status.
        out[key] = {"all": figures(group), "own": figures(group[~group["generated"]])}
    return out


def iapply_users(year, month, timeout_ms=180_000, wait=False):
    """:func:`user_month`, read once and kept (feed_cache) → dict, or None
    while it is being read in the background. ``wait`` reads it now."""
    from . import loan_tat_seller as lts
    from .feed_cache import cached

    def compute():
        cols = _columns()
        return user_month(lts._rows(year, month, timeout_ms, columns=cols), year, month)

    # v2: per-category action and application counts were added; months kept
    # before them have none, and every count read 0 off them (proof, 26 Nov).
    # The mapping in force is part of the key: uploading a new one re-reads.
    import hashlib
    import json

    stamp = hashlib.sha1(json.dumps(tat_mapping(), sort_keys=True).encode()).hexdigest()[:8]
    key = f"rbo_iapply_users_v2:{stamp}:{year}-{month:02d}"
    if wait:
        # Read now AND keep it, so the cards have it too: the proof used to
        # read every month and keep none, and the cards said "being read".
        from .feed_cache import waiting

        with waiting():
            return cached(key, compute)
    return cached(key, compute)


#: Logins an administrator has confirmed: {SALES CODE: LOGIN}
#: (manage.py rbo_iapply_login). They win over the guess.
LOGINS_KIND = "rbo_iapply_logins"


def confirmed_logins():
    from .workbook_cards import saved

    try:
        return saved(LOGINS_KIND) or {}
    except Exception:  # noqa: BLE001
        return {}


def login_for(code, name, users):
    """The person's iApply sign-in → (login, how), or (None, why).

    iApply's ActionUserName and ActionUser both hold the SIGN-IN, not the
    name (server output 25 Nov 2026: 'ALIDEDE', 'ECHEGE'): matching the name
    "Aileen Lided" against them found nobody. A confirmed login wins; else
    one name's initial plus another name whole (bo_live_feeds._login_guesses:
    EGITITI, JKURIA), exactly or with the sign-in carrying up to two more
    letters than the List's spelling (ALIDEDE for Lided) - and only when ONE
    sign-in fits, so nobody's figures land on somebody else."""
    from .bo_live_feeds import _login_guesses

    logins = set(users or {})
    fixed = confirmed_logins().get(str(code or "").strip().upper())
    if fixed:
        return fixed.upper(), "confirmed"
    guesses = _login_guesses(name)
    # Two letters of the first name (server, 25 Nov 2026: Mwanzi Musyoka is
    # MWMUSYOKA).
    parts = re.findall(r"[A-Z]+", str(name or "").upper())
    if len(parts) >= 2 and len(parts[0]) >= 2:
        guesses = guesses | {parts[0][:2] + parts[-1]}
    for kind, fits in (
            ("initial and name", lambda u, g: u == g),
            # iApply spelling the surname longer: ALIDEDE for Aileen Lided.
            ("initial and name, spelt longer in iApply",
             lambda u, g: len(g) >= 5 and u.startswith(g) and 0 < len(u) - len(g) <= 2),
            # One letter different, same length: HKILONZO for Henry Kilonzi.
            ("initial and name, one letter different in iApply",
             lambda u, g: len(g) >= 6 and len(u) == len(g) and u[0] == g[0]
             and sum(a != b for a, b in zip(u, g)) == 1)):
        hits = {u for u in logins for g in guesses if fits(u, g)}
        if len(hits) == 1:
            return next(iter(hits)), kind
        if len(hits) > 1:
            return None, f"more than one iApply sign-in fits {name}: {', '.join(sorted(hits))}"
    return None, (f"no iApply sign-in fits {name} (tried {', '.join(sorted(guesses))}); "
                  f"an administrator can set it with rbo_iapply_login")


def _user_entry(users, name, code=None):
    login, _how = login_for(code, name, users)
    return (users or {}).get(login) if login else None


def iapply_value(feed, name, year, month, definition="month/own", wait=False, code=None):
    """(value, label, why): the analyst's figure for ``feed`` under one of
    :data:`IAPPLY_DEFINITIONS`. A year-to-date turnaround is the mean of the
    months' figures. Somebody whose iApply sign-in cannot be told has no
    figure - not 0 returns, which the card's =IF(H<=G,1,0) scores in full."""
    span_kind, which, measure = ((definition or "month/own") + "//").split("/")[:3]
    which = which or "own"
    measure = measure if measure in MEASURES else "tat"
    reader = str(reader_of(feed) or "")
    if reader == "iapply:returns":
        kind = "returns"
    elif reader == "iapply:total":
        kind = "total"
    elif reader.startswith("iapply:category:"):
        kind = reader[len("iapply:category:"):]      # the analyst category
    else:
        return None, "", f"{feed} is not mapped to an iApply reader"
    months = [month] if span_kind == "month" else list(range(1, month + 1))
    by_month = {}
    for m in months:
        users = iapply_users(year, m, wait=wait)
        if users is None:
            return None, "", (f"the iApply loan TAT report for "
                              f"{datetime.date(year, m, 1):%B %Y} is being read")
        by_month[m] = users
    # The sign-in, over every month read: a quiet month still has one.
    every = {}
    for m in range(1, month + 1):
        got = by_month.get(m)
        if got is None:
            got = iapply_users(year, m, wait=wait)   # kept; None while being read
        every.update({k: True for k in (got or {})})
    login, how = login_for(code, name, every)
    if login is None:
        return None, "", how
    values = []
    for m in months:
        entry = (by_month[m].get(login) or {}).get(which)
        if entry is None:
            continue
        if kind == "returns":
            values.append(entry["rts"])
        elif kind == "total":
            if measure == "tat":
                if entry["tat"]:
                    values.append(entry["tat"])
            else:
                if measure not in entry:
                    return None, "", f"the iApply month kept has no {measure} count"
                values.append(entry[measure])
        else:
            category = kind
            if measure == "tat":
                v = entry["by_category"].get(category)
                if v:
                    values.append(v)
            else:
                # Absent is not 0: a month kept before these counts existed
                # read 0 for every category and "matched" the desk's noughts.
                counts = entry.get(f"by_category_{measure}")
                if counts is None:
                    return None, "", f"the iApply month kept has no per-category {measure} count"
                values.append(counts.get(category, 0))
    span = (f"{datetime.date(year, month, 1):%B %Y}" if span_kind == "month"
            else f"year to {datetime.date(year, month, 1):%b %Y}")
    what = {"tat": "", "actions": ", actions counted", "apps": ", applications counted"}[measure]
    label = f"iApply loan TAT report, sign-in {login}{what}, {span}"
    if kind == "returns" or measure != "tat":
        # A count: a quiet month is a real 0, and a year's is the sum.
        return float(sum(values)), label, ""
    if not values:
        # No action of theirs in the period: no turnaround to score - not 0
        # days, which the card's =IF(H<=G,1,...) would score in full.
        return None, "", (f"no iApply action by {login} ({name}) in {span} on the loan "
                          f"TAT report, so there is no turnaround to score")
    return float(sum(values) / len(values)), label, ""


# ── The engine's own readers ───────────────────────────────────────────────

def engine_value(feed, holder, as_at):
    """(value, label, why) off live_scorecard.live_actuals."""
    from .live_scorecard import live_actuals

    key = str(reader_of(feed) or "").split(":", 1)[1]
    got = live_actuals(holder.sales_code, staff_name=holder.name,
                       staff_pf=holder.pf, branch=str(holder.branch or ""),
                       wanted={key}, as_at=as_at).get(key) or {}
    if got.get("value") is None:
        return None, "", got.get("problem") or "no figure"
    return float(got["value"]), got.get("as_at_label") or "", ""


def crm_value(holder, year, month):
    from . import cx_returns

    value = cx_returns.running_total(cx_returns.CRM, year, month,
                                     names=(holder.name,), branches=(holder.branch,))
    if value is None:
        return None, "", "no row for this name on the CX team's CRM logs return"
    return float(value), "the CX team's CRM logs return, year to date", ""


def commercial_contactability(as_at):
    """(value, label, why) - the Commercial Banking RMs' mean contactability
    on the CX survey that had closed by ``as_at``."""
    from . import cx_metrics

    period = cx_metrics.latest_period(as_at=as_at)
    if not period:
        return None, "", (f"CX have loaded no survey period that had closed by "
                          f"{as_at:%b %Y}")
    mean, used, unit = cx_metrics.commercial_average(period)
    if mean is None:
        why = ("nobody's staff unit is Commercial Banking, so there are no "
               "commercial RMs to average" if not unit else
               f"the CX survey for {period} has a contactability figure for none "
               f"of the {unit} Commercial Banking RMs")
        return None, "", why
    return (float(mean),
            f"CX survey {period}, average of {used} of {unit} Commercial Banking RMs",
            "")


# ── Team lines the desk types on the card ─────────────────────────────────
# The commercial cards carry group figures typed by the desk with no template
# sheet behind them. The ones a warehouse reader gives, keyed by the card's
# own measure text (folded). Asked 11 Dec 2026: "this is on drawdowns for the
# segment commercial".
TEAM_LINES = {
    "commercial loans '000 disbusements": "commercial_drawdowns",
}


def _fold_measure(text):
    return " ".join(str(text or "").lower().split())


def team_line(measure):
    """The reader for a typed team line, or None."""
    return TEAM_LINES.get(_fold_measure(measure))


def commercial_drawdowns(year, month, timeout_ms=120_000):
    """(value, label, why) - net drawdowns of the commercial segment, 1
    January to ``month``'s end. ``drawdown_daily`` on the branch cards'
    proven disbursement rules (bb_live_feeds._drawdowns: net drawdown, staff
    products and GLK1744 out), the segment as core.segments spells COMMERCIAL
    (LARGE ENTERPRISES)."""
    from core.segments import segment_synonyms

    from .bb_live_feeds import _rows

    segments = sorted(segment_synonyms("COMMERCIAL"))
    up_to = _month_end(year, month) + datetime.timedelta(days=1)
    rows = _rows("""
        SELECT COALESCE(SUM(COALESCE(net_drawdown, 0)), 0), COUNT(*),
               MAX(drawdown_dt)
        FROM drawdown_daily
        WHERE drawdown_dt >= %s AND drawdown_dt < %s
          AND UPPER(BTRIM(COALESCE(customer_segment, ''))) = ANY(%s)
          AND COALESCE(product_desc, '') NOT ILIKE '%%STAFF%%'
          AND COALESCE(salesperson, '') NOT ILIKE '%%GLK1744%%'""",
                 [datetime.date(year, 1, 1), up_to, segments], timeout_ms)
    total, count, latest = rows[0] if rows else (0, 0, None)
    if not count:
        return None, "", (f"drawdown_daily has no commercial-segment drawdown "
                          f"between 1 Jan and {up_to - datetime.timedelta(days=1):%d %b %Y}")
    return (float(total),
            f"commercial segment net drawdowns, year to date, {count} drawdowns "
            f"to {latest:%d %b %Y} (drawdown report)", "")


TEAM_READERS = {"commercial_drawdowns": commercial_drawdowns}


def team_value(measure, year, month):
    reader = team_line(measure)
    if reader is None:
        return None, "", "no reader for this line"
    return TEAM_READERS[reader](year, month)


def value(feed, holder, year, month, definition=None, wait=False):
    """(value, label, why) - the line's figure for ``month``."""
    reader = str(reader_of(feed) or "")
    if reader.startswith("engine:"):
        return engine_value(feed, holder, _month_end(year, month))
    if reader == "cx:commercial_average":
        return commercial_contactability(_month_end(year, month))
    if reader == "cx_crm":
        return crm_value(holder, year, month)
    if reader.startswith("iapply:"):
        definition = definition or (proven().get(feed) or {}).get("definition") or "month/own"
        return iapply_value(feed, holder.name, year, month, definition, wait=wait,
                            code=holder.sales_code)
    return None, "", "no reader for this line"


# ── The proof ─────────────────────────────────────────────────────────────

def proven():
    """{feed: {"live", "matched", "people", "definition", "month"}}."""
    from .workbook_cards import saved

    try:
        return saved(STORE_KIND) or {}
    except Exception:  # noqa: BLE001 - before the table exists
        return {}


def _close(desk, got):
    if got is None or desk is None:
        return False
    return abs(desk - got) <= max(TOLERANCE, abs(desk) * RELATIVE)


def prove(year=None, out=print):
    """Read every line against the desk's own figures for the month the
    workbook was last run → the stored result. Run on the server
    (``manage.py prove_rbo_feeds``): it reads the warehouse."""
    from . import workbook_cards as wc

    spec = wc.SPECS[wc.RETAIL_BO]
    year = year or datetime.date.today().year
    book, actuals = wc.saved(spec.files[0], year), wc.saved(spec.files[1], year)
    if book is None or actuals is None:
        raise RuntimeError("Load the retail back office scorecards workbook first.")
    month = wc.rbo_run_month(book)
    people = {h.name.strip().lower(): h for h in wc.holders(book, keep_off=True)}
    result = {}
    for feed, rows in sorted(actuals.items()):
        if not handles(feed):
            out(f"{feed}: no reader - stays on the desk's figure")
            continue
        desk = []
        for row in rows[1:]:
            v = row[6 + month - 1] if len(row) > 6 + month - 1 else None
            holder = people.get(str(row[2] or "").strip().lower())
            if holder is not None and isinstance(v, (int, float)):
                desk.append((holder, float(v)))
        if not desk:
            continue
        best = None
        for definition in definitions_for(feed):
            got = []
            for holder, d in desk:
                try:
                    v, _label, why = value(feed, holder, year, month, definition, wait=True)
                except Exception as exc:  # noqa: BLE001 - say it, try the next
                    v, why = None, f"{type(exc).__name__}: {exc}"
                # No action at all is the desk's 0 on a TAT line.
                if v is None and is_iapply(feed) and "no iApply action" in why:
                    v = 0.0
                got.append((holder, d, v, why))
            matched = sum(1 for _h, d, v, _w in got if _close(d, v))
            # Matches on a desk figure that is not 0: agreeing on nought
            # proves nothing (the desk had 0 property and VIC for nearly
            # everybody, and 13 of 13 "matched" with nothing read).
            evidence = sum(1 for _h, d, v, _w in got if d and _close(d, v))
            if best is None or (evidence, matched) > (best[0], best[1]):
                best = (evidence, matched, definition, got)
        evidence, matched, definition, got = best
        share = matched / len(got)
        live = share >= PASS_SHARE and evidence >= MIN_EVIDENCE
        result[feed] = {"live": live, "matched": matched, "evidence": evidence,
                        "people": len(got), "definition": definition,
                        "month": f"{year}-{month:02d}"}
        out(f"{feed}: {matched} of {len(got)} people give the desk's figure, "
            f"{evidence} of them a figure other than 0"
            f"{f' ({definition})' if definition else ''} - "
            f"{'PROVEN' if live else 'read live, not proven'}")
        for holder, d, v, why in got:
            out(f"    {holder.sales_code:<9} desk {d:>14,.2f}  read "
                f"{('-' if v is None else f'{v:,.2f}'):>14}  "
                f"{'same' if _close(d, v) else why or 'different'}")
    wc.save_file(STORE_KIND, result, loaded_by="prove_rbo_feeds")
    # Every month up to now read and kept, so no card waits on one.
    today = datetime.date.today()
    last = today.month if year == today.year else 12
    for m in range(1, last + 1):
        try:
            iapply_users(year, m, wait=True)
            out(f"iApply {year}-{m:02d}: read and kept")
        except Exception as exc:  # noqa: BLE001 - said, the run goes on
            out(f"iApply {year}-{m:02d}: FAILED {type(exc).__name__}: {exc}")
    return result
