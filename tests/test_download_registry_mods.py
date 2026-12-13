import hashlib
import io
import json
import pathlib
import struct
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from scripts import download_registry_mods
from scripts.download_registry_mods import (
    APPROVED_DOWNLOAD_HOSTS, choose_versions, fetch_bytes, validate_bundle
)


class RegistryModSelectionTests(unittest.TestCase):
    def make_bundle(self, extra_entries=(), version="1.2.0"):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("horizon-mod.toml", (
                'id = "sample"\n'
                'name = "Sample"\n'
                f'version = "{version}"\n'
                'side = "client"\n\n'
                '[native]\n'
                'game = "26.3"\n'
            ))
            archive.writestr("src/lib.rs", "pub fn hook() {}\n")
            for name, content in extra_entries:
                archive.writestr(name, content)
        data = payload.getvalue()
        expected = {
            "id": "sample",
            "version": version,
            "game": "26.3",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        return data, expected

    def make_index(self):
        return {
            "schema": 1,
            "generated": "2026-12-11T00:00:00Z",
            "revoked": [],
            "projects": [{
                "id": "sample",
                "kind": "native-mod",
                "versions": [{
                    "version": "1.2.0",
                    "published": "2026-11-08",
                    "game": "26.3",
                    "api": "native-1/" + "b" * 40 + "/" + "c" * 40,
                    "file": {
                        "name": "sample-1.2.0.hmod",
                        "url": "https://github.com/horizon-rust/horizon-mods/"
                               "releases/download/sample-1.2.0/sample-1.2.0.hmod",
                        "size": 100,
                        "sha256": "a" * 64,
                    },
                }],
            }],
        }

    def test_selects_compatible_mod(self):
        selected, skipped = choose_versions(self.make_index(), ("sample",), "26.3")
        self.assertEqual([item["version"] for item in selected], ["1.2.0"])
        self.assertEqual(skipped, [])
        self.assertEqual(
            selected[0]["url"],
            "https://github.com/horizon-rust/horizon-mods/releases/download/"
            "sample-1.2.0/sample-1.2.0.hmod",
        )

    def test_selects_newest_published_version(self):
        index = self.make_index()
        versions = index["projects"][0]["versions"]
        newest = json.loads(json.dumps(versions[0]))
        newest["version"] = "1.3.0"
        newest["published"] = "2026-12-01"
        newest["file"]["name"] = "sample-1.3.0.hmod"
        versions.append(newest)
        selected, _ = choose_versions(index, ("sample",), "26.3")
        self.assertEqual([item["version"] for item in selected], ["1.3.0"])

    def test_skips_mod_for_another_game(self):
        selected, skipped = choose_versions(self.make_index(), ("sample",), "26.4")
        self.assertEqual(selected, [])
        self.assertIn("targets game", skipped[0]["reason"])

    def test_skips_version_revoked_by_digest(self):
        index = self.make_index()
        index["revoked"] = [{"id": "sample", "sha256": "a" * 64, "reason": "pulled"}]
        selected, skipped = choose_versions(index, ("sample",), "26.3")
        self.assertEqual(selected, [])
        self.assertIn("revoked", skipped[0]["reason"])

    def test_skips_revoked_mod(self):
        index = self.make_index()
        index["revoked"] = ["sample"]
        selected, skipped = choose_versions(index, ("sample",), "26.3")
        self.assertEqual(selected, [])
        self.assertIn("revoked", skipped[0]["reason"])

    def test_refuses_unknown_or_non_native_mod(self):
        with self.assertRaisesRegex(ValueError, "missing or is not a native mod"):
            choose_versions(self.make_index(), ("other",), "26.3")
        index = self.make_index()
        index["projects"][0]["kind"] = "mod"
        with self.assertRaisesRegex(ValueError, "missing or is not a native mod"):
            choose_versions(index, ("sample",), "26.3")

    def test_refuses_malformed_projects_array(self):
        index = self.make_index()
        index["projects"] = {"sample": {}}
        with self.assertRaisesRegex(ValueError, "projects"):
            choose_versions(index, ("sample",), "26.3")

    def test_refuses_unsupported_schema(self):
        index = self.make_index()
        index["schema"] = 2
        with self.assertRaisesRegex(ValueError, "schema"):
            choose_versions(index, ("sample",), "26.3")

    def test_refuses_unapproved_download_host(self):
        index = self.make_index()
        index["projects"][0]["versions"][0]["file"]["url"] = "https://evil.example/sample.hmod"
        with self.assertRaisesRegex(ValueError, "unapproved download URL"):
            choose_versions(index, ("sample",), "26.3")

    def test_refuses_non_hmod_filename_or_bad_digest(self):
        for key, value in (("name", "sample.zip"), ("sha256", "short")):
            index = self.make_index()
            index["projects"][0]["versions"][0]["file"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                choose_versions(index, ("sample",), "26.3")

    def test_bundle_rejects_windows_reserved_paths(self):
        data, expected = self.make_bundle((("CON.txt", b"reserved"),))
        with self.assertRaisesRegex(ValueError, "Unsafe ZIP path"):
            validate_bundle(data, expected)

    def test_bundle_rejects_oversized_member_before_decompression(self):
        data, expected = self.make_bundle((("large.bin", b"A" * 1024),))
        with patch("scripts.download_registry_mods.MAX_BUNDLE_MEMBER_BYTES", 512):
            with patch(
                "scripts.download_registry_mods.zipfile.ZipFile.open",
                side_effect=AssertionError("oversized member must be rejected before decompression"),
            ):
                with self.assertRaisesRegex(ValueError, "member exceeds the uncompressed size limit"):
                    validate_bundle(data, expected)

    def test_bundle_preflights_zip64_directory_before_zipfile_parsing(self):
        central_directory = b"C" * 32
        zip64_offset = len(central_directory)
        zip64_record = struct.pack(
            "<4sQ2H2I4Q",
            b"PK\x06\x06",
            44, 45, 45, 0, 0, 1, 1,
            len(central_directory),
            0,
        )
        locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, zip64_offset, 1)
        end_record = struct.pack(
            "<4s4H2LH",
            b"PK\x05\x06",
            0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0,
        )
        data = central_directory + zip64_record + locator + end_record
        expected = {
            "id": "sample",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

        with patch("scripts.prepare.MAX_CENTRAL_DIRECTORY_BYTES", 16):
            with patch(
                "scripts.download_registry_mods.zipfile.ZipFile",
                side_effect=AssertionError("ZIP64 directory must be bounded before parsing"),
            ):
                with self.assertRaisesRegex(ValueError, "central directory exceeds the size limit"):
                    validate_bundle(data, expected)

    def test_bundle_manifest_must_match_registry(self):
        data, expected = self.make_bundle()
        validate_bundle(data, expected)
        for key, value in (("version", "9.9.9"), ("id", "other"), ("game", "26.4")):
            bad = dict(expected, **{key: value})
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "does not match"):
                validate_bundle(data, bad)

    def test_bundle_requires_root_source_manifest(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("nested/horizon-mod.toml", 'id = "sample"\nversion = "1.2.0"\n')
        data = payload.getvalue()
        expected = {
            "id": "sample", "version": "1.2.0", "game": "26.3",
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        }
        with self.assertRaisesRegex(ValueError, "root horizon-mod.toml"):
            validate_bundle(data, expected)

    def test_report_is_published_through_safe_writer(self):
        data, expected = self.make_bundle()
        item = dict(
            expected,
            url="https://github.com/horizon-rust/horizon-mods/releases/download/"
                "sample-1.2.0/sample-1.2.0.hmod",
            file="sample-1.2.0.hmod",
        )
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            report = root / "registry-mods.json"
            with patch.object(download_registry_mods, "fetch_json", return_value={}), patch.object(
                download_registry_mods, "choose_versions", return_value=([item], [])
            ), patch.object(
                download_registry_mods, "fetch_bytes", return_value=data
            ), patch.object(
                download_registry_mods, "write_report_atomically",
                side_effect=ValueError("refused"),
            ) as writer:
                with self.assertRaisesRegex(ValueError, "refused"):
                    download_registry_mods.download_registry_mods(
                        root / "mods", report, ("sample",), "26.3", "a" * 40
                    )
            writer.assert_called_once()
            self.assertEqual(writer.call_args[0][0], report)


class RegistryDownloadBoundaryTests(unittest.TestCase):
    def fake_response(self, final_url: str):
        class Response:
            headers = {}

            def geturl(self):
                return final_url

            def read(self, *_args):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        return Response()

    def test_rejects_unapproved_redirect_host(self):
        with patch("scripts.download_registry_mods.open_url", return_value=self.fake_response("https://evil.example/file")):
            with self.assertRaisesRegex(ValueError, "unapproved download URL"):
                fetch_bytes("https://github.com/horizon-rust/horizon-mods/releases/download/sample-1.2.0/sample-1.2.0.hmod")

    def test_rejects_credentials_and_non_default_port(self):
        for url in (
            "https://user@github.com/file",
            "https://github.com:8443/file",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch_bytes(url)

    def test_accepts_registry_hosts(self):
        self.assertEqual(APPROVED_DOWNLOAD_HOSTS, frozenset({
            "horizon-rust.github.io",
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }))
        with patch("scripts.download_registry_mods.open_url", return_value=self.fake_response("https://release-assets.githubusercontent.com/file")):
            self.assertEqual(
                fetch_bytes("https://github.com/horizon-rust/horizon-mods/releases/download/sample-1.2.0/sample-1.2.0.hmod"),
                b"{}",
            )


if __name__ == "__main__":
    unittest.main()
