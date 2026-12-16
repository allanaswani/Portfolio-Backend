"""What employee_table actually contains, and why the Staff & HR tiles disagree.

    manage.py staff_audit

The slide showed 913 total staff and 527 people with under a year of service,
while reporting 204 new hires in the same year. Those cannot all be true. This
prints the counts each tile is built from, side by side, so the disagreement is
a number rather than an argument.

It writes nothing.
"""
from django.core.management.base import BaseCommand
from django.db import connection

from apps.gceo_dashboard.staff_scope import (
    CURRENT_STAFF_SQL, PERSON_KEY_SQL, SERVICE_YEARS_SQL, current_staff_sql,
)


class Command(BaseCommand):
    help = "Reconcile the Staff & HR tiles against employee_table."

    def handle(self, *a, **o):
        w = self.stdout.write
        # HR's rule, as All Employees and the slide use it (exit markers if
        # HR's rule cannot be read).
        current = current_staff_sql()
        with connection.cursor() as cur:
            def one(sql):
                cur.execute(sql)
                return cur.fetchone()[0]

            w("")
            w("employee_table")
            w("=" * 62)
            rows   = one("SELECT count(*) FROM employee_table")
            ids    = one("SELECT count(DISTINCT staff_id) FROM employee_table")
            no_id  = one("SELECT count(*) FROM employee_table "
                         "WHERE staff_id IS NULL OR BTRIM(staff_id::text) = ''")
            people = one(f"SELECT count(DISTINCT {PERSON_KEY_SQL}) FROM employee_table")
            w(f"  rows                         {rows:>8}")
            w(f"  distinct staff_id            {ids:>8}"
              "   <- all a DISTINCT staff_id count can see")
            w(f"  rows with NO staff_id        {no_id:>8}"
              + ("   <- SILENTLY DROPPED by that count" if no_id else ""))
            w(f"  people (staff_id, else row)  {people:>8}"
              "   <- what the tiles count now")
            dupes = rows - no_id - ids
            if dupes > 0:
                w(f"  duplicate staff_id rows      {dupes:>8}")

            w("")
            w("How each definition of 'current staff' counts")
            w("-" * 62)
            defs = [
                ("exit = 0, distinct        (old Total Staff tile)",
                 "SELECT count(DISTINCT staff_id) FROM employee_table WHERE exit = 0"),
                ("exit <> 1, rows           (old Department/Grade charts)",
                 "SELECT count(id) FROM employee_table WHERE exit IS DISTINCT FROM 1"),
                ("exit = 0, rows            (old Years of service)",
                 "SELECT count(*) FROM employee_table WHERE exit = 0"),
                ("both markers, DISTINCT staff_id  (my first fix, still short)",
                 f"SELECT count(DISTINCT staff_id) FROM employee_table WHERE {CURRENT_STAFF_SQL}"),
                ("both markers, people             (until 16 Dec 2026)",
                 f"SELECT count(DISTINCT {PERSON_KEY_SQL}) FROM employee_table "
                 f"WHERE {CURRENT_STAFF_SQL}"),
                ("HR's rule, rows                  (All Employees' Active)",
                 f"SELECT count(*) FROM employee_table WHERE {current}"),
                ("HR's rule, people                (what the slide uses now)",
                 f"SELECT count(DISTINCT {PERSON_KEY_SQL}) FROM employee_table "
                 f"WHERE {current}"),
            ]
            for label, sql in defs:
                w(f"  {label:<52}{one(sql):>8}")

            w("")
            w("Why they differ")
            w("-" * 62)
            checks = [
                ("exit IS NULL",
                 "SELECT count(*) FROM employee_table WHERE exit IS NULL"),
                ("left per staff_exit_date but exit is not 1",
                 "SELECT count(*) FROM employee_table "
                 "WHERE staff_exit_date IS NOT NULL AND exit IS DISTINCT FROM 1"),
                ("exit = 1 but no staff_exit_date",
                 "SELECT count(*) FROM employee_table "
                 "WHERE exit = 1 AND staff_exit_date IS NULL"),
            ]
            for label, sql in checks:
                w(f"  {label:<52}{one(sql):>8}")

            w("")
            w("Service years — the 527 that does not agree with 204 new hires")
            w("-" * 62)
            cur.execute(f"""
                SELECT
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE service_years IS NULL),
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE service_years = 0),
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE service_years > 0 AND service_years < 1),
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE date_of_employment IS NULL),
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE new = 1),
                    count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text)) FILTER (WHERE new = 1
                        AND date_trunc('year', date_of_employment) = date_trunc('year', now()))
                FROM employee_table
                WHERE {current}
            """)
            sy_null, sy_zero, sy_frac, doe_null, new_any, new_year = cur.fetchone()
            w(f"  service_years IS NULL                       {sy_null:>8}")
            w(f"  service_years = 0                           {sy_zero:>8}"
              "   <- these land in '< 1 yr'")
            w(f"  service_years between 0 and 1               {sy_frac:>8}")
            w(f"  date_of_employment IS NULL                  {doe_null:>8}"
              "   <- cannot have a real service length")
            w(f"  flagged new = 1 (any year)                  {new_any:>8}")
            w(f"  flagged new = 1 AND employed this year      {new_year:>8}"
              "   <- the New Hires tile")

            w("")
            w("Length of service — stored column vs the employment date")
            w("-" * 62)
            cur.execute(f"""
                WITH staff AS (
                    SELECT service_years AS stored,
                           {SERVICE_YEARS_SQL} AS computed,
                           {PERSON_KEY_SQL} AS person
                    FROM employee_table
                    WHERE {current}
                ),
                banded AS (
                    SELECT person,
                           CASE WHEN stored IS NULL THEN 'Unknown'
                                WHEN stored < 1  THEN '< 1 yr'
                                WHEN stored < 2  THEN '1 - 2 yr'
                                WHEN stored < 5  THEN '2 - 5 yr'
                                WHEN stored < 8  THEN '5 - 8 yr'
                                WHEN stored < 10 THEN '8 - 10 yr'
                                WHEN stored < 15 THEN '10 - 15 yr'
                                ELSE '> 15 yr' END AS was,
                           CASE WHEN computed IS NULL THEN 'Unknown'
                                WHEN computed < 1  THEN '< 1 yr'
                                WHEN computed < 2  THEN '1 - 2 yr'
                                WHEN computed < 5  THEN '2 - 5 yr'
                                WHEN computed < 8  THEN '5 - 8 yr'
                                WHEN computed < 10 THEN '8 - 10 yr'
                                WHEN computed < 15 THEN '10 - 15 yr'
                                ELSE '> 15 yr' END AS now_
                    FROM staff
                ),
                bands(label, ord) AS (VALUES
                    ('< 1 yr',1),('1 - 2 yr',2),('2 - 5 yr',3),('5 - 8 yr',4),
                    ('8 - 10 yr',5),('10 - 15 yr',6),('> 15 yr',7),('Unknown',8))
                SELECT b.label,
                       count(DISTINCT person) FILTER (WHERE was  = b.label),
                       count(DISTINCT person) FILTER (WHERE now_ = b.label)
                FROM bands b LEFT JOIN banded ON TRUE
                GROUP BY b.label, b.ord ORDER BY b.ord
            """)
            bands = cur.fetchall()
            w(f"  {'band':<14}{'service_years':>14}{'date_of_employment':>21}")
            for label, was, now_ in bands:
                flag = "   <-- " + ("+" if now_ > was else "") + str(now_ - was)                     if was != now_ else ""
                w(f"  {label:<14}{was:>14}{now_:>21}{flag}")
            w(f"  {'TOTAL':<14}{sum(r[1] for r in bands):>14}"
              f"{sum(r[2] for r in bands):>21}")
            w("")
            w("  The right-hand column is what the slide now shows. Both add up to")
            w("  the same headcount - nobody appears twice and nobody is dropped;")
            w("  the stored column was just filing people in the wrong band.")

            w("")
            w("Departments (current staff, counted once each)")
            w("-" * 62)
            cur.execute(f"""
                SELECT COALESCE(NULLIF(BTRIM(department), ''), '(blank)'),
                       count(DISTINCT COALESCE(NULLIF(BTRIM(staff_id::text), ''), 'row:' || id::text))
                FROM employee_table WHERE {current}
                GROUP BY 1 ORDER BY 2 DESC
            """)
            dept = cur.fetchall()
            total = sum(c for _, c in dept)
            for name, c in dept:
                w(f"  {name[:46]:<46}{c:>8}")
            w(f"  {'TOTAL':<46}{total:>8}   ({len(dept)} departments)")
            w("")
