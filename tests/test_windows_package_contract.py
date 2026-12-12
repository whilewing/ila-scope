"""Windows v2 launcher/staging contracts, without running Windows or hardware."""
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class WindowsPackageContractTests(unittest.TestCase):
    def test_packaged_launcher_uses_a_generic_profile_and_last_selection(self):
        source = (ROOT / "packaging/windows/Start_ILA_Scope.cmd").read_text(encoding="utf-8")
        self.assertIn("profiles\\ila_profile.yaml", source)
        self.assertIn("--remember-profile", source)

    def test_generic_template_is_v2_and_requires_explicit_configuration(self):
        path = ROOT / "packaging/windows/ila_profile.yaml"
        self.assertTrue(path.is_file(), "Generic v2 startup template is missing")
        profile = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(profile["schema_version"], 2)
        self.assertTrue(profile["setup_required"])
        self.assertGreater(profile["ila_sample_rate_hz"], 0)
        self.assertNotIn("fs_hz", profile)


if __name__ == "__main__":
    unittest.main()
