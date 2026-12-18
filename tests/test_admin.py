import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import admin


class ValidationTests(unittest.TestCase):
    def test_security_path_requires_ten_alphanumeric_characters(self):
        config = {"domain": "panel.example.com", "port": 24567, "path": "Ab12Cd34Ef"}
        self.assertEqual(admin.valid(config)["path"], "Ab12Cd34Ef")
        with self.assertRaisesRegex(ValueError, "exactly 10"):
            admin.valid({**config, "path": "A" * 32})

    def test_new_password_length_and_classes(self):
        self.assertFalse(admin.valid_password("Ab12Cd!@Ef"))
        self.assertTrue(admin.valid_password("Ab12Cd!@Ef12345"))
        self.assertFalse(admin.valid_password("Aa1!"+"x"*125))
        self.assertFalse(admin.valid_password("abcdefghij"))

    def test_generated_credentials_have_expected_lengths(self):
        self.assertEqual(len(admin.generate_security_path()), 10)
        password = admin.generate_password()
        self.assertEqual(len(password), 20)
        self.assertTrue(admin.valid_password(password))


class PanelVirtualHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        available = root / "sites-available"
        self.enabled_dir = root / "sites-enabled"
        available.mkdir()
        self.enabled_dir.mkdir()
        self.conf = available / "servercore-panel.conf"
        self.conf.write_text("# test VirtualHost\n")

        self.original_conf = admin.CONF
        self.original_enabled = admin.SITES_ENABLED
        admin.CONF = self.conf
        admin.SITES_ENABLED = self.enabled_dir

    def tearDown(self):
        admin.CONF = self.original_conf
        admin.SITES_ENABLED = self.original_enabled
        self.temp.cleanup()

    def test_enable_panel_site_runs_a2ensite(self):
        def fake_run(*args, **kwargs):
            (self.enabled_dir / self.conf.name).symlink_to(self.conf)
            return ""

        with patch.object(admin, "run", side_effect=fake_run) as run:
            admin.enable_panel_site()

        run.assert_called_once_with(admin.A2ENSITE, self.conf.name)

    def test_enable_panel_site_is_idempotent(self):
        (self.enabled_dir / self.conf.name).symlink_to(self.conf)

        with patch.object(admin, "run") as run:
            admin.enable_panel_site()

        run.assert_not_called()

    def test_enable_panel_site_rejects_unexpected_file(self):
        (self.enabled_dir / self.conf.name).write_text("do not replace\n")

        with patch.object(admin, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "not a symlink"):
                admin.enable_panel_site()

        run.assert_not_called()

    def test_apply_config_enables_site_before_reload_and_check(self):
        events = []
        config = {
            "domain": "panel.example.com",
            "port": 24567,
            "path": "Ab12Cd34Ef",
        }

        with patch.object(admin, "atomic", side_effect=lambda *args: events.append("write")), \
             patch.object(admin, "enable_panel_site", side_effect=lambda: events.append("enable")), \
             patch.object(admin, "reload_apache", side_effect=lambda: events.append("reload")), \
             patch.object(admin, "check", side_effect=lambda cfg: events.append("check")):
            admin.apply_config(config)

        self.assertEqual(events, ["write", "enable", "reload", "check"])


class HttpsDiagnosticTests(unittest.TestCase):
    def test_connection_failure_reports_the_failed_check(self):
        config = {
            "domain": "panel.example.com",
            "port": 24567,
            "path": "A" * 32,
        }

        with patch.object(
            admin.socket,
            "create_connection",
            side_effect=ConnectionRefusedError("connection refused"),
        ), patch.object(admin.time, "sleep") as sleep:
            with self.assertRaisesRegex(
                ValueError,
                r"root access guard: ConnectionRefusedError: connection refused",
            ) as raised:
                admin.check(config)

        self.assertNotIn(config["path"], str(raised.exception))
        self.assertEqual(sleep.call_count, 4)


if __name__ == "__main__":
    unittest.main()
