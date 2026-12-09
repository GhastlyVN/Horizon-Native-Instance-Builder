import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import scan_horizon_versions
from scripts.scan_horizon_versions import build_catalog


def tag(name, commit, date="2026-11-13T07:47:16Z"):
    return {
        "name": name,
        "target": commit,
        "commit": {"id": commit, "created_at": date},
    }


class HorizonVersionCatalogTests(unittest.TestCase):
    def test_catalog_includes_only_nightly_tags(self):
        sha = "a" * 40
        items = [
            tag("nightly", sha, "2026-11-22T14:54:23Z"),
            tag("nightly-2026-11-08", "b" * 40, "2026-11-08T10:00:00Z"),
            tag("launcher@0.2.66", "c" * 40),
            tag("nightly-source/2026-11-01-ddddddd", "d" * 40, "2026-11-01T10:00:00Z"),
        ]
        result = build_catalog(items, 20)
        self.assertEqual(
            [x["tag"] for x in result["versions"]], ["nightly", "nightly-2026-11-08"]
        )
        self.assertEqual(result["versions"][0]["install_tag"], "nightly-2026-11-22-aaaaaaa")

    def test_skips_tags_with_non_string_name(self):
        malformed = tag("nightly", "b" * 40)
        malformed["name"] = None
        result = build_catalog([malformed, tag("nightly", "a" * 40)], 20)
        self.assertEqual([x["tag"] for x in result["versions"]], ["nightly"])

    def test_refuses_tag_without_full_source_commit(self):
        with self.assertRaisesRegex(ValueError, "immutable source commit"):
            build_catalog([tag("nightly", "not-a-sha")], 20)

    def test_sorts_newest_first_and_honors_limit(self):
        items = [
            tag("nightly-2026-11-08", "b" * 40, "2026-11-08T10:00:00Z"),
            tag("nightly", "a" * 40, "2026-11-13T10:00:00Z"),
        ]
        result = build_catalog(items, 1)
        self.assertEqual(len(result["versions"]), 1)
        self.assertEqual(result["versions"][0]["tag"], "nightly")

    def test_catalog_output_refuses_links_and_directories(self):
        items = [tag("nightly", "a" * 40)]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            victim = root / "victim"
            victim.write_text("keep", encoding="utf-8")
            output = root / "catalog.json"
            output.symlink_to(victim)
            with patch.object(scan_horizon_versions, "fetch_tags", return_value=items), patch(
                "sys.argv", ["scan", "--output", str(output)]
            ):
                with self.assertRaisesRegex(ValueError, "symlink"):
                    scan_horizon_versions.main()
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

            output.unlink()
            output.mkdir()
            with patch.object(scan_horizon_versions, "fetch_tags", return_value=items), patch(
                "sys.argv", ["scan", "--output", str(output)]
            ):
                with self.assertRaisesRegex(ValueError, "non-regular"):
                    scan_horizon_versions.main()

    def test_catalog_publish_replaces_a_raced_symlink_without_touching_target(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "catalog.json"
            victim = root / "victim.json"
            victim.write_text("keep", encoding="utf-8")
            original_replace = scan_horizon_versions.os.replace

            def insert_link_then_replace(source, destination):
                Path(destination).symlink_to(victim)
                return original_replace(source, destination)

            with patch.object(
                scan_horizon_versions.os, "replace", side_effect=insert_link_then_replace
            ):
                scan_horizon_versions.write_catalog_atomically(output, {"schema": 1})

            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"schema": 1})
            self.assertFalse(output.is_symlink())
            self.assertEqual(list(root.glob(".catalog.json.*.tmp")), [])

    def test_catalog_replace_failure_preserves_previous_file_and_cleans_temp(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "catalog.json"
            output.write_text("previous\n", encoding="utf-8")

            with patch(
                "scripts.scan_horizon_versions.os.replace",
                side_effect=OSError("replace denied"),
            ):
                with self.assertRaisesRegex(OSError, "replace denied"):
                    scan_horizon_versions.write_catalog_atomically(output, {"schema": 1})

            self.assertEqual(output.read_text(encoding="utf-8"), "previous\n")
            self.assertEqual(list(root.glob(".catalog.json.*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
