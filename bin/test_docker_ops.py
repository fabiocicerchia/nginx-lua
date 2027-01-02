#!/usr/bin/env python3
"""Checks for publishing manifests (run: python3 bin/test_docker_ops.py)."""

import subprocess  # nosec B404
import unittest
from unittest import mock

import docker_ops

REPO = "fabiocicerchia/nginx-lua"


@mock.patch.object(docker_ops.time, "sleep")
@mock.patch.object(
    docker_ops.common,
    "generate_tags",
    return_value=[f"{REPO}:1.2", f"{REPO}:1.2.3-debian9"],
)
class BundleImagesTest(unittest.TestCase):
    def test_one_call_publishes_every_tag(self, _tags, _sleep):
        with mock.patch.object(docker_ops, "run_command", return_value=[0, ""]) as run:
            self.assertEqual(docker_ops.bundle_images("1.2.3", "debian", "9"), 0)
        run.assert_called_once_with(
            f"docker buildx imagetools create -t {REPO}:1.2 -t {REPO}:1.2.3-debian9"
            f" {REPO}:1.2.3-debian9-amd64 {REPO}:1.2.3-debian9-arm64v8",
            True,
            subprocess.STDOUT,
        )

    def test_recovers_from_a_refusal(self, _tags, sleep):
        with mock.patch.object(
            docker_ops, "run_command", side_effect=[[1, ""], [0, ""]]
        ):
            self.assertEqual(docker_ops.bundle_images("1.2.3", "debian", "9"), 0)
        sleep.assert_called_once_with(docker_ops.RETRY_DELAYS[0])

    def test_a_permanent_refusal_is_not_retried(self, _tags, sleep):
        refused = [1, "ERROR: unauthorized: incorrect username or password"]
        with mock.patch.object(docker_ops, "run_command", return_value=refused):
            self.assertEqual(docker_ops.bundle_images("1.2.3", "debian", "9"), 1)
        sleep.assert_not_called()

    def test_error_messages_are_part_of_the_output(self, _tags, _sleep):
        command = "sh -c 'echo refused >&2; exit 3'"
        self.assertEqual(
            docker_ops.run_command(command, False, subprocess.STDOUT), [3, "refused\n"]
        )

    def test_gives_up_with_the_failure(self, _tags, sleep):
        with mock.patch.object(docker_ops, "run_command", return_value=[1, ""]) as run:
            self.assertEqual(docker_ops.bundle_images("1.2.3", "debian", "9"), 1)
        self.assertEqual(run.call_count, len(docker_ops.RETRY_DELAYS) + 1)
        self.assertEqual(sleep.call_count, len(docker_ops.RETRY_DELAYS))


if __name__ == "__main__":
    unittest.main()
