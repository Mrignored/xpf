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
ENGINE_VERSION = "0.8.0"


def make_fake_engine_package(parent: Path) -> tuple[Path, str]:
    """Create a tiny, non-production engine archive for installer staging tests only."""
    package = parent / f"xui-factor_v{ENGINE_VERSION}_linux_amd64"
    (package / "scripts").mkdir(parents=True)
    (package / "config").mkdir()
    (package / "systemd").mkdir()
    (package / "docs").mkdir()
    binary = package / "xui-factor"
    binary.write_text(
        "#!/bin/sh\n"
        "case \"${1:-}\" in\n"
        "  version|--version) echo 'XuiFactor 0.8.0' ;;\n"
        "  --config) shift; [ \"${1:-}\" = '--config' ] && shift; echo 'XuiFactor 0.8.0' ;;\n"
        "  doctor) echo 'doctor: ok' ;;\n"
        "  *) echo 'XuiFactor 0.8.0 test fixture' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    (package / "VERSION").write_text(ENGINE_VERSION + "\n", encoding="utf-8")
    (package / "README.md").write_text("Test fixture only.\n", encoding="utf-8")
    (package / "LICENSE").write_text("Test fixture only.\n", encoding="utf-8")
    (package / "config" / "config.json").write_text("{}\n", encoding="utf-8")
    (package / "docs" / "OPERATIONS.md").write_text("Test fixture only.\n", encoding="utf-8")
    (package / "systemd" / "xui-factor.service").write_text(
        "[Unit]\nDescription=Test XuiFactor\n\n[Service]\n"
        "ExecStart=/usr/local/bin/xui-factor --config /etc/xui-factor/config.json run\n",
        encoding="utf-8",
    )
    install_script = package / "scripts" / "install.sh"
    install_script.write_text(
        "#!/bin/sh\nset -eu\n"
        "ROOT=${DESTDIR:-}\n"
        "HERE=$(CDPATH= cd -- \"$(dirname -- \"$0\")/..\" && pwd)\n"
        "install -D -m 0755 \"$HERE/xui-factor\" \"$ROOT/usr/local/bin/xui-factor\"\n"
        "ln -sfn xui-factor \"$ROOT/usr/local/bin/factor\"\n"
        "install -D -m 0644 \"$HERE/systemd/xui-factor.service\" \"$ROOT/etc/systemd/system/xui-factor.service\"\n"
        "mkdir -p \"$ROOT/usr/local/share/xui-factor/docs\" \"$ROOT/etc/xui-factor\"\n"
        "cp \"$HERE/README.md\" \"$ROOT/usr/local/share/xui-factor/README.md\"\n"
        "cp \"$HERE/LICENSE\" \"$ROOT/usr/local/share/xui-factor/LICENSE\"\n"
        "cp \"$HERE/VERSION\" \"$ROOT/usr/local/share/xui-factor/VERSION\"\n"
        "cp \"$HERE/docs/OPERATIONS.md\" \"$ROOT/usr/local/share/xui-factor/docs/OPERATIONS.md\"\n"
        "if [ ! -f \"$ROOT/etc/xui-factor/config.json\" ]; then install -m 0600 \"$HERE/config/config.json\" \"$ROOT/etc/xui-factor/config.json\"; fi\n",
        encoding="utf-8",
    )
    install_script.chmod(0o755)
    update_script = package / "scripts" / "update.sh"
    update_script.write_text(
        "#!/bin/sh\nset -eu\nexec \"$(dirname -- \"$0\")/install.sh\" \"$@\"\n",
        encoding="utf-8",
    )
    update_script.chmod(0o755)
    for name in ("uninstall.sh", "installer-common.sh"):
        f = package / "scripts" / name
        f.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        f.chmod(0o755)
    archive = parent / f"xui-factor_v{ENGINE_VERSION}_linux_amd64.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(package, arcname=package.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    return archive, digest


class ReleaseContractTests(unittest.TestCase):
    def test_panel_version_is_162(self):
        source = (ROOT / "xfpanel" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "1.6.2"', source)

    def test_installer_pins_factor_080_and_verifies_published_checksum(self):
        source = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn('FACTOR_VERSION="0.8.0"', source)
        self.assertIn('XUI_FACTOR_REPO:-Mrignored/XuiFactor', source)
        self.assertIn('xui-factor_v${FACTOR_VERSION}_linux_${arch}.tar.gz.sha256', source)
        self.assertIn('sha256sum "$pkg"', source)
        self.assertIn('scripts/update.sh', source)
        self.assertIn('scripts/install.sh', source)
        self.assertIn('restore_factor_snapshot', source)

    def test_dashboard_health_check_requires_080_and_doctor(self):
        source = (ROOT / "scripts" / "xfp.sh").read_text(encoding="utf-8")
        self.assertIn('XFP_FACTOR_MIN_VERSION="0.8.0"', source)
        self.assertIn('factor_engine_health_check', source)
        self.assertIn('"$XFP_FACTOR_BIN" --config "$XFP_FACTOR_CONFIG" doctor', source)

    def test_stale_engine_is_not_bundled(self):
        vendor = ROOT / "vendor"
        self.assertFalse(any(vendor.glob("xui-factor_v0.6.0_*.tar.gz")))
        self.assertFalse(any(vendor.glob("xui-factor_v0.7.0_*.tar.gz")))

    def test_staged_fresh_install_uses_engine_080_and_preserves_config(self):
        with tempfile.TemporaryDirectory(prefix="xfp-stage-install-") as stage:
            stage_path = Path(stage)
            archive, digest = make_fake_engine_package(stage_path)
            conf_dir = stage_path / "etc" / "xui-factor"
            conf_dir.mkdir(parents=True)
            config = {"database_backend": "sqlite", "database_path": "/custom/path/x-ui.db", "poll_interval": "9s"}
            (conf_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
            env = dict(os.environ, DESTDIR=stage, XFP_FACTOR_PACKAGE=str(archive), XFP_FACTOR_SHA256=digest)
            proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--yes", "--no-web"],
                                  cwd=str(ROOT), env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            binary = stage_path / "usr" / "local" / "bin" / "xui-factor"
            self.assertTrue(binary.is_file())
            version = subprocess.run([str(binary), "version"], text=True, capture_output=True, timeout=10)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("XuiFactor 0.8.0", version.stdout)
            self.assertEqual(json.loads((conf_dir / "config.json").read_text(encoding="utf-8")), config)
            self.assertTrue((stage_path / "etc" / "systemd" / "system" / "xui-factor.service").is_file())

    def test_staged_upgrade_from_060_preserves_custom_config(self):
        with tempfile.TemporaryDirectory(prefix="xfp-stage-upgrade-") as stage:
            stage_path = Path(stage)
            archive, digest = make_fake_engine_package(stage_path)
            bin_dir = stage_path / "usr" / "local" / "bin"
            bin_dir.mkdir(parents=True)
            old = bin_dir / "xui-factor"
            old.write_text("#!/bin/sh\necho 'XuiFactor 0.6.0'\n", encoding="utf-8")
            old.chmod(0o755)
            unit_dir = stage_path / "etc" / "systemd" / "system"
            unit_dir.mkdir(parents=True)
            (unit_dir / "xui-factor.service").write_text("[Unit]\nDescription=old engine\n", encoding="utf-8")
            conf_dir = stage_path / "etc" / "xui-factor"
            conf_dir.mkdir(parents=True)
            config = {"database_backend": "sqlite", "database_path": "/srv/custom/x-ui.db", "poll_interval": "11s"}
            (conf_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
            env = dict(os.environ, DESTDIR=stage, XFP_FACTOR_PACKAGE=str(archive), XFP_FACTOR_SHA256=digest)
            proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--yes", "--no-web"],
                                  cwd=str(ROOT), env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            version = subprocess.run([str(old), "version"], text=True, capture_output=True, timeout=10)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("XuiFactor 0.8.0", version.stdout)
            self.assertEqual(json.loads((conf_dir / "config.json").read_text(encoding="utf-8")), config)


if __name__ == "__main__":
    unittest.main()
