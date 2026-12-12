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


if __name__ == "__main__":
    unittest.main()
