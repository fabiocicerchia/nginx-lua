#!/usr/bin/env python3
"""
Write supported_versions from the image versions tracked under deps/.

The nginx and base image versions this project builds are chosen in three
Dockerfile-shaped manifests that Dependabot keeps current:

    deps/nginx-mainline/Dockerfile   -> nginx_mainline
    deps/nginx-stable/Dockerfile     -> nginx_stable
    deps/distros/Dockerfile          -> one line per distribution

This script copies them into supported_versions, the file the Makefile, the CI
configuration and the other bin/ scripts read. It makes no network request:
the same manifests always give the same file.
"""

import sys

from tracked_versions import REPO_ROOT, ManifestError, supported_versions

SUPPORTED_VERSIONS_FILE = REPO_ROOT / "supported_versions"


def main():
    """Regenerate supported_versions, leaving it untouched if a manifest is rejected."""
    try:
        versions = supported_versions()
    except ManifestError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        print(f"{SUPPORTED_VERSIONS_FILE.name} was left unchanged.", file=sys.stderr)
        sys.exit(1)

    content = "".join(f"{name}={version}\n" for name, version in versions.items())
    SUPPORTED_VERSIONS_FILE.write_text(content, encoding="utf-8")

    print("Generated supported versions:")
    print(content)


if __name__ == "__main__":
    main()
