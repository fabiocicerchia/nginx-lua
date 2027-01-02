#!/usr/bin/env python3
"""Smoke check for mirror-ghcr.py (run: python3 bin/test_mirror_ghcr.py)."""

import importlib.util
import os
import sys
import unittest
from unittest import mock

BIN = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BIN)

_spec = importlib.util.spec_from_file_location(
    "mirror_ghcr", os.path.join(BIN, "mirror-ghcr.py")
)
if _spec is None or _spec.loader is None:
    raise ImportError("cannot load mirror-ghcr.py")
mirror_ghcr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mirror_ghcr)

TAGS = ["fabiocicerchia/nginx-lua:1.2", "fabiocicerchia/nginx-lua:1.2.3-alpine3"]
GHCR = "ghcr.io/fabiocicerchia/nginx-lua/nginx-lua"


@mock.patch.object(mirror_ghcr.common, "generate_tags", return_value=TAGS)
class MirrorImagesTest(unittest.TestCase):
    @mock.patch.object(mirror_ghcr.docker_ops, "run_command", return_value=[0, ""])
    def test_copies_once_then_tags_the_copy(self, run, _tags):
        self.assertEqual(mirror_ghcr.mirror_images("1.2.3", "alpine", "3"), 0)
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [
                f"docker buildx imagetools create -t {GHCR}:1.2.3-alpine3"
                " fabiocicerchia/nginx-lua:1.2.3-alpine3",
                f"docker buildx imagetools create -t {GHCR}:1.2 {GHCR}:1.2.3-alpine3",
            ],
        )

    @mock.patch.object(mirror_ghcr.docker_ops.time, "sleep")
    @mock.patch.object(mirror_ghcr.docker_ops, "run_command", return_value=[1, ""])
    def test_a_failed_copy_is_not_tagged(self, run, _sleep, _tags):
        self.assertEqual(mirror_ghcr.mirror_images("1.2.3", "alpine", "3"), 1)
        self.assertEqual(len({call.args[0] for call in run.call_args_list}), 1)


if __name__ == "__main__":
    unittest.main()
