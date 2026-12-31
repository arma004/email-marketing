import contextlib
import io
import os
import tempfile
from pathlib import Path
from unittest import mock

from db import SETTINGS, DatabaseTest

from email_marketing import cli


class CommandTest(DatabaseTest):
    migrated = False

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--settings", str(self.file), *args])
        return code, out.getvalue() + err.getvalue()

    def test_from_empty_database_to_statistics(self):
        example = (Path(__file__).parent.parent / "settings.example.toml").read_text(encoding="utf-8")
        head = example[: example.index("[database]")]
        with tempfile.TemporaryDirectory() as folder:
            self.file = Path(folder) / "settings.toml"
            self.file.write_text(
                f'{head}[database]\nhost = "{SETTINGS.host}"\nport = {SETTINGS.port}\n'
                f'name = "{SETTINGS.name}"\nuser = "{SETTINGS.user}"\n',
                encoding="utf-8",
            )
            password = {"EMAIL_MARKETING_DATABASE_PASSWORD": os.environ.get("TEST_DATABASE_PASSWORD", "")}
            with mock.patch.dict(os.environ, password):
                self.assertEqual(self.run_cli("check")[0], 1)
                self.assertEqual(self.run_cli("migrate"), (0, "OK  001_base.sql\nOK  002_marketing.sql\n"))
                self.assertEqual(self.run_cli("migrate"), (0, "OK  Nothing to do\n"))
                self.assertEqual(self.run_cli("check")[0], 0)
                self.assertIn("customers       50 saved", self.run_cli("sync")[1])
                self.assertEqual(self.run_cli("sync", "--full")[0], 0)
                self.assertRegex(self.run_cli("stats")[1], r"contacts +50\n")
            with mock.patch.dict(os.environ, {"EMAIL_MARKETING_DATABASE_PASSWORD": "wrong"}):
                code, text = self.run_cli("check")
                self.assertEqual(code, 1)
                self.assertIn("No connection", text)
