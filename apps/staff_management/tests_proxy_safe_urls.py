"""The reverse proxy in front of ceo.hfcb.co.ke returns 502 for ANY address
containing "line" (checked 30 Nov 2026: /zz/lines, /zz/line, /zz/LINES all 502;
/zz/lin, /zz/ines 404 from the app). So every endpoint with "line" in its
address needs a twin without it, which is what the frontend calls."""
from django.test import SimpleTestCase
from django.urls import get_resolver, resolve


def _routes(patterns, prefix=""):
    for p in patterns:
        route = prefix + str(p.pattern)
        if hasattr(p, "url_patterns"):
            yield from _routes(p.url_patterns, route)
        else:
            yield route, p.callback


def _view(callback):
    return getattr(callback, "view_class", None) or getattr(callback, "cls", None) or callback


class ProxySafeUrlTests(SimpleTestCase):

    def test_the_aliases_reach_the_same_views(self):
        for old, new in (
                ("/staff_management/scorecard-automation/reporting-lines/",
                 "/staff_management/scorecard-automation/reports-to/"),
                ("/ceo/fixed_deposits/expiry_timeline/", "/ceo/fixed_deposits/expiry_schedule/"),
                ("/portfolio/fixed_deposits/expiry_timeline/",
                 "/portfolio/fixed_deposits/expiry_schedule/"),
                ("/hfdi/affordable-housing-projects-pipeline/", "/hfdi/affordable-housing-projects/"),
                ("/hfdi/affordable-housing-projects-pipeline/7/", "/hfdi/affordable-housing-projects/7/"),
                ("/design_briefs/my-pipeline/", "/design_briefs/my-queue/"),
                ("/design_briefs/briefs/X1/timeline/", "/design_briefs/briefs/X1/history/")):
            with self.subTest(new=new):
                self.assertNotIn("line", new.lower())
                self.assertIs(_view(resolve(new).func), _view(resolve(old).func))

    def test_every_endpoint_with_line_in_it_has_a_twin_without(self):
        routes = list(_routes(get_resolver().url_patterns))
        safe = {_view(cb) for route, cb in routes if "line" not in route.lower()}
        exposed = sorted({route for route, cb in routes
                          if "line" in route.lower() and _view(cb) not in safe
                          # Django's own admin (mounted at lexus/) is not the app.
                          and not route.startswith(("lexus/", "admin/", "^admin/"))})
        self.assertEqual(exposed, [], "no line-free address - 502 through ceo.hfcb.co.ke")
