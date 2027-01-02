#!/usr/bin/env python3
"""Checks for recording nginx's checksum (run: python3 bin/test_generate_deps_env.py)."""

import hashlib
import importlib.util
import io
import subprocess  # nosec B404
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location(
    "generate_deps_env", Path(__file__).with_name("generate-deps-env.py")
)
if _spec is None or _spec.loader is None:
    raise ImportError("cannot load generate-deps-env.py")
generate_deps_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate_deps_env)


def release(folder):
    """A .tar.gz with one file in this folder."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.addfile(tarfile.TarInfo(f"{folder}/configure"))
    return buffer.getvalue()


ARCHIVE = release("nginx-1.2.3")
URL = "https://nginx.example/nginx-1.2.3.tar.gz"


class SignedSha256Test(unittest.TestCase):
    """A checksum is recorded only for a file a trusted key signed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.gpg(
            "--passphrase",
            "",
            "--quick-gen-key",
            "Test <t@example.com>",
            "ed25519",
            "sign",
        )
        self.addCleanup(
            subprocess.run,
            ["gpgconf", "--homedir", str(self.home), "--kill", "all"],
            check=False,
        )
        self.keyring = self.home / "trusted.gpg"
        self.keyring.write_bytes(self.gpg("--export"))
        self.signature = self.gpg("--armor", "--detach-sign", data=ARCHIVE)

    def gpg(self, *args, data=b""):
        """Run gpg in the test's own home and return what it wrote."""
        command = ["gpg", "--homedir", str(self.home), "--batch", "--quiet", *args]
        return subprocess.run(  # nosec B603 - fixed command, no shell
            command, input=data, capture_output=True, check=True
        ).stdout

    def sha256_of(self, archive, keyring):
        """signed_sha256() of a server that sends this archive and the real signature."""
        files = {URL: archive, f"{URL}.asc": self.signature}
        with mock.patch.object(
            generate_deps_env.requests,
            "get",
            side_effect=lambda url, **_: mock.Mock(content=files[url]),
        ):
            return generate_deps_env.signed_sha256(URL, keyring)

    def test_signed_archive(self):
        """The signed archive's own checksum comes back."""
        self.assertEqual(
            self.sha256_of(ARCHIVE, self.keyring), hashlib.sha256(ARCHIVE).hexdigest()
        )

    def test_altered_archive(self):
        """An archive changed after signing is refused."""
        with self.assertRaisesRegex(RuntimeError, "Signature check failed"):
            self.sha256_of(ARCHIVE + b"!", self.keyring)

    def test_another_release(self):
        """An older release is refused under a new name, though its signature is good."""
        older = release("nginx-1.0.0")
        self.signature = self.gpg("--armor", "--detach-sign", data=older)
        with self.assertRaisesRegex(RuntimeError, "not nginx-1.2.3"):
            self.sha256_of(older, self.keyring)

    def test_unknown_signer(self):
        """A valid signature by a key that is not nginx's is refused."""
        with self.assertRaisesRegex(RuntimeError, "Signature check failed"):
            self.sha256_of(ARCHIVE, generate_deps_env.NGINX_KEYRING)


if __name__ == "__main__":
    unittest.main()
