import contextlib
import hashlib
import json
import os
import pathlib
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from scripts.prepare import (
    _portable_windows_component as prepare_portable_windows_component,
    discover_minecraft_root,
    MAX_CENTRAL_DIRECTORY_BYTES,
    preflight_zip_stream,
    validate_minecraft_archive,
    validate_minecraft_layout,
    validate_zip,
)
from scripts import extract_instance
from scripts.extract_instance import (
    _metadata_is_link_or_reparse_point,
    _portable_windows_component as extract_portable_windows_component,
    extract_safe,
)


class InstanceArchiveTests(unittest.TestCase):
    def test_extractor_and_validator_share_portable_component_policy(self):
        for component in ("", "safe", "CON", "trailing.", "\ud800"):
            with self.subTest(component=repr(component)):
                self.assertEqual(
                    prepare_portable_windows_component(component),
                    extract_portable_windows_component(component),
                )
        self.assertFalse(prepare_portable_windows_component("\ud800"))
        self.assertFalse(extract_portable_windows_component("\ud800"))

    def test_discovers_nested_minecraft_game_root(self):
        names = [
            "export/.minecraft/versions/26.3/26.3.json",
            "export/.minecraft/assets/indexes/26.json",
            "export/.minecraft/assets/objects/ab/cdef",
            "export/.minecraft/libraries/org/example/library/1.0/library-1.0.jar",
        ]
        self.assertEqual(discover_minecraft_root(names), "export/.minecraft")
        self.assertEqual(validate_minecraft_layout(names), "export/.minecraft")

    def test_rejects_incomplete_minecraft_game_directory(self):
        names = [
            "game/versions/26.3/26.3.json",
            "game/assets/indexes/26.json",
        ]
        with self.assertRaisesRegex(ValueError, "assets/objects"):
            validate_minecraft_layout(names)

    def _write_complete_minecraft_zip(
        self, archive, include_asset=True, corrupt_asset=False,
        include_client=True, corrupt_client=False,
    ):
        asset_bytes = b"asset"
        asset_hash = hashlib.sha1(asset_bytes).hexdigest()
        client_bytes = b"client-jar"
        client_hash = hashlib.sha1(client_bytes).hexdigest()
        metadata = {
            "assetIndex": {"id": "26.3"},
            "downloads": {
                "client": {"sha1": client_hash, "size": len(client_bytes)}
            },
        }
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("game/versions/26.3/26.3.json", json.dumps(metadata))
            if include_client:
                payload = b"bad-client" if corrupt_client else client_bytes
                zf.writestr("game/versions/26.3/26.3.jar", payload)
            zf.writestr(
                "game/assets/indexes/26.3.json",
                '{"objects":{"icons/icon.png":{"hash":"' + asset_hash + '"}}}',
            )
            if include_asset:
                payload = b"corrupt" if corrupt_asset else asset_bytes
                zf.writestr("game/assets/objects/" + asset_hash[:2] + "/" + asset_hash, payload)
            zf.writestr("game/libraries/org/example/library/1.0/library-1.0.jar", b"jar")

    def test_validates_asset_index_references_and_real_library_files(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            self._write_complete_minecraft_zip(archive)
            _, names = validate_zip(archive)
            self.assertEqual(validate_minecraft_archive(archive, names), "game")

    def test_rejects_missing_pinned_client_jar(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            self._write_complete_minecraft_zip(archive, include_client=False)
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "missing the correctly sized client JAR"):
                validate_minecraft_archive(archive, names)

    def test_rejects_client_jar_with_wrong_sha1(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            self._write_complete_minecraft_zip(archive, corrupt_client=True)
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "client JAR has a SHA-1 mismatch"):
                validate_minecraft_archive(archive, names)

    def test_rejects_missing_asset_referenced_by_index(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            self._write_complete_minecraft_zip(archive, include_asset=False)
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "missing asset objects"):
                validate_minecraft_archive(archive, names)

    def test_rejects_asset_object_with_wrong_sha1(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            self._write_complete_minecraft_zip(archive, corrupt_asset=True)
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "SHA-1 mismatch"):
                validate_minecraft_archive(archive, names)

    def test_validates_asset_objects_for_every_included_version(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            first_bytes = b"first"
            first_hash = hashlib.sha1(first_bytes).hexdigest()
            second_hash = hashlib.sha1(b"second").hexdigest()
            with zipfile.ZipFile(archive, "w") as zf:
                first_client = b"first-client"
                second_client = b"second-client"
                zf.writestr(
                    "game/versions/26.3/26.3.json",
                    json.dumps({
                        "assetIndex": {"id": "26.3"},
                        "downloads": {"client": {
                            "sha1": hashlib.sha1(first_client).hexdigest(),
                            "size": len(first_client),
                        }},
                    }),
                )
                zf.writestr(
                    "game/versions/26.2/26.2.json",
                    json.dumps({
                        "assetIndex": {"id": "26.2"},
                        "downloads": {"client": {
                            "sha1": hashlib.sha1(second_client).hexdigest(),
                            "size": len(second_client),
                        }},
                    }),
                )
                zf.writestr("game/versions/26.3/26.3.jar", first_client)
                zf.writestr("game/versions/26.2/26.2.jar", second_client)
                zf.writestr(
                    "game/assets/indexes/26.3.json",
                    '{"objects":{"first":{"hash":"' + first_hash + '"}}}',
                )
                zf.writestr(
                    "game/assets/indexes/26.2.json",
                    '{"objects":{"second":{"hash":"' + second_hash + '"}}}',
                )
                zf.writestr("game/assets/objects/" + first_hash[:2] + "/" + first_hash, first_bytes)
                zf.writestr(
                    "game/libraries/org/example/library/1.0/library-1.0.jar",
                    b"jar",
                )
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "assets/indexes/26.2.json"):
                validate_minecraft_archive(archive, names)

    def test_rejects_directory_only_assets_and_libraries(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "minecraft.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                client_bytes = b"client-jar"
                zf.writestr(
                    "game/versions/26.3/26.3.json",
                    json.dumps({
                        "assetIndex": {"id": "26.3"},
                        "downloads": {"client": {
                            "sha1": hashlib.sha1(client_bytes).hexdigest(),
                            "size": len(client_bytes),
                        }},
                    }),
                )
                zf.writestr("game/versions/26.3/26.3.jar", client_bytes)
                zf.writestr("game/assets/indexes/26.3.json", '{"objects":{"x":{"hash":"' + "a" * 40 + '"}}}')
                zf.writestr("game/assets/objects/", "")
                zf.writestr("game/libraries/", "")
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "missing asset objects"):
                validate_minecraft_archive(archive, names)

    def test_rejects_manifest_only_modpack_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "pack.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("manifest.json", "{}")
                zf.writestr("overrides/options.txt", "")
            _, names = validate_zip(archive)
            with self.assertRaisesRegex(ValueError, "versions"):
                discover_minecraft_root(names)

    def test_rejects_file_used_as_parent_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "file-parent.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/mods", b"not a directory")
                zf.writestr("game/mods/example.jar", b"child")
            with self.assertRaisesRegex(ValueError, "file/directory path collision"):
                validate_zip(archive)

    def test_rejects_directory_replaced_by_file(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "directory-file.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/mods/example.jar", b"child")
                zf.writestr("game/mods", b"not a directory")
            with self.assertRaisesRegex(ValueError, "file/directory path collision"):
                validate_zip(archive)

    def test_extractor_rejects_file_used_as_parent_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "file-parent.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/mods", b"not a directory")
                zf.writestr("game/mods/example.jar", b"child")
            with self.assertRaisesRegex(SystemExit, "file/directory path collision"):
                extract_safe(archive, root / "out")

    def test_rejects_case_insensitive_file_parent_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "casefold-parent.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Game/Mods", b"file")
                zf.writestr("game/mods/example.jar", b"child")
            with self.assertRaisesRegex(ValueError, "file/directory path collision"):
                validate_zip(archive)

    def test_extractor_rejects_case_insensitive_file_parent_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "casefold-parent.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Game/Mods", b"file")
                zf.writestr("game/mods/example.jar", b"child")
            with self.assertRaisesRegex(SystemExit, "file/directory path collision"):
                extract_safe(archive, root / "out")

    def test_rejects_case_insensitive_path_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "case-collision.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/Mods/example.jar", b"first")
                zf.writestr("game/mods/EXAMPLE.jar", b"second")
            with self.assertRaisesRegex(ValueError, "Case-insensitive ZIP path collision"):
                validate_zip(archive)

    def test_extractor_rejects_case_insensitive_path_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "case-collision.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/Versions/26.3/26.3.json", "{}")
            with self.assertRaisesRegex(SystemExit, "Case-insensitive ZIP path collision"):
                extract_safe(archive, root / "out")

    def test_rejects_casefolded_directory_prefix_aliases_in_both_orders(self):
        entry_orders = (
            (("Game/Mods/", b""), ("game/mods/example.jar", b"payload")),
            (("game/mods/example.jar", b"payload"), ("Game/Mods/", b"")),
        )
        for entries in entry_orders:
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as temp:
                root = pathlib.Path(temp)
                archive = root / "directory-prefix-alias.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    for name, payload in entries:
                        zf.writestr(name, payload)
                with self.assertRaisesRegex(
                    ValueError, "Case-insensitive ZIP directory prefix collision"
                ):
                    validate_zip(archive)
                with self.assertRaisesRegex(
                    SystemExit, "Case-insensitive ZIP directory prefix collision"
                ):
                    extract_safe(archive, root / "out")
                self.assertFalse((root / "out").exists())

    def test_rejects_unicode_normalized_directory_prefix_aliases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "unicode-directory-prefix-alias.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/Caf\u00e9/", b"")
                zf.writestr("game/cafe\u0301/child.txt", b"payload")
            with self.assertRaisesRegex(
                ValueError, "Case-insensitive ZIP directory prefix collision"
            ):
                validate_zip(archive)
            with self.assertRaisesRegex(
                SystemExit, "Case-insensitive ZIP directory prefix collision"
            ):
                extract_safe(archive, root / "out")
            self.assertFalse((root / "out").exists())

    def test_rejects_windows_alternate_stream_device_and_alias_paths(self):
        for unsafe_name in (
            "game/mods/payload:stream",
            "game/CON.txt",
            "game/CON .txt",
            "game/mods/trailing.",
            "game/mods/trailing ",
        ):
            with self.subTest(path=unsafe_name), tempfile.TemporaryDirectory() as temp:
                root = pathlib.Path(temp)
                archive = root / "windows-path.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    zf.writestr(unsafe_name, b"unsafe")
                with self.assertRaisesRegex(ValueError, "Unsafe ZIP path"):
                    validate_zip(archive)
                with self.assertRaisesRegex(SystemExit, "Unsafe ZIP path"):
                    extract_safe(archive, root / "out")

    def test_preflight_and_extractor_reject_encrypted_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "encrypted.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/payload.bin", b"payload")

            original_infolist = zipfile.ZipFile.infolist

            def encrypted_infolist(instance):
                entries = original_infolist(instance)
                entries[0].flag_bits |= 0x1
                return entries

            with patch.object(zipfile.ZipFile, "infolist", encrypted_infolist):
                with self.assertRaisesRegex(ValueError, "Encrypted ZIP entry refused"):
                    validate_zip(archive)
                with self.assertRaisesRegex(SystemExit, "Encrypted ZIP entry refused"):
                    extract_safe(archive, root / "out")
            self.assertFalse((root / "out").exists())

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "unsafe.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../outside.txt", "no")
            with self.assertRaisesRegex(ValueError, "Unsafe ZIP path"):
                validate_zip(archive)

    def test_extractor_rejects_path_traversal_before_creating_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "unsafe.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../outside.txt", "no")
            with self.assertRaisesRegex(SystemExit, "Unsafe ZIP path"):
                extract_safe(archive, destination)
            self.assertFalse(destination.exists())
            self.assertFalse((root / "outside.txt").exists())

    def test_extractor_rejects_symlink_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "link.zip"
            destination = root / "out"
            info = zipfile.ZipInfo("game/link")
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(info, "target")
            with self.assertRaisesRegex(SystemExit, "Symlink entry refused"):
                extract_safe(archive, destination)
            self.assertFalse(destination.exists())

    def test_extractor_keeps_using_its_snapshot_when_source_metadata_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "changing.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/1/1.json", "{}")

            def mutate_before_return(extracted_root, _archive_files):
                metadata = archive.stat()
                os.utime(archive, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 2_000_000_000))
                return extracted_root / "game"

            with patch("scripts.extract_instance.find_minecraft_root", side_effect=mutate_before_return):
                game_root = extract_safe(archive, destination)

            self.assertTrue(game_root.is_dir())
            self.assertEqual(
                (game_root / "versions" / "1" / "1.json").read_text(encoding="utf-8"),
                "{}",
            )
            self.assertTrue(archive.exists())
    def test_rejects_symlink_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "link.zip"
            info = zipfile.ZipInfo("game/link")
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(info, "target")
            with self.assertRaisesRegex(ValueError, "Symlink"):
                validate_zip(archive)

    def test_preflight_and_extractor_reject_special_and_mismatched_entry_types(self):
        cases = (
            ("game/fifo", 0o010644, b"special", "Unsupported special ZIP entry"),
            ("game/directory-mode", 0o040755, b"", "directory mode/name mismatch"),
            ("game/file-mode/", 0o100644, b"", "file mode/name mismatch"),
        )
        for name, unix_mode, payload, message in cases:
            with self.subTest(path=name), tempfile.TemporaryDirectory() as temp:
                root = pathlib.Path(temp)
                archive = root / "entry-type.zip"
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = unix_mode << 16
                with zipfile.ZipFile(archive, "w") as zf:
                    zf.writestr(info, payload)
                with self.assertRaisesRegex(ValueError, message):
                    validate_zip(archive)
                with self.assertRaisesRegex(SystemExit, message):
                    extract_safe(archive, root / "out")

    def test_preflight_and_extractor_reject_oversized_compressed_archives_before_parsing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "oversized.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("payload.bin", b"small")

            with patch("scripts.prepare.MAX_ARCHIVE_BYTES", 1):
                with patch(
                    "scripts.prepare.zipfile.ZipFile",
                    side_effect=AssertionError("preflight parsed an oversized archive"),
                ):
                    with self.assertRaisesRegex(ValueError, "compressed size limit"):
                        validate_zip(archive)

            with patch("scripts.prepare.MAX_ARCHIVE_BYTES", 1):
                with patch(
                    "scripts.extract_instance.zipfile.ZipFile",
                    side_effect=AssertionError("extractor parsed an oversized archive"),
                ):
                    with self.assertRaisesRegex(SystemExit, "compressed size limit"):
                        extract_safe(archive, root / "out")
            self.assertFalse((root / "out").exists())

    def test_preflight_rejects_too_many_zip_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "many.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("one.txt", b"1")
                zf.writestr("two.txt", b"2")
            with patch("scripts.prepare.MAX_ARCHIVE_ENTRIES", 1):
                with self.assertRaisesRegex(ValueError, "too many entries"):
                    validate_zip(archive)

    def test_preflight_accepts_exactly_65535_zip_entries(self):
        # CPython writes this valid boundary case without ZIP64; 0xFFFF is a
        # real entry count here, not proof that a ZIP64 record is missing.
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "65535-entries.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zf:
                for index in range(0xFFFF):
                    zf.writestr(f"entry-{index:05d}.bin", b"")
            with archive.open("rb") as stream:
                entries, _ = preflight_zip_stream(stream, archive)
            self.assertEqual(entries, 0xFFFF)

    def test_preflight_rejects_excessive_uncompressed_size(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "large.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("payload.bin", b"12345")
            with patch("scripts.prepare.MAX_TOTAL_UNCOMPRESSED_BYTES", 4):
                with self.assertRaisesRegex(ValueError, "total uncompressed size limit"):
                    validate_zip(archive)

    def test_preflight_rejects_oversized_single_member(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "member.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("payload.bin", b"12345")
            with patch("scripts.prepare.MAX_MEMBER_UNCOMPRESSED_BYTES", 4):
                with self.assertRaisesRegex(ValueError, "member exceeds"):
                    validate_zip(archive)

    def test_extractor_rejects_excessive_uncompressed_size(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "large.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", b"12345")
            with patch("scripts.extract_instance.MAX_TOTAL_UNCOMPRESSED_BYTES", 4):
                with self.assertRaisesRegex(SystemExit, "total uncompressed size limit"):
                    extract_safe(archive, root / "out")

    def test_extractor_rejects_too_many_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "many.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("one.txt", b"1")
                zf.writestr("two.txt", b"2")
            with patch("scripts.extract_instance.MAX_ARCHIVE_ENTRIES", 1):
                with self.assertRaisesRegex(SystemExit, "too many entries"):
                    extract_safe(archive, root / "out")

    def test_preflight_and_extractor_share_portable_path_limits(self):
        cases = (
            ("component-utf8", f"{'a' * 256}/payload.bin", "Unsafe ZIP path"),
            ("component-utf16", f"{'😀' * 128}/payload.bin", "Unsafe ZIP path"),
            ("path-bytes", "/".join(["a" * 228] * 18), "ZIP path exceeds portable path limits"),
            ("path-depth", "/".join(["a"] * 65), "ZIP path exceeds portable path limits"),
        )
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            for name, member, message in cases:
                with self.subTest(name=name):
                    archive = root / f"{name}.zip"
                    destination = root / f"out-{name}"
                    with zipfile.ZipFile(archive, "w") as zf:
                        zf.writestr(member, b"payload")

                    with self.assertRaisesRegex(ValueError, message):
                        validate_zip(archive)
                    with self.assertRaisesRegex(SystemExit, message):
                        extract_safe(archive, destination)
                    self.assertFalse(destination.exists())

    def test_extractor_preflights_all_entries_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "late-unsafe.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/safe.txt", b"safe")
                zf.writestr("../outside.txt", b"unsafe")
            with self.assertRaisesRegex(SystemExit, "Unsafe ZIP path"):
                extract_safe(archive, destination)
            self.assertFalse(destination.exists())
            self.assertFalse((destination / "game" / "safe.txt").exists())

    def test_extractor_rolls_back_files_after_midstream_read_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "partial.zip"
            destination = root / "out"
            destination.mkdir()
            sentinel = destination / "keep.txt"
            sentinel.write_text("pre-existing", encoding="utf-8")
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/a.bin", b"first payload")
                zf.writestr("game/b.bin", b"second payload")

            original_read = zipfile.ZipExtFile.read

            def fail_second_member(member, size=-1):
                if member.name == "game/b.bin":
                    raise zipfile.BadZipFile("simulated CRC/read failure")
                return original_read(member, size)

            with patch.object(zipfile.ZipExtFile, "read", fail_second_member):
                with self.assertRaisesRegex(zipfile.BadZipFile, "simulated CRC"):
                    extract_safe(archive, destination)

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "pre-existing")
            self.assertFalse((destination / "game").exists())
            self.assertEqual(list(destination.iterdir()), [sentinel])

    def test_extractor_rolls_back_partially_created_destination_on_mkdir_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "instance.zip"
            destination = root / "new" / "nested" / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")

            original_mkdir = pathlib.Path.mkdir

            def fail_after_creating_parents(path, *args, **kwargs):
                if path.resolve(strict=False) == destination.resolve(strict=False):
                    original_mkdir(path.parent, parents=True, exist_ok=True)
                    raise OSError("simulated destination mkdir failure")
                return original_mkdir(path, *args, **kwargs)

            with patch.object(pathlib.Path, "mkdir", fail_after_creating_parents):
                with self.assertRaisesRegex(OSError, "simulated destination mkdir"):
                    extract_safe(archive, destination)

            self.assertFalse(destination.exists())
            self.assertFalse((root / "new").exists())

    def test_extractor_rollback_preserves_parent_created_by_another_process(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "partial.zip"
            destination = root / "new" / "nested" / "out"
            foreign_parent = root / "new"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/a.bin", b"first payload")
                zf.writestr("game/b.bin", b"second payload")

            original_mkdir = pathlib.Path.mkdir
            original_read = zipfile.ZipExtFile.read
            raced = [False]

            def create_foreign_parent(path, *args, **kwargs):
                if path.resolve(strict=False) == destination.resolve(strict=False) and not raced[0]:
                    original_mkdir(foreign_parent)
                    raced[0] = True
                    return original_mkdir(path, *args, **kwargs)
                if path.resolve(strict=False) == foreign_parent.resolve(strict=False) and not raced[0]:
                    original_mkdir(path)
                    raced[0] = True
                    raise FileExistsError(path)
                return original_mkdir(path, *args, **kwargs)

            def fail_second_member(member, size=-1):
                if member.name == "game/b.bin":
                    raise zipfile.BadZipFile("simulated CRC/read failure")
                return original_read(member, size)

            with (
                patch.object(pathlib.Path, "mkdir", create_foreign_parent),
                patch.object(zipfile.ZipExtFile, "read", fail_second_member),
            ):
                with self.assertRaisesRegex(zipfile.BadZipFile, "simulated CRC"):
                    extract_safe(archive, destination)

            self.assertTrue(raced[0])
            self.assertTrue(foreign_parent.is_dir())
            self.assertEqual(list(foreign_parent.iterdir()), [])
            self.assertFalse(destination.exists())

    def test_extractor_removes_new_destination_after_midstream_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "partial.zip"
            destination = root / "new" / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/a.bin", b"first payload")
                zf.writestr("game/b.bin", b"second payload")

            original_read = zipfile.ZipExtFile.read

            def fail_second_member(member, size=-1):
                if member.name == "game/b.bin":
                    raise zipfile.BadZipFile("simulated CRC/read failure")
                return original_read(member, size)

            with patch.object(zipfile.ZipExtFile, "read", fail_second_member):
                with self.assertRaisesRegex(zipfile.BadZipFile, "simulated CRC"):
                    extract_safe(archive, destination)

            self.assertFalse(destination.exists())
            self.assertFalse((root / "new").exists())

    def test_extractor_rejects_symlink_destination_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "instance.zip"
            target = root / "redirected"
            target.mkdir()
            destination = root / "out"
            destination.symlink_to(target, target_is_directory=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
            with self.assertRaisesRegex(SystemExit, "symlink extraction destination"):
                extract_safe(archive, destination)
            self.assertEqual(list(target.iterdir()), [])

    def test_extractor_rejects_existing_symlink_inside_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "symlink-parent.zip"
            destination = root / "out"
            destination.mkdir()
            (destination / "real").mkdir()
            (destination / "game").symlink_to(destination / "real", target_is_directory=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/payload.txt", b"must not follow symlink")
            with self.assertRaisesRegex(SystemExit, "Existing symlink"):
                extract_safe(archive, destination)
            self.assertFalse((destination / "real" / "payload.txt").exists())

    def test_parent_swapped_after_check_cannot_redirect_write(self):
        # Simulates a concurrent junction/reparse point swap between the
        # preflight check and the file open. Works on POSIX (O_NOFOLLOW
        # path) and Windows (recheck path) because it mocks the link
        # detector instead of creating real junctions.
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "race.zip"
            destination = root / "out"
            destination.mkdir()
            (destination / "game").mkdir()
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/payload.txt", b"must stay inside")

            calls = [0]
            original = extract_instance._is_link_or_reparse_point

            def swap_after_check(path):
                if path.name == "game":
                    calls[0] += 1
                    # First check passes (no link yet); second check, right
                    # before the open, detects the swapped-in junction.
                    if calls[0] == 1:
                        return False
                    return True
                return original(path)

            with patch.object(extract_instance, "_is_link_or_reparse_point", swap_after_check):
                with self.assertRaises(SystemExit):
                    extract_safe(archive, destination)
            # The recheck must have blocked the write before any payload
            # file was created.
            self.assertFalse((destination / "game" / "payload.txt").exists())

    def test_extractor_refuses_encrypted_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "encrypted.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                info = zipfile.ZipInfo("game/payload.txt")
                info.flag_bits |= 0x1
                zf.writestr(info, b"encrypted")
            # ZIP writers may normalize unsupported encryption flags. Exercise the validator
            # through a patched ZipInfo flag to keep this test independent of a crypto backend.
            original = zipfile.ZipFile.infolist

            def encrypted_infolist(zf):
                entries = original(zf)
                entries[0].flag_bits |= 0x1
                return entries

            with patch.object(zipfile.ZipFile, "infolist", encrypted_infolist):
                with self.assertRaisesRegex(SystemExit, "Encrypted ZIP entry"):
                    extract_safe(archive, root / "out")

    def test_reparse_point_attribute_is_rejected_without_symlink_mode(self):
        metadata = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400)
        self.assertTrue(_metadata_is_link_or_reparse_point(metadata))

    @unittest.skipUnless(os.name == "nt", "Windows junction behavior is platform-specific")
    def test_extractor_rejects_windows_junctions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "junction.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/payload.txt", b"must not follow a junction")

            outside = root / "outside"
            outside.mkdir()
            destination_junction = root / "destination-junction"
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(destination_junction), str(outside)],
                capture_output=True,
                text=True,
            )
            if created.returncode != 0:
                self.skipTest(f"could not create a Windows directory junction: {created.stderr}")
            try:
                with self.assertRaisesRegex(SystemExit, "symlink extraction destination refused"):
                    extract_safe(archive, destination_junction)
                self.assertFalse((outside / "game").exists())
            finally:
                destination_junction.rmdir()

            destination = root / "out"
            destination.mkdir()
            real_directory = destination / "real"
            real_directory.mkdir()
            nested_junction = destination / "game"
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(nested_junction), str(real_directory)],
                capture_output=True,
                text=True,
            )
            if created.returncode != 0:
                self.skipTest(f"could not create a nested Windows junction: {created.stderr}")
            try:
                with self.assertRaisesRegex(SystemExit, "reparse point in extraction path"):
                    extract_safe(archive, destination)
                self.assertFalse((real_directory / "payload.txt").exists())
            finally:
                nested_junction.rmdir()

    def test_extracts_game_folder_without_changing_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "instance.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/assets/indexes/26.json", "{}")
            before = archive.read_bytes()
            game = extract_safe(archive, root / "unpacked")
            self.assertEqual(game, (root / "unpacked/game").resolve())
            self.assertEqual((game / "versions/26.3/26.3.json").read_text(), "{}")
            self.assertEqual(archive.read_bytes(), before)

    def test_extractor_does_not_use_preexisting_minecraft_root_for_new_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            destination = root / "out"
            stale_metadata = destination / "stale/versions/1.20/1.20.json"
            stale_metadata.parent.mkdir(parents=True)
            stale_metadata.write_text("{}", encoding="utf-8")
            archive = root / "notes.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("notes/readme.txt", "not a game")

            with self.assertRaisesRegex(SystemExit, "does not contain a Minecraft versions"):
                extract_safe(archive, destination)

            self.assertTrue(stale_metadata.is_file())
            self.assertFalse((destination / "notes/readme.txt").exists())

    def test_extractor_rejects_casefold_alias_in_existing_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            destination = root / "out"
            existing_game = destination / "Game"
            existing_game.mkdir(parents=True)
            sentinel = existing_game / "keep.txt"
            sentinel.write_text("preserve", encoding="utf-8")
            archive = root / "case-collision.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")

            with self.assertRaisesRegex(SystemExit, "Case-insensitive destination path collision"):
                extract_safe(archive, destination)

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve")
            self.assertEqual([child.name for child in destination.iterdir()], ["Game"])


    def test_rejects_unicode_canonical_file_parent_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "unicode-parent.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/caf\u00e9", b"file")
                zf.writestr("game/cafe\u0301/child.txt", b"child")
            with self.assertRaisesRegex(ValueError, "file/directory path collision"):
                validate_zip(archive)
            with self.assertRaisesRegex(SystemExit, "file/directory path collision"):
                extract_safe(archive, root / "out")

    def test_rejects_unicode_canonical_equivalent_path_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "unicode-collision.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/caf\u00e9.txt", b"composed")
                zf.writestr("game/cafe\u0301.txt", b"decomposed")
            with self.assertRaisesRegex(ValueError, "Case-insensitive ZIP path collision"):
                validate_zip(archive)

    def test_extractor_rejects_unicode_canonical_equivalent_path_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "unicode-collision.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/caf\u00e9.txt", b"composed")
                zf.writestr("game/cafe\u0301.txt", b"decomposed")
            with self.assertRaisesRegex(SystemExit, "Case-insensitive ZIP path collision"):
                extract_safe(archive, root / "out")

    def test_extractor_rejects_actual_member_size_above_declared_size(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "lying-size.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/payload.bin", b"payload larger than one byte")

            import io

            original_infolist = zipfile.ZipFile.infolist
            original_open = zipfile.ZipFile.open

            def undersized_infolist(instance):
                entries = original_infolist(instance)
                entries[0].file_size = 1
                return entries

            def expanded_open(instance, name, *args, **kwargs):
                if getattr(name, "filename", name) == "game/payload.bin":
                    return io.BytesIO(b"payload larger than one byte")
                return original_open(instance, name, *args, **kwargs)

            with (
                patch.object(zipfile.ZipFile, "infolist", undersized_infolist),
                patch.object(zipfile.ZipFile, "open", expanded_open),
            ):
                with self.assertRaisesRegex(SystemExit, "expands beyond its declared size"):
                    extract_safe(archive, destination)

            self.assertFalse(destination.exists())
            self.assertFalse((root / "game").exists())



    def test_preflight_rejects_oversized_standard_central_directory_before_zipfile(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "oversized-central-directory.zip"
            archive.write_bytes(
                struct.pack(
                    "<4s4H2LH",
                    b"PK\x05\x06",
                    0, 0, 0, 0,
                    MAX_CENTRAL_DIRECTORY_BYTES + 1,
                    0, 0,
                )
            )

            with patch.object(
                zipfile,
                "ZipFile",
                side_effect=AssertionError("central directory must be bounded before parsing"),
            ):
                with self.assertRaisesRegex(ValueError, "central directory exceeds the size limit"):
                    validate_zip(archive)


    def test_preflight_rejects_oversized_zip64_central_directory_before_zipfile(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "oversized-zip64-central-directory.zip"
            # Keep the fixture small: patch the limit and use a structurally
            # valid ZIP64 layout (central directory ends where the ZIP64
            # EOCD record begins), so zipfile's consistency checks pass and
            # our own size check is what rejects it.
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
            archive.write_bytes(central_directory + zip64_record + locator + end_record)

            with patch("scripts.prepare.MAX_CENTRAL_DIRECTORY_BYTES", 16):
                with archive.open("rb") as stream:
                    with self.assertRaisesRegex(ValueError, "central directory exceeds the size limit"):
                        preflight_zip_stream(stream, archive)


    def test_extractor_rejects_oversized_central_directory_before_zipfile(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "oversized-central-directory.zip"
            archive.write_bytes(
                struct.pack(
                    "<4s4H2LH",
                    b"PK\x05\x06",
                    0, 0, 0, 0,
                    MAX_CENTRAL_DIRECTORY_BYTES + 1,
                    0, 0,
                )
            )
            destination = root / "out"

            with patch.object(
                zipfile,
                "ZipFile",
                side_effect=AssertionError("extractor must preflight before ZIP parsing"),
            ):
                with self.assertRaisesRegex(SystemExit, "central directory exceeds the size limit"):
                    extract_safe(archive, destination)

            self.assertFalse(destination.exists())



    def test_validator_and_extractor_reject_symlink_archive_before_zip_parse(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "source.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
            alias = root / "alias.zip"
            try:
                alias.symlink_to(archive)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"symlinks are unavailable: {error}")

            with patch(
                "scripts.prepare.zipfile.ZipFile",
                side_effect=AssertionError("symlink source must be rejected before ZIP parsing"),
            ):
                with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
                    validate_zip(alias)
                with self.assertRaisesRegex(SystemExit, "regular non-symlink file"):
                    extract_safe(alias, root / "out")
            self.assertFalse((root / "out").exists())



    def test_extractor_reads_the_preflighted_snapshot_after_source_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "instance.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zf:
                zf.writestr("game/versions/26.3/26.3.json", "{}")
                zf.writestr("game/options.txt", "safe")
            destination = root / "out"
            original_open = extract_instance._open_bounded_zip

            @contextlib.contextmanager
            def mutate_source_after_preflight(path):
                with original_open(path) as validated:
                    before = archive.stat()
                    payload = bytearray(archive.read_bytes())
                    offset = payload.find(b"safe")
                    self.assertGreaterEqual(offset, 0)
                    payload[offset:offset + 4] = b"evil"
                    with archive.open("r+b") as stream:
                        stream.seek(0)
                        stream.write(payload)
                        stream.truncate()
                    # Match Windows identity semantics: same inode, size and restored mtime.
                    os.utime(archive, ns=(before.st_atime_ns, before.st_mtime_ns))
                    yield validated

            windows_identity = lambda metadata: (
                metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns
            )
            with patch.object(extract_instance, "_file_identity", side_effect=windows_identity):
                with patch.object(
                    extract_instance,
                    "_open_bounded_zip",
                    mutate_source_after_preflight,
                ):
                    game_root = extract_safe(archive, destination)

            self.assertEqual(
                (game_root / "options.txt").read_text(encoding="utf-8"),
                "safe",
            )
            self.assertEqual(
                (destination / "game" / "options.txt").read_text(encoding="utf-8"),
                "safe",
            )



if __name__ == "__main__":
    unittest.main()
