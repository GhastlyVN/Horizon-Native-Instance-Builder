import unittest

from scripts.download_minecraft import _metadata_entry, _pin_metadata_entry


class PinnedMetadataTests(unittest.TestCase):
    def test_pin_replaces_the_manifest_republish(self):
        sha1 = "4fe1aa1ef8da1cb95c5bad1fb98890ca56dd8ca3"
        versions = [{"id": "26.3", "url": "https://example.invalid/new.json", "sha1": "0" * 40, "size": 123}]
        _pin_metadata_entry("26.3", versions, sha1)
        entry = _metadata_entry("26.3", versions)
        self.assertEqual(entry["sha1"], sha1)
        self.assertEqual(
            entry["url"],
            f"https://piston-meta.mojang.com/v1/packages/{sha1}/26.3.json",
        )
        self.assertNotIn("size", entry)

    def test_pin_requires_a_full_sha1(self):
        with self.assertRaises(ValueError):
            _pin_metadata_entry("26.3", [{"id": "26.3"}], "not-a-sha1")


if __name__ == "__main__":
    unittest.main()
