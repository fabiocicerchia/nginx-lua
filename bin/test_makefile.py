#!/usr/bin/env python3
"""Checks for src/Makefile's download rules (run: python3 bin/test_makefile.py)."""

import hashlib
import re
import shutil
import subprocess  # nosec B404
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = b"nginx source"
SHA256 = hashlib.sha256(ARCHIVE).hexdigest()


class NginxChecksumTest(unittest.TestCase):
    """nginx is only ever built from an archive with a known checksum."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copy(ROOT / "src" / "Makefile", self.dir)
        (self.dir / ".env.dist").write_text(f"SHA256_NGINX_1_2_3={SHA256}\n")
        (self.dir / "archive").write_bytes(ARCHIVE)
        (self.dir / "test.mk").write_text(
            "include Makefile\nfetch:\n"
            f"\t$(call secure_download,file://{self.dir}/archive,"
            f"{self.dir}/out,${{SHA256_NGINX}})\n"
        )

    def fetch(self, *variables):
        """Run the download with these variables in the environment, as Docker does."""
        return subprocess.run(  # nosec B603 B607 - fixed command, no shell
            ["env", *variables, "make", "-s", "-f", "test.mk", "fetch"],
            cwd=self.dir,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_pinned_version(self):
        """A version in .env.dist needs nothing else, and an empty argument is no argument."""
        self.assertEqual(self.fetch("VER_NGINX=1.2.3", "SHA256_NGINX=").returncode, 0)

    def test_pin_wins_over_the_argument(self):
        """The build argument cannot replace a checksum from .env.dist."""
        self.assertEqual(
            self.fetch("VER_NGINX=1.2.3", "SHA256_NGINX=bad").returncode, 0
        )

    def test_other_version_with_its_checksum(self):
        """Any other version builds when its checksum is given."""
        self.assertEqual(
            self.fetch("VER_NGINX=9.9.9", f"SHA256_NGINX={SHA256}").returncode, 0
        )

    def test_other_version_with_a_wrong_checksum(self):
        """A wrong checksum stops the build."""
        result = self.fetch("VER_NGINX=9.9.9", "SHA256_NGINX=bad")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checksum mismatch", result.stdout)

    def test_other_version_without_a_checksum(self):
        """No checksum stops the build and leaves no archive behind."""
        result = self.fetch("VER_NGINX=9.9.9")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no SHA256 checksum pinned", result.stdout)
        self.assertFalse((self.dir / "out").exists())


class VersionArgumentTest(unittest.TestCase):
    """A VER_* build argument is what gets built, with its own checksum."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copy(ROOT / "src" / "Makefile", self.dir)
        (self.dir / ".env.dist").write_text("VER_NJS=1.0\nSHA256_NJS=pinned\n")
        (self.dir / "test.mk").write_text(
            "include Makefile\nshow:\n\t@echo '$(VER_NJS) $(SHA256_NJS)'\n"
        )

    def used(self, *variables):
        """The version and checksum used with these variables in the environment."""
        return subprocess.run(  # nosec B603 B607 - fixed command, no shell
            ["env", *variables, "make", "-s", "-f", "test.mk", "show"],
            cwd=self.dir,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()

    def test_default(self):
        """The Dockerfile's own values, the same as the pins, change nothing."""
        self.assertEqual(self.used(), ["1.0", "pinned"])
        self.assertEqual(self.used("VER_NJS=1.0", "SHA256_NJS="), ["1.0", "pinned"])

    def test_pin_wins_over_the_checksum_argument(self):
        """A checksum alone cannot replace the pinned one."""
        self.assertEqual(
            self.used("VER_NJS=1.0", "SHA256_NJS=other"), ["1.0", "pinned"]
        )

    def test_other_version(self):
        """Another version comes with its own checksum, never with the pinned one."""
        self.assertEqual(self.used("VER_NJS=2.0", "SHA256_NJS=other"), ["2.0", "other"])
        self.assertEqual(self.used("VER_NJS=2.0", "SHA256_NJS="), ["2.0"])

    def test_every_version_argument_has_a_checksum_argument(self):
        """Docker drops an argument the Dockerfile does not name."""
        for dockerfile in (ROOT / "src").glob("Dockerfile.*"):
            args = re.findall(r"^ARG (VER|SHA256)_(\w+)=", dockerfile.read_text(), re.M)
            names = {
                kind: {n for k, n in args if k == kind} for kind in ("VER", "SHA256")
            }
            self.assertEqual(names["VER"], names["SHA256"], dockerfile.name)


class RootDockerfileTest(unittest.TestCase):
    """CI does not build the root Dockerfile, so check what it relies on."""

    def test_its_nginx_version_has_a_checksum(self):
        """It builds against src/, so its version has to be one src/.env.dist pins."""
        version = re.search(
            r"^ARG VER_NGINX=(\S+)", (ROOT / "Dockerfile").read_text(), re.M
        )
        name = f"SHA256_NGINX_{version[1].replace('.', '_')}"
        pins = (ROOT / "src" / ".env.dist").read_text()
        self.assertRegex(pins, rf"(?m)^{name}=[0-9a-f]{{64}}$")


if __name__ == "__main__":
    unittest.main()
