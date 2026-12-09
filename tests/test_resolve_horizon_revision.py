import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.resolve_horizon_revision import (
    UPSTREAM_REPOSITORY,
    fetch_tag,
    main,
    tag_api,
)


def gitlab_tag(name="nightly", commit="a" * 40, created="2026-11-22T14:54:23.000+00:00"):
    return {
        "name": name,
        "message": "",
        "target": commit,
        "commit": {"id": commit, "created_at": created, "title": "Test nightly"},
    }


class ResolveHorizonRevisionTests(unittest.TestCase):
    def test_defaults_to_upstream_gitlab(self):
        self.assertEqual(
            tag_api(UPSTREAM_REPOSITORY),
            "https://gitlab.com/api/v4/projects/horizon-rust%2Fhorizon/repository/tags/",
        )

    def test_custom_repository_is_used_and_recorded(self):
        response = io.BytesIO(json.dumps(gitlab_tag()).encode())
        with mock.patch("scripts.resolve_horizon_revision.open_url", return_value=response) as opened:
            tag = fetch_tag("nightly", "GhastlyVN/horizon")
        opened.assert_called_once_with(
            "https://gitlab.com/api/v4/projects/GhastlyVN%2Fhorizon/repository/tags/nightly"
        )
        self.assertEqual(tag["repository"], "GhastlyVN/horizon")
        self.assertEqual(tag["install_tag"], "nightly-2026-11-22-aaaaaaa")

    def test_dated_nightly_tag_is_supported(self):
        response = io.BytesIO(json.dumps(gitlab_tag("nightly-2026-11-20", "b" * 40)).encode())
        with mock.patch("scripts.resolve_horizon_revision.open_url", return_value=response):
            tag = fetch_tag("nightly-2026-11-20", "horizon-rust/horizon")
        self.assertEqual(tag["tag"], "nightly-2026-11-20")

    def test_invalid_repository_is_rejected_before_network(self):
        with mock.patch("scripts.resolve_horizon_revision.open_url") as opened:
            with self.assertRaisesRegex(ValueError, "OWNER/REPO"):
                fetch_tag("nightly", "horizon")
        opened.assert_not_called()

    def test_missing_immutable_commit_is_refused(self):
        response = io.BytesIO(json.dumps({"name": "nightly", "target": "short"}).encode())
        with mock.patch("scripts.resolve_horizon_revision.open_url", return_value=response):
            with self.assertRaisesRegex(ValueError, "immutable 40-character commit"):
                fetch_tag("nightly", "horizon-rust/horizon")

    def test_main_writes_repository_to_report(self):
        response = io.BytesIO(json.dumps(gitlab_tag()).encode())
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "commit.txt"
            report = Path(temp) / "nightly.json"
            argv = [
                "resolve", "--repository", "GhastlyVN/horizon", "--ref", "nightly",
                "--output", str(output), "--report", str(report),
            ]
            with mock.patch("scripts.resolve_horizon_revision.open_url", return_value=response):
                with mock.patch("sys.argv", argv):
                    main()
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["repository"], "GhastlyVN/horizon")
            self.assertEqual(output.read_text(encoding="ascii"), "a" * 40 + "\n")

    def test_workflow_exposes_the_optional_source_repository_input(self):
        workflow = (
            Path(__file__).resolve().parents[1] / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        block = workflow.split("horizon_source_repository:", 1)[1].split("include_native_mods:", 1)[0]
        self.assertIn("blank = upstream horizon-rust/horizon", block)
        self.assertIn('default: ""', block)
        self.assertIn('required: false', block)
        self.assertIn('--repository "$HORIZON_SOURCE_REPOSITORY"', workflow)
        self.assertIn("gitlab.com/${HORIZON_SOURCE_REPOSITORY}.git", workflow)


if __name__ == "__main__":
    unittest.main()
