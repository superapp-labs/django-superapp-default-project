import json
import threading
import time
from io import StringIO
from pathlib import Path
from unittest import mock

from asgiref.sync import iscoroutinefunction
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import CommandError, call_command
from django.http import HttpResponse
from django.test import AsyncClient, Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils.translation import gettext_lazy

from .. import checks as health_system_checks
from .. import health as builtin
from .. import runner
from .. import settings as app_settings
from ..finding import Finding, Status
from ..middleware import HealthEndpointsMiddleware, readyz_allowed
from ..registry import _CHECKS, HOOK_MODULES, all_checks, check, discover
from ..report import DEGRADED, OK, UNAVAILABLE, run_checks
from ..runner import SYSTEM, run_one

RUNNER_LOG = "superapp.apps.health.runner"
TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "health"


def _user(name, **flags):
    user_model = get_user_model()
    value = f"{name}@example.com" if "email" in user_model.USERNAME_FIELD else name
    return user_model.objects.create(**{user_model.USERNAME_FIELD: value, "is_active": True, **flags})


def _with_health_permission(user):
    user.user_permissions.add(Permission.objects.get(content_type__app_label="health", codename="view_health"))
    return get_user_model().objects.get(pk=user.pk)  # fresh permission cache


class isolated_checks(mock._patch_dict):  # noqa: N801 - used like mock.patch.dict
    """Only the checks a test registers (the discovered ones restored afterwards)."""

    def __init__(self):
        super().__init__(_CHECKS, clear=True)


class FindingTests(SimpleTestCase):
    def test_lazy_text_becomes_text(self):
        finding = Finding.warn(gettext_lazy("Slow"), gettext_lazy("Look"), link="/x/", link_text=gettext_lazy("Go"))
        self.assertEqual(
            (finding.status, finding.message, finding.fix, finding.link_text), (Status.WARN, "Slow", "Look", "Go")
        )
        self.assertTrue(finding.is_problem)
        self.assertFalse(Finding.skipped("off").is_problem)

    def test_where(self):
        self.assertEqual(Finding.fail("x").where("/fix/", "Fix it").link, "/fix/")


class RegistryTests(SimpleTestCase):
    def test_two_checks_with_one_name_are_refused(self):
        with isolated_checks():
            check("same", "A")(lambda: Finding.ok("a"))

            def other():
                return Finding.ok("b")

            with self.assertRaisesMessage(ValueError, "Two health checks are called 'same'"):
                check("same", "B")(other)

    def test_names_timeouts_and_arguments(self):
        with self.assertRaisesMessage(ValueError, "lowercase letters"):
            check("Payments API")
        with self.assertRaisesMessage(ValueError, "above 0 seconds"):
            check("zero", timeout=0)
        with isolated_checks(), self.assertRaisesMessage(TypeError, "must take no arguments, not user"):
            check("who")(lambda user: Finding.ok(""))

    def test_defaults(self):
        with isolated_checks():
            check("payments-api")(lambda: Finding.ok(""))
            found = all_checks()[0]
        self.assertEqual((found.title, found.critical, found.order, found.timeout), ("payments-api", False, 0, 2.0))

    def test_order_and_critical_only(self):
        with isolated_checks():
            check("b", "B", order=1)(lambda: Finding.ok(""))
            check("a", "A", order=1, critical=True)(lambda: Finding.ok(""))
            check("z", "Z", order=0)(lambda: Finding.ok(""))
            self.assertEqual([c.name for c in all_checks()], ["z", "a", "b"])
            self.assertEqual([c.name for c in all_checks(critical_only=True)], ["a"])

    def test_builtin_checks_are_discovered(self):
        names = {c.name for c in all_checks(critical_only=True)}
        self.assertTrue({"database", "migrations", "cache"} <= names)

    def test_discovery_finds_only_health_py(self):
        self.assertEqual(HOOK_MODULES, ("health",))
        with mock.patch("django.utils.module_loading.autodiscover_modules") as autodiscover:
            discover()
        autodiscover.assert_called_once_with("health")


