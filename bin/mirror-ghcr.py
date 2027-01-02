#!/usr/bin/env python3
"""
Mirror the published multi-arch manifest lists from Docker Hub to GHCR.

Only the default distro (alpine) is mirrored — GHCR is a secondary channel,
not a full replica of Docker Hub.

Runs after make bundle-alpine has published the manifest lists, and copies
them with `docker buildx imagetools create`, which points every tag at the very
same manifest list (both architectures) in the destination registry. Tags come from common.generate_tags(), so the
GHCR tag set can never drift from the one Docker Hub received.

Cosign signatures are not copied by imagetools — the caller signs the
mirrored index separately (see `make sign-manifest`).
"""

import argparse
import common
import docker_ops

GHCR_REPO = "ghcr.io/fabiocicerchia/nginx-lua/nginx-lua"


def tag_name(image_ref):
    """Strip the repository prefix from a full image reference."""
    return image_ref.split(":", 1)[1]


def mirror_images(nginx_version, os_distro, os_version, dry_run=False):
    """Copy every tag of one (nginx_version, distro) pair to GHCR.

    They all point at the same manifest list, so it is read from Docker Hub once.
    Only the full version tag copies it. The others are added on GHCR, where its
    layers then are: given every tag at once, imagetools uploads the layers for each
    of them in parallel and GHCR refuses the burst (429, 2000 requests a minute).
    """
    tags = common.generate_tags(nginx_version, os_distro, os_version)
    source = f"{common.IMAGE_REPO}:{nginx_version}-{os_distro}{os_version}"
    mirrored = f"{GHCR_REPO}:{tag_name(source)}"
    others = [f"{GHCR_REPO}:{tag_name(tag)}" for tag in tags if tag != source]

    steps = [([mirrored], source)]
    if others:
        steps.append((others, mirrored))

    for targets, origin in steps:
        tag_args = " ".join(f"-t {target}" for target in targets)
        cmd = f"{docker_ops.DOCKER_IMAGETOOLS_CREATE} {tag_args} {origin}"
        if dry_run:
            print(cmd)
        elif docker_ops.run_with_retry(cmd) != 0:
            print(f"FATAL: Failed to mirror {origin} to {', '.join(targets)}")
            return 1

    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Mirror nginx-lua images from Docker Hub to GHCR"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the commands that would run without touching any registry",
    )
    args = parser.parse_args()

    versions = common.load_supported_versions()

    common.for_mainline_and_stable(
        mirror_images, versions, common.DEFAULT_DISTRO, args.dry_run
    )


if __name__ == "__main__":
    main()
