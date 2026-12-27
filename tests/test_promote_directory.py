import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from scripts.promote_directory import promote_directory


class PromoteDirectoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.staging = self.root / "staging"
        self.staging.mkdir()
        (self.staging / "new.txt").write_text("new", encoding="utf-8")
        self.output = self.root / "mods"

    def make_previous_output(self):
        self.output.mkdir()
        (self.output / "old.txt").write_text("old", encoding="utf-8")

    def test_replaces_previous_output_without_leftovers(self):
        self.make_previous_output()
        promote_directory(self.staging, self.output)
        self.assertEqual([p.name for p in self.output.iterdir()], ["new.txt"])
        self.assertEqual([p.name for p in self.root.iterdir()], ["mods"])

    def test_failed_promotion_restores_previous_output(self):
        self.make_previous_output()
        real_replace = os.replace

        def fail_staging(source, destination):
            if source == self.staging:
                raise OSError("injected")
            real_replace(source, destination)

        with patch("scripts.promote_directory.os.replace", side_effect=fail_staging):
            with self.assertRaisesRegex(OSError, "injected"):
                promote_directory(self.staging, self.output)
        self.assertEqual((self.output / "old.txt").read_text(encoding="utf-8"), "old")

    def test_refuses_a_file_as_output(self):
        self.output.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must be a directory"):
            promote_directory(self.staging, self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