class RunnerTests(TestCase):
    def test_crash_text_only_for_those_who_may_see_health(self):
        with isolated_checks():

            @check("broken", "Broken")
            def broken():
                raise RuntimeError("db.internal:5432 refused")

            with self.assertLogs(RUNNER_LOG, "WARNING"):
                hidden = run_one("broken", user=None)
            self.assertTrue(hidden.crashed)
            self.assertEqual(hidden.finding.status, Status.FAIL)
            self.assertEqual(hidden.finding.message, "Couldn't be checked.")
            with self.assertLogs(RUNNER_LOG, "WARNING"):
                self.assertIn("db.internal", run_one("broken", user=SYSTEM).finding.message)
                self.assertIn("db.internal", run_one("broken", user=_user("root", is_superuser=True)).finding.message)
                staff = _user("staff", is_staff=True)
                self.assertEqual(run_one("broken", user=staff).finding.message, "Couldn't be checked.")
                self.assertIn("db.internal", run_one("broken", user=_with_health_permission(staff)).finding.message)

    def test_something_else_than_a_finding_is_a_crash(self):
        with isolated_checks():
            check("none", "None")(lambda: None)
            with self.assertLogs(RUNNER_LOG, "WARNING"):
                outcome = run_one("none", user=SYSTEM)
            self.assertTrue(outcome.crashed)
            self.assertIn("not a Finding", outcome.finding.message)

    def test_timeout_and_no_second_run_while_it_hangs(self):
        release = threading.Event()
        calls = []
        with isolated_checks():

            @check("hangs", "Hangs", timeout=0.2)
            def hangs():
                calls.append(1)
                release.wait(10)
                return Finding.ok("late")

            try:
                with self.assertLogs(RUNNER_LOG, "WARNING"):
                    first = run_one("hangs")
                    started = time.monotonic()
                    second = run_one("hangs")
                    self.assertLess(time.monotonic() - started, 0.1)  # answered at once: it still hangs
            finally:
                release.set()
                runner._workers["hangs"].last.done.wait(5)
            self.assertTrue(first.timed_out)
            self.assertEqual(first.finding.status, Status.FAIL)
            self.assertIn("0.2 seconds", first.finding.message)
            self.assertTrue(second.timed_out)
            self.assertEqual(len(calls), 1)  # the second run started nothing new
            self.assertEqual(run_one("hangs").finding.message, "late")  # the hanging run, now ended

    def test_the_run_budget_cuts_long_timeouts(self):
        release = threading.Event()
        with isolated_checks(), mock.patch.object(runner, "RUN_BUDGET", 0.3):
            check("slow", "Slow", timeout=10)(lambda: Finding.ok(str(release.wait(5))))
            started = time.monotonic()
            try:
                with self.assertLogs(RUNNER_LOG, "WARNING"):
                    report = run_checks()
            finally:
                release.set()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIn("0.3 seconds", report.outcomes[0].finding.message)

    def test_checks_run_side_by_side(self):
        barrier = threading.Barrier(2, timeout=3)
        with isolated_checks():
            for name in ("one", "two"):
                check(name, name)(lambda: Finding.ok(str(barrier.wait())))
            report = run_checks()  # each waits for the other: only works when they run at the same time
        self.assertEqual(report.status, OK)

    def test_callers_at_the_same_time_share_one_run(self):
        calls = []
        gate = threading.Event()
        with isolated_checks():

            @check("shared", "Shared")
            def shared():
                calls.append(1)
                gate.wait(2)
                return Finding.ok("done")

            outcomes = []
            callers = [threading.Thread(target=lambda: outcomes.append(run_one("shared"))) for _ in range(3)]
            for caller in callers:
                caller.start()
            time.sleep(0.1)
            gate.set()
            for caller in callers:
                caller.join(3)
        self.assertEqual(len(calls), 1)
        self.assertEqual([o.finding.message for o in outcomes], ["done"] * 3)

    def test_max_age_answers_a_young_result_again(self):
        calls = []
        with isolated_checks():
            check("counted", "Counted")(lambda: calls.append(1) or Finding.ok(str(len(calls))))
            first = run_one("counted", max_age=60)
            second = run_one("counted", max_age=60)
            fresh = run_one("counted")
        self.assertEqual((first.cached, second.cached, fresh.cached), (False, True, False))
        self.assertEqual([first.finding.message, second.finding.message, fresh.finding.message], ["1", "1", "2"])

    def test_report_status_and_time(self):
        with isolated_checks():
            check("fine", "Fine")(lambda: Finding.ok(""))
            self.assertEqual(run_checks().status, OK)
            check("optional", "Optional")(lambda: Finding.warn(""))
            self.assertEqual(run_checks().status, DEGRADED)
            check("essential", "Essential", critical=True)(lambda: Finding.fail(""))
            report = run_checks()
            self.assertEqual(report.status, UNAVAILABLE)
            self.assertFalse(report.ready)
            self.assertGreaterEqual(report.milliseconds, 0)
            self.assertEqual([o.check.name for o in run_checks(critical_only=True).outcomes], ["essential"])


