import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from scripts import extract_instance


class RedirectedFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = pathlib.Path(temporary.name).resolve()
        self.root = base / "root"
        self.root.mkdir()
        self.outside = base / "outside.txt"

    def test_file_outside_root_is_removed_and_rejected(self):
        with self.outside.open("xb") as output:
            with patch.object(extract_instance, "_final_path", return_value=self.outside):
                with self.assertRaisesRegex(SystemExit, "redirected"):
                    extract_instance._refuse_redirected_file(output, self.root)
        self.assertFalse(self.outside.exists())

    @unittest.skipUnless(os.name == "nt", "uses GetFinalPathNameByHandleW")
    def test_real_handle_inside_root_is_accepted(self):
        target = self.root / "Inside.txt"
        with target.open("xb") as output:
            extract_instance._refuse_redirected_file(output, self.root)
        self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
