import pathlib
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


if __name__ == "__main__":
    unittest.main()