class BuiltinCheckTests(TestCase):
    def test_database_and_migrations(self):
        self.assertEqual(builtin.database().status, Status.OK)
        self.assertEqual(builtin.migrations().status, Status.OK)

    def test_pending_migrations_counts_what_the_database_lacks(self):
        graph = (frozenset({("a", "0001"), ("a", "0002"), ("b", "0001_squashed")}), {})
        with (
            mock.patch.object(builtin, "_graph", graph),
            mock.patch.object(builtin.MigrationRecorder, "applied_migrations", return_value={("a", "0001"): 1}),
        ):
            self.assertEqual(builtin.pending_migrations(), 2)
            finding = builtin.migrations()
        self.assertEqual(finding.status, Status.FAIL)
        self.assertIn("2 database migrations", finding.message)

    def test_a_squashed_migration_counts_as_applied_when_all_it_replaces_is(self):
        graph = (frozenset({("b", "0001_squashed")}), {("b", "0001_squashed"): [("b", "0001"), ("b", "0002")]})
        applied = {("b", "0001"): 1, ("b", "0002"): 1}
        with (
            mock.patch.object(builtin, "_graph", graph),
            mock.patch.object(builtin.MigrationRecorder, "applied_migrations", return_value=applied),
        ):
            self.assertEqual(builtin.pending_migrations(), 0)

    @override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
    def test_cache(self):
        self.assertEqual(builtin.cache().status, Status.OK)

    @override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
    def test_dummy_cache_is_skipped(self):
        self.assertEqual(builtin.cache().status, Status.SKIPPED)

    def test_cache_down_says_nothing_about_where(self):
        backend = mock.Mock()
        backend.set.side_effect = ConnectionError("redis://:secret@redis:6379 refused")
        with mock.patch.object(builtin, "caches", {"default": backend}), self.assertLogs(builtin.logger, "WARNING"):
            finding = builtin.cache()
        self.assertEqual(finding.status, Status.FAIL)
        self.assertNotIn("secret", f"{finding.message} {finding.fix}")


