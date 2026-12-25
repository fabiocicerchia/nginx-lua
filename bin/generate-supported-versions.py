#!/usr/bin/env python3
"""
Write supported_versions from the versions tracked in deps/ (kept current by Dependabot):

    deps/nginx-mainline/Dockerfile   -> nginx_mainline
    deps/nginx-stable/Dockerfile     -> nginx_stable
    deps/distros/Dockerfile          -> one line per distribution
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FROM_LINE = re.compile(r"^FROM\s+([^:\s]+):(\S+)", re.MULTILINE)


def image_tags(manifest):
    """Return {image: tag} for the FROM lines of deps/<manifest>/Dockerfile."""
    return dict(
        FROM_LINE.findall((REPO_ROOT / "deps" / manifest / "Dockerfile").read_text())
    )


def main():
    versions = {
        "nginx_mainline": image_tags("nginx-mainline")["nginx"],
        "nginx_stable": image_tags("nginx-stable")["nginx"],
        **image_tags("distros"),
    }
    # The images are built on almalinux:<release>-<date>; deps/ follows its "-minimal-" twin.
    versions["almalinux"] = versions["almalinux"].replace("-minimal-", "-")

    content = "".join(f"{name}={version}\n" for name, version in versions.items())
    (REPO_ROOT / "supported_versions").write_text(content)
    print("Generated supported versions:")
    print(content)


if __name__ == "__main__":
    main()
