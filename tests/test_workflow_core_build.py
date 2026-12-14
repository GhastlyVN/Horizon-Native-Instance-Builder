import json
import pathlib
import subprocess
import sys
import tempfile
import unittest


class CoreBuildWorkflowTests(unittest.TestCase):
    def test_core_client_is_built_by_its_workspace_bin(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("cargo build --locked --release --bin horizon-client", workflow)
        self.assertNotIn("-p horizon-client --bin horizon-client", workflow)

    def test_native_mod_build_passes_only_known_profile_names(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        command = next(
            line for line in workflow.splitlines()
            if "native-build input/mods-latest-unpacked" in line
        )
        self.assertIn("--trust-native-code", command)
        # Nightly f1bb66f's Profile enum has only `optimized`; a stale name
        # like `performance` makes clap reject the whole build.
        self.assertNotIn("--profile performance", command)

    def test_own_release_mods_replace_the_registry_and_reject_legacy_hnmod(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("mods_release_tag:", workflow)
        self.assertIn(
            "if: ${{ inputs.mods_release_tag == '' && inputs.include_native_mods != false }}",
            workflow,
        )
        self.assertIn(
            "if: ${{ inputs.mods_release_tag == '' && inputs.include_native_mods == false }}",
            workflow,
        )
        self.assertIn('gh release download "$TAG"', workflow)
        self.assertIn("--pattern \"$ASSET_PATTERN\"", workflow)
        # A legacy bundle must stop the build with repackaging advice, not fall
        # through to a silently mod-less core-only build.
        self.assertIn("-name '*.hnmod'", workflow)
        self.assertIn("Repackage the sources as an .hmod", workflow)


    def test_native_mod_runtime_libraries_are_collected_and_loaded(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        # The prebuilt-game build is a thin client: its SDK libraries must travel
        # beside the executable, or the Ubuntu smoke test's `ldd` finds nothing.
        self.assertIn('VERSION_DIR="$(dirname "$candidate")"', workflow)
        self.assertIn("-name '*.so*'", workflow)
        self.assertIn("-name '*.dll'", workflow)
        self.assertIn("native-mod-packages", workflow)
        self.assertIn('find native-runtime -maxdepth 1 -type f', workflow)
        self.assertIn("LD_LIBRARY_PATH=/runtime", workflow)


    def test_native_build_matrix_is_driven_by_the_resolved_release(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("outputs:\n      matrix: ${{ steps.targets.outputs.matrix }}", workflow)
        self.assertIn("matrix: ${{ fromJSON(needs.validate.outputs.matrix) }}", workflow)
        self.assertIn("build_targets:", workflow)

    def test_build_is_manual_only(self):
        # A push cannot supply the instance ZIP every build needs, so a push
        # trigger can only produce red runs; tests run in validate.yml instead.
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("workflow_dispatch:", triggers)
        self.assertNotIn("push:", triggers)

    def test_core_only_registry_report_is_valid_json(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        run = next(
            line.strip() for line in workflow.splitlines()
            if 'write_text(json.dumps({"schema": 1, "horizon_commit"' in line
        )
        command = run.split("python -c '", 1)[1].rsplit("'", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            report = pathlib.Path(tmp, "build-report")
            report.mkdir()
            report.joinpath("horizon-commit.txt").write_text("abc1234\n")
            subprocess.run([sys.executable, "-c", command], cwd=tmp, check=True)
            data = json.loads(report.joinpath("registry-mods.json").read_text())
        self.assertEqual(data["selected"], [])
        self.assertEqual(data["horizon_commit"], "abc1234")


if __name__ == "__main__":
    unittest.main()
