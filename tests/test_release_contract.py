from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ReleaseContractTests(unittest.TestCase):
    def test_panel_version_is_161(self):
        source = (ROOT / "xfpanel" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "1.6.1"', source)

    def test_installer_pins_factor_070_and_official_checksums(self):
        source = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn('FACTOR_VERSION="0.7.0"', source)
        for name in ("FACTOR_SHA_AMD64", "FACTOR_SHA_ARM64"):
            match = re.search(rf'{name}="([0-9a-f]{{64}})"', source)
            self.assertIsNotNone(match, name)
        self.assertIn('sha256sum "$pkg"', source)
        self.assertIn('scripts/update.sh', source)
        self.assertIn('scripts/install.sh', source)
        self.assertIn('restore_factor_snapshot', source)

    def test_old_engine_bundle_is_not_present(self):
        vendor = ROOT / "vendor"
        self.assertFalse(any(vendor.glob("xui-factor_v0.6.0_*.tar.gz")))

    def test_dashboard_health_check_requires_070_and_doctor(self):
        source = (ROOT / "scripts" / "xfp.sh").read_text(encoding="utf-8")
        self.assertIn('XFP_FACTOR_MIN_VERSION="0.7.0"', source)
        self.assertIn('factor_engine_health_check', source)
        self.assertIn('"$XFP_FACTOR_BIN" --config "$XFP_FACTOR_CONFIG" doctor', source)

    def test_verified_amd64_engine_archive_is_bundled(self):
        archive = ROOT / "vendor" / "xui-factor_v0.7.0_linux_amd64.tar.gz"
        self.assertTrue(archive.is_file(), "the full source release must include the AMD64 engine")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual(digest, "c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3")
        with tarfile.open(archive, "r:gz") as tf:
            names = set(tf.getnames())
        self.assertIn("xui-factor_v0.7.0_linux_amd64/xui-factor", names)
        self.assertIn("xui-factor_v0.7.0_linux_amd64/VERSION", names)

    def test_staged_fresh_install_uses_engine_070_and_preserves_config(self):
        with tempfile.TemporaryDirectory(prefix="xfp-stage-install-") as stage:
            conf_dir = Path(stage) / "etc" / "xui-factor"
            conf_dir.mkdir(parents=True)
            config = {"database_backend": "sqlite", "database_path": "/custom/path/x-ui.db", "poll_interval": "9s"}
            (conf_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
            env = dict(os.environ, DESTDIR=stage)
            proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--yes", "--no-web"],
                                  cwd=str(ROOT), env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            binary = Path(stage) / "usr" / "local" / "bin" / "xui-factor"
            self.assertTrue(binary.is_file())
            version = subprocess.run([str(binary), "version"], text=True, capture_output=True, timeout=10)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("XuiFactor 0.7.0", version.stdout)
            self.assertEqual(json.loads((conf_dir / "config.json").read_text(encoding="utf-8")), config)
            self.assertTrue((Path(stage) / "etc" / "systemd" / "system" / "xui-factor.service").is_file())

    def test_staged_upgrade_from_060_preserves_custom_config(self):
        with tempfile.TemporaryDirectory(prefix="xfp-stage-upgrade-") as stage:
            bin_dir = Path(stage) / "usr" / "local" / "bin"
            bin_dir.mkdir(parents=True)
            old = bin_dir / "xui-factor"
            old.write_text("#!/bin/sh\necho 'XuiFactor 0.6.0'\n", encoding="utf-8")
            old.chmod(0o755)
            unit_dir = Path(stage) / "etc" / "systemd" / "system"
            unit_dir.mkdir(parents=True)
            (unit_dir / "xui-factor.service").write_text("[Unit]\nDescription=old engine\n", encoding="utf-8")
            conf_dir = Path(stage) / "etc" / "xui-factor"
            conf_dir.mkdir(parents=True)
            config = {"database_backend": "sqlite", "database_path": "/srv/custom/x-ui.db", "poll_interval": "11s"}
            (conf_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
            env = dict(os.environ, DESTDIR=stage)
            proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--yes", "--no-web"],
                                  cwd=str(ROOT), env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            version = subprocess.run([str(old), "version"], text=True, capture_output=True, timeout=10)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("XuiFactor 0.7.0", version.stdout)
            self.assertEqual(json.loads((conf_dir / "config.json").read_text(encoding="utf-8")), config)



if __name__ == "__main__":
    unittest.main()
