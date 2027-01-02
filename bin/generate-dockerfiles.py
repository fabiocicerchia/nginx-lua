#!/usr/bin/env python3
"""
Generate Dockerfiles for nginx-lua Docker images.

This script automates the creation of Dockerfiles for all supported nginx versions
and operating system distributions. It generates both mainline and stable nginx
versions for each supported OS distribution.
"""

import shutil
import common


def main():
    versions = common.load_supported_versions()

    for os_distro in common.get_supported_os():
        common.setup_dockerfile(
            versions["nginx_mainline"], os_distro, versions[os_distro]
        )

    for os_distro in common.get_supported_os():
        common.setup_dockerfile(
            versions["nginx_stable"], os_distro, versions[os_distro]
        )

    # The root Dockerfile is mainline on the default distro. It builds against
    # src/, which has a checksum for the supported nginx versions only.
    default = common.DEFAULT_DISTRO
    shutil.copyfile(
        common.get_dockerfile_path(
            versions["nginx_mainline"], default, versions[default]
        ),
        "./Dockerfile",
    )


if __name__ == "__main__":
    main()