@override_settings(ALLOWED_HOSTS=["example.com"], SECURE_SSL_REDIRECT=True)
class EndpointTests(TestCase):
    def test_healthz(self):
        response = self.client.get("/healthz", REMOTE_ADDR="203.0.113.9", HTTP_HOST="10.0.0.5:8080")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok"}))

    def test_healthz_runs_no_check(self):
        with mock.patch.object(runner, "run_checks_list") as run:
            self.client.get("/healthz/")
        run.assert_not_called()

    def test_readyz_with_the_builtin_checks(self):
        # A probe by IP over plain HTTP: no ALLOWED_HOSTS check, no HTTPS redirect.
        response = self.client.get("/readyz", REMOTE_ADDR="127.0.0.1", HTTP_HOST="10.0.0.5:8080")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok"}))
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_readyz_refuses_other_addresses(self):
        response = self.client.get("/readyz/", REMOTE_ADDR="203.0.113.9")
        self.assertEqual((response.status_code, response.json()), (403, {"status": "refused"}))

    def test_readyz_runs_only_critical_checks_and_says_nothing_else(self):
        optional = mock.Mock(return_value=Finding.fail("never run by /readyz"))
        with isolated_checks():

            @check("essential", "Essential", critical=True)
            def essential():
                raise RuntimeError("password=hunter2 at db.internal")

            check("optional", "Optional")(lambda: optional())
            with self.assertLogs(RUNNER_LOG, "WARNING"):
                response = self.client.get("/readyz", REMOTE_ADDR="::1")
        self.assertEqual((response.status_code, response.json()), (503, {"status": "unavailable"}))
        self.assertNotIn(b"hunter2", response.content)
        optional.assert_not_called()

    def test_readyz_degraded_is_still_ready(self):
        with isolated_checks():
            check("essential", "Essential", critical=True)(lambda: Finding.warn("slow"))
            response = self.client.get("/readyz", REMOTE_ADDR="127.0.0.1")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "degraded"}))

    def test_readyz_reuses_results_for_a_few_seconds(self):
        calls = []
        with isolated_checks():
            check("essential", "Essential", critical=True)(lambda: calls.append(1) or Finding.ok(""))
            for _ in range(3):
                self.client.get("/readyz", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(len(calls), 1)

    def test_allowed_networks(self):
        self.assertTrue(readyz_allowed("::ffff:127.0.0.1"))
        self.assertFalse(readyz_allowed("not-an-address"))
        with override_settings(SUPERAPP_READYZ_ALLOWED_NETWORKS=["10.0.0.0/8"]):
            self.assertTrue(readyz_allowed("10.1.2.3"))
            self.assertFalse(readyz_allowed("127.0.0.1"))


@override_settings(ALLOWED_HOSTS=["example.com"], SECURE_SSL_REDIRECT=True)
class AsyncEndpointTests(TestCase):
    async def test_healthz_and_readyz_under_asgi(self):
        client = AsyncClient()
        response = await client.get("/healthz", HTTP_HOST="10.0.0.5:8080")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok"}))
        with isolated_checks():
            check("essential", "Essential", critical=True)(lambda: Finding.fail("down"))
            response = await client.get("/readyz")  # from 127.0.0.1
        self.assertEqual((response.status_code, response.json()), (503, {"status": "unavailable"}))

    async def test_async_middleware_refuses_other_addresses_and_passes_the_rest_on(self):
        async def get_response(request):
            return HttpResponse("page")

        middleware = HealthEndpointsMiddleware(get_response)
        self.assertTrue(iscoroutinefunction(middleware))
        refused = await middleware(RequestFactory().get("/readyz", REMOTE_ADDR="203.0.113.9"))
        self.assertEqual(refused.status_code, 403)
        page = await middleware(RequestFactory().get("/portal/"))
        self.assertEqual(page.content, b"page")


class HealthPageTests(TestCase):
    def setUp(self):
        self.url = reverse("admin:platform_health")

    def _client(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_superuser_sees_every_check_with_its_time(self):
        with isolated_checks():
            check("payments", "Payments API")(lambda: Finding.warn("Slow answers", "Ask the provider", link="/x/"))
            check("database", "Database", critical=True)(lambda: Finding.ok("Answers"))
            check("directory", "Directory")(lambda: Finding.skipped("Not in use"))
            response = self._client(_user("root", is_staff=True, is_superuser=True)).get(self.url)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Platform health", body)
        self.assertIn('data-status="degraded"', body)
        self.assertLess(body.index('data-check="payments"'), body.index('data-check="database"'))  # problems first
        self.assertIn("Ask the provider", body)
        self.assertIn("data-check-ms=", body)
        self.assertLess(body.index('data-skipped="1"'), body.index('data-check="directory"'))  # folded away, last
        self.assertNotIn("<script", (TEMPLATES / "platform_health.html").read_text())
        self.assertNotIn("<script", (TEMPLATES / "_check_row.html").read_text())

    def test_staff_without_the_permission_is_refused(self):
        response = self._client(_user("staff", is_staff=True)).get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_staff_with_the_permission(self):
        client = self._client(_with_health_permission(_user("staff", is_staff=True)))
        if client.get(reverse("admin:index")).status_code != 200:
            self.skipTest("another app keeps this staff user out of the admin (authentication: no role yet)")
        self.assertEqual(client.get(self.url).status_code, 200)

    def test_anonymous_goes_to_sign_in(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 302)


class SettingsTests(SimpleTestCase):
    def _settings(self, **project):
        return {
            "INSTALLED_APPS": ["superapp.apps.admin_portal"],
            "MIDDLEWARE": ["django.middleware.security.SecurityMiddleware"],
            "UNFOLD": {"SIDEBAR": {"navigation": []}},
            **project,
        }

    def test_middleware_first_and_sidebar_item(self):
        main_settings = self._settings()
        app_settings.extend_superapp_settings(main_settings)
        app_settings.extend_superapp_settings(main_settings)  # twice: still once, still first
        self.assertEqual(main_settings["MIDDLEWARE"][0], app_settings.MIDDLEWARE)
        self.assertEqual(main_settings["MIDDLEWARE"].count(app_settings.MIDDLEWARE), 1)
        items = [
            (group.get("key"), str(item["title"]), item["link"])
            for group in main_settings["UNFOLD"]["SIDEBAR"]["navigation"]
            for item in group["items"]
        ]
        self.assertIn(("administration", "Platform health", reverse("admin:platform_health")), items)

    def test_without_admin_portal_no_sidebar(self):
        main_settings = {"INSTALLED_APPS": [], "MIDDLEWARE": []}
        with mock.patch.dict("sys.modules", {"superapp.apps.admin_portal.sidebar": None}):
            app_settings.extend_superapp_settings(main_settings)
        self.assertEqual(main_settings["MIDDLEWARE"], [app_settings.MIDDLEWARE])
        self.assertNotIn("UNFOLD", main_settings)


class SystemCheckTests(SimpleTestCase):
    def test_warns_while_admin_portal_has_its_own_health_checks(self):
        with mock.patch.object(health_system_checks, "old_admin_portal_health", return_value=True):
            self.assertEqual([m.id for m in health_system_checks.check_old_admin_portal()], ["health.W001"])
        with mock.patch.object(health_system_checks, "old_admin_portal_health", return_value=False):
            self.assertEqual(health_system_checks.check_old_admin_portal(), [])


class CommandTests(TestCase):
    def test_ready(self):
        with isolated_checks():
            check("fine", "Fine", critical=True)(lambda: Finding.ok("Fine"))
            check("optional", "Optional")(lambda: Finding.fail("Broken"))
            out = _call()
        self.assertRegex(out, r"ok +fine +\d+ ms  Fine")
        self.assertNotIn("optional", out)
        self.assertRegex(out, r"status: ok \(1 checks in \d+ ms\)")

    def test_all_and_json(self):
        with isolated_checks():
            check("optional", "Optional")(lambda: Finding.warn("Slow", "Look"))
            data = json.loads(_call("--all", "--json"))
        self.assertEqual(data["status"], "degraded")
        self.assertEqual(data["checks"][0]["fix"], "Look")
        self.assertIn("milliseconds", data)

    def test_not_ready_exits_with_an_error_and_shows_what_crashed(self):
        stdout = StringIO()
        with isolated_checks():

            @check("essential", "Essential", critical=True)
            def essential():
                raise RuntimeError("disk full")

            with self.assertLogs(RUNNER_LOG, "WARNING"), self.assertRaises(CommandError):
                call_command("health", stdout=stdout)
        self.assertIn("disk full", stdout.getvalue())


def _call(*args):
    stdout = StringIO()
    call_command("health", *args, stdout=stdout)
    return stdout.getvalue()
