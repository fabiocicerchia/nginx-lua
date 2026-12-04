# The nginx stable release nginx-lua builds (even minor: 1.30.x, 1.32.x, ...).
#
# This file is a version manifest, not a build: nothing runs `docker build` on
# it. Dependabot (docker ecosystem) raises the tag below, and
# bin/generate-supported-versions.py copies it into supported_versions as
# nginx_stable. See deps/README.md.
#
# It has a directory of its own, apart from nginx-mainline, because Dependabot
# applies ignore rules per image name: the rule that keeps this track off the
# odd minors must not also apply to mainline.

FROM nginx:1.30.8
