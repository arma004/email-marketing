import contextlib
import copy
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from email_marketing import cli, settings

ROOT = Path(__file__).parent.parent
EXAMPLE = settings.tomllib.loads((ROOT / "settings.example.toml").read_text(encoding="utf-8"))


def changed(section, **values):
    data = copy.deepcopy(EXAMPLE)
    data[section].update(values)
    return data


class ParseTest(unittest.TestCase):
    def assert_error(self, data, text):
        with self.assertRaises(settings.SettingsError) as caught:
            settings.parse(data)
        self.assertIn(text, str(caught.exception))

    def test_example_is_valid_and_safe(self):
        result = settings.parse(EXAMPLE)
        self.assertTrue(result.sending.test_mode)
        self.assertTrue(result.consent.require_double_opt_in)

    def test_defaults_are_safe(self):
        data = {name: EXAMPLE[name] for name in ("shop", "sender", "database", "connector")}
        result = settings.parse(data)
        self.assertTrue(result.sending.test_mode)
        self.assertEqual(result.sending.test_recipients, [])
        self.assertTrue(result.consent.require_double_opt_in)

    def test_unknown_names_are_reported(self):
        self.assert_error(changed("sending", tset_mode=False), "sending.tset_mode")
        self.assert_error({**EXAMPLE, "shops": {}}, "shops")

    def test_missing_names_are_reported(self):
        data = copy.deepcopy(EXAMPLE)
        del data["sender"]["postal_address"]
        self.assert_error(data, "sender.postal_address")
        self.assert_error({}, "shop")

    def test_wrong_types(self):
        self.assert_error(changed("sending", test_mode="false"), "true or false")
        self.assert_error(changed("sending", max_per_hour=True), "whole number")
        self.assert_error(changed("shop", languages="en"), "list")
        self.assert_error({**EXAMPLE, "shop": "x"}, "table")

    def test_wrong_values(self):
        for section, values, text in (
            ("shop", {"url": "http://shop.example.com"}, "https"),
            ("shop", {"timezone": "Europe/Atlantis"}, "timezone"),
            ("shop", {"timezone": ""}, "timezone"),
            ("shop", {"default_language": "fr"}, "default_language"),
            ("sender", {"address": "news"}, "sender.address"),
            ("sender", {"name": "Shop\nBcc: a@example.com"}, "line breaks"),
            ("sender", {"postal_address": " "}, "postal_address"),
            ("design", {"primary_color": "red"}, "primary_color"),
            ("sending", {"test_recipients": ["nobody"]}, "test_recipients"),
            ("sending", {"max_per_day": 0}, "max_per_day"),
            ("sending", {"max_per_hour": 2000}, "max_per_hour"),
            ("database", {"port": 0}, "port"),
        ):
            with self.subTest(values):
                self.assert_error(changed(section, **values), text)


class FileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "settings.toml"
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in [name for name in os.environ if name.startswith(settings.ENV_PREFIX)]:
            del os.environ[name]

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--settings", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    def test_env_file(self):
        shutil.copy(ROOT / "settings.example.toml", self.file)
        os.environ["EMAIL_MARKETING_B"] = "kept"
        (self.folder / ".env").write_text(
            "# note\nEMAIL_MARKETING_A = 'a=b'\nEMAIL_MARKETING_B=ignored\nnonsense\n", encoding="utf-8"
        )
        settings.load(self.file)
        self.assertEqual(settings.credential("A"), "a=b")
        self.assertEqual(settings.credential("B"), "kept")
        with self.assertRaisesRegex(settings.SettingsError, "EMAIL_MARKETING_C"):
            settings.credential("C")

    def test_missing_and_broken_file(self):
        code, _, err = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn("settings.example.toml", err)
        self.file.write_text("[shop", encoding="utf-8")
        self.assertIn("not valid TOML", self.run_cli("check")[2])

    def test_check_needs_the_password(self):
        shutil.copy(ROOT / "settings.example.toml", self.file)
        self.assertIn("EMAIL_MARKETING_DATABASE_PASSWORD", self.run_cli("check")[2])


if __name__ == "__main__":
    unittest.main()
