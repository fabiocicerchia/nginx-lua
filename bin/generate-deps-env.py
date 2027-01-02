#!/usr/bin/env python3
"""
Generate dependencies environment file for nginx-lua.

This script fetches the latest versions of all dependencies used in the nginx-lua
project and generates an environment file with version variables. It queries
the GitHub API to get the latest tags and commits.
"""

import hashlib
import os
import re
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests

import common
from deps_manifest import DEPENDENCIES


def github_api_headers():
    """Authenticate GitHub API calls when GITHUB_TOKEN is set: anonymous ones share a low rate limit per IP."""
    token = os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def compute_sha256(url):
    """Download a file and compute its SHA256 hash. Returns 'RECOMPUTE_REQUIRED' on failure."""
    try:
        resp = requests.get(url, timeout=60, stream=True, allow_redirects=True)
        resp.raise_for_status()
        h = hashlib.sha256()
        for chunk in resp.iter_content(chunk_size=8192):
            h.update(chunk)
        return h.hexdigest()
    except Exception as e:
        print(
            f"WARNING: Could not download {url} for SHA256 computation: {e}",
            file=sys.stderr,
        )
        return "RECOMPUTE_REQUIRED"


# The developers who sign nginx's source releases, from
# https://nginx.org/en/pgp_keys.html: arut, pluknet and thresh. A release signed by
# anyone else (sai's key, new in November 2026, included) stops the update until
# their key is reviewed and added:
#   gpg --export-options export-minimal --export <fingerprints> > this file
# The file does not follow nginx.org: thresh's key expires on 2027-05-17 unless it is
# exported again, and a key nginx withdraws has to be removed by hand.
NGINX_KEYRING = Path(__file__).resolve().parent / "nginx-release-keys.gpg"


def signed_sha256(url, keyring=NGINX_KEYRING):
    """SHA256 of a file whose detached signature (<url>.asc) a key in keyring made.

    Raises on a missing or bad signature: a checksum recorded from an unverified
    file would only prove that later downloads match the first one. Raises too when
    the archive holds another release than its name says: a signature covers the
    content, not the name, so an older signed release would pass.
    """
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, source in (("file.asc", f"{url}.asc"), ("file", url)):
            resp = requests.get(source, timeout=60)
            resp.raise_for_status()
            paths.append(Path(tmp) / name)
            paths[-1].write_bytes(resp.content)
        check = subprocess.run(  # nosec B603 B607 - fixed command, no shell
            ["gpgv", "--keyring", str(keyring), *map(str, paths)],
            capture_output=True,
            text=True,
            check=False,
        )
        if check.returncode != 0:
            raise RuntimeError(f"Signature check failed for {url}:\n{check.stderr}")
        release = url.rsplit("/", 1)[-1].removesuffix(".tar.gz")
        with tarfile.open(paths[-1]) as archive:
            folders = {name.split("/")[0] for name in archive.getnames()}
        if folders != {release}:
            raise RuntimeError(f"{url} holds {sorted(folders)}, not {release}")
        return hashlib.sha256(paths[-1].read_bytes()).hexdigest()


def nginx_checksums():
    """One SHA256_NGINX_<version> line per supported nginx version (dots as underscores)."""
    versions = common.load_supported_versions()
    lines = []
    for ver in dict.fromkeys((versions["nginx_mainline"], versions["nginx_stable"])):
        sha256 = signed_sha256(f"https://nginx.org/download/nginx-{ver}.tar.gz")
        lines.append(f"SHA256_NGINX_{ver.replace('.', '_')}={sha256}")
    return "\n".join(lines)


def github_owner_repo(repo_url):
    """Extract owner/repo from a GitHub URL."""
    parsed = urlparse(repo_url)
    parts = parsed.path.strip("/").split("/")
    return f"{parts[0]}/{parts[1]}"


def version_tuple(ver):
    """Parse a dotted version's leading numeric part into an int tuple.

    Ignores any trailing rc/RC/alpha/beta suffix, so "0.1.34rc2" and
    "0.1.34" both compare as (0, 1, 34) - used to check whether a
    non-prerelease tag has caught up to (or passed) a hand-pinned RC.
    """
    match = re.match(r"(\d+(?:\.\d+)*)", ver)
    if not match:
        raise ValueError(f"Could not parse a version number from {ver!r}")
    return tuple(int(part) for part in match.group(1).split("."))


MODULES_MANIFEST = (
    Path(__file__).resolve().parent.parent / "deps" / "modules" / "modules.yml"
)


def tracked_version(repo_url):
    """Return the version deps/modules/modules.yml pins a repository to (Dependabot keeps it current)."""
    owner_repo = github_owner_repo(repo_url)
    match = re.search(
        rf"uses:\s*{re.escape(owner_repo)}@(\S+)", MODULES_MANIFEST.read_text()
    )
    if not match:
        raise RuntimeError(f"No `uses: {owner_repo}@<ref>` line in {MODULES_MANIFEST}")
    return match.group(1).lstrip("v")


def get_resty_core_required_lua_module(tag):
    """Return the lua-nginx-module version that lua-resty-core <tag> pins to.

    lua-resty-core enforces an EXACT lua-nginx-module version via an
    `ngx.config.ngx_lua_version ~= NNNNN` check in resty/core/base.lua. The
    HTTP-subsystem number (e.g. 10029) encodes the required version as
    major*1000000 + minor*1000 + patch, i.e. 10029 -> 0.10.29. Tracking the
    latest tags of each library independently can desync them (lua-nginx-module
    may ship a stable release before its matching lua-resty-core does), so we
    derive the module version from resty-core to keep the pair consistent.
    """
    url = (
        "https://raw.githubusercontent.com/openresty/lua-resty-core/"
        f"v{tag}/lib/resty/core/base.lua"
    )
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()

    # The first `~= NNNNN` guard is the HTTP subsystem (ngx_http_lua_module).
    match = re.search(r"ngx_lua_version\s*~=\s*(\d+)", resp.text)
    if not match:
        raise RuntimeError(f"Could not find ngx_lua_version check in {url}")

    ver = int(match.group(1))
    major = ver // 1000000
    minor = (ver // 1000) % 1000
    patch = ver % 1000
    return f"{major}.{minor}.{patch}"


def get_resty_core_required_stream_lua_api_version(tag):
    """Return the ngx_stream_lua_version lua-resty-core <tag> pins to.

    Same exact-version lock as get_resty_core_required_lua_module(), but for
    the stream subsystem: resty/core/base.lua checks
    `ngx.config.ngx_lua_version ~= NNNNN` under `subsystem == 'stream'` (a
    raw ngx_stream_lua_version int, not the http subsystem's encoded
    major*1e6+minor*1e3+patch number - stream-lua-nginx-module doesn't
    version its releases that way).
    """
    url = (
        "https://raw.githubusercontent.com/openresty/lua-resty-core/"
        f"v{tag}/lib/resty/core/base.lua"
    )
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()

    match = re.search(
        r"subsystem == 'stream'.*?ngx_lua_version\s*~=\s*(\d+)", resp.text, re.S
    )
    if not match:
        raise RuntimeError(f"Could not find stream ngx_lua_version check in {url}")

    return int(match.group(1))


def get_stream_lua_commit_for_api_version(required_version):
    """Return the newest stream-lua-nginx-module commit at ngx_stream_lua_version
    == required_version.

    The module bumps src/api/ngx_stream_lua_api.h's #define in its own commits
    (e.g. "bumped api version to 18"), so the commit tracking the *latest*
    fixes at our required version is the parent of whichever commit bumps the
    define to required_version + 1. Auto-tracking the latest commit on the
    default branch (as for other is_commit deps) desyncs from whatever
    ngx_stream_lua_version lua-resty-core actually requires - this is the
    stream-subsystem equivalent of get_resty_core_required_lua_module().
    """
    owner_repo = "openresty/stream-lua-nginx-module"
    api_path = "src/api/ngx_stream_lua_api.h"
    resp = requests.get(
        f"https://api.github.com/repos/{owner_repo}/commits",
        params={"path": api_path, "per_page": 100},
        headers=github_api_headers(),
        timeout=30,
    )
    resp.raise_for_status()
    header_commits = resp.json()

    def api_version_at(sha):
        raw = requests.get(
            f"https://raw.githubusercontent.com/{owner_repo}/{sha}/{api_path}",
            timeout=30,
        )
        raw.raise_for_status()
        m = re.search(r"ngx_stream_lua_version\s+(\d+)", raw.text)
        if not m:
            raise RuntimeError(
                f"Could not find ngx_stream_lua_version in {sha}:{api_path}"
            )
        return int(m.group(1))

    # If the most recent commit on ngx_stream_lua_api.h is at the required
    # version, fetch the latest commit on the default branch to include any
    # other bugfixes, security patches, etc.
    if header_commits and api_version_at(header_commits[0]["sha"]) == required_version:
        return get_latest_commit(f"https://github.com/{owner_repo}")

    for commit in header_commits:
        sha = commit["sha"]
        if api_version_at(sha) == required_version + 1:
            parents = commit.get("parents", [])
            if not parents:
                raise RuntimeError(
                    f"Commit {sha} bumping to {required_version + 1} has no parent"
                )
            return parents[0]["sha"]

    raise RuntimeError(
        f"Could not find the commit bumping ngx_stream_lua_version to "
        f"{required_version + 1} (needed to pin the commit before it)"
    )


def get_latest_commit(repo_url, path=""):
    """Latest commit on a GitHub repository's default branch, or the latest to touch path."""
    owner_repo = github_owner_repo(repo_url)
    url = f"https://api.github.com/repos/{owner_repo}/commits"
    params = {"per_page": 1, "path": path}
    resp = requests.get(url, params=params, headers=github_api_headers(), timeout=30)
    resp.raise_for_status()

    commits = resp.json()
    if commits:
        return commits[0]["sha"]

    return ""


def load_template():
    """Load the template file."""
    template_path = Path(__file__).parent / "templates" / "deps-env.template"

    if not template_path.exists():
        print(f"Error: Template file not found: {template_path}")
        sys.exit(1)

    with open(template_path, "r") as f:
        return f.read()


def main():
    """Main function to generate dependencies environment file."""

    # Load template
    template = load_template()

    # Dependency list (repo, tarball URL pattern, ...) lives in deps_manifest.py,
    # shared with generate-fossa-deps.py so both stay in sync.
    deps = [
        (dep["key"], dep["repo_url"], dep["is_commit"], dep["tarball_pattern"])
        for dep in DEPENDENCIES
    ]

    template_vars = {
        "sha256_nginx": nginx_checksums(),
        "ver_openresty_patches": get_latest_commit(
            "https://github.com/openresty/openresty", "patches/nginx"
        ),
    }

    # lua-resty-core pins lua-nginx-module to an exact version (see
    # get_resty_core_required_lua_module), so resolve resty-core first and
    # derive the module version from it instead of fetching each library's
    # latest tag independently - that desyncs them whenever lua-nginx-module
    # ships a stable release before its matching lua-resty-core does.
    #
    # Dependabot skips RC tags in deps/modules/modules.yml, which would pin us to v0.1.32
    # indefinitely - lua-resty-core hasn't cut a non-RC release since, and its
    # own newer tags (v0.1.33+) are all RC-only. VERIFIED_RESTY_CORE_RC is a
    # floor, not a permanent override: OpenResty's own official v1.31.9.1
    # bundle ships this exact lua-resty-core release (see
    # openresty.org/en/changelog-1031009.html), paired with the RC
    # lua-nginx-module v0.10.32rc8 - de-risked by running in OpenResty's own
    # numbered production release, not just an isolated upstream RC tag. The
    # moment lua-resty-core cuts a real tag at or past this version, prefer
    # that one automatically - only fall back to the verified RC while
    # nothing non-RC has caught up yet. Bump VERIFIED_RESTY_CORE_RC by hand
    # when an even newer RC gets the same treatment (ships in an official
    # OpenResty release) ahead of its own next stable tag.
    VERIFIED_RESTY_CORE_RC = "0.1.35rc3"
    latest_stable_resty_core = tracked_version(
        "https://github.com/openresty/lua-resty-core"
    )
    if version_tuple(latest_stable_resty_core) >= version_tuple(VERIFIED_RESTY_CORE_RC):
        resty_core_ver = latest_stable_resty_core
        print(
            f"lua-resty-core: using stable tag {resty_core_ver} "
            f"(caught up to verified RC pin {VERIFIED_RESTY_CORE_RC})",
            file=sys.stderr,
        )
    else:
        resty_core_ver = VERIFIED_RESTY_CORE_RC
        print(
            f"lua-resty-core: latest stable tag is {latest_stable_resty_core}, "
            f"still behind verified RC pin {VERIFIED_RESTY_CORE_RC} - using the RC",
            file=sys.stderr,
        )
    pinned_lua_nginx_module = get_resty_core_required_lua_module(resty_core_ver)
    # If the required lua-nginx-module version has no stable tag yet, use the
    # RC bundled in OpenResty v1.31.9.1 instead. The RC must be for the same
    # patch version as the required one: version_tuple() drops the rc suffix,
    # so 0.10.32rc8 and 0.10.32 both compare as (0, 10, 32).
    VERIFIED_LUA_NGINX_MODULE_RC = "0.10.32rc8"
    latest_stable_lua_nginx_module = tracked_version(
        "https://github.com/openresty/lua-nginx-module"
    )
    if version_tuple(latest_stable_lua_nginx_module) < version_tuple(
        pinned_lua_nginx_module
    ) and version_tuple(VERIFIED_LUA_NGINX_MODULE_RC) == version_tuple(
        pinned_lua_nginx_module
    ):
        pinned_lua_nginx_module = VERIFIED_LUA_NGINX_MODULE_RC
    print(
        f"lua-resty-core {resty_core_ver} pins lua-nginx-module to "
        f"{pinned_lua_nginx_module}",
        file=sys.stderr,
    )

    # Same lock as lua-nginx-module above, for the stream subsystem.
    required_stream_api_version = get_resty_core_required_stream_lua_api_version(
        resty_core_ver
    )
    pinned_stream_lua = get_stream_lua_commit_for_api_version(
        required_stream_api_version
    )
    print(
        f"lua-resty-core {resty_core_ver} pins ngx_stream_lua_version to "
        f"{required_stream_api_version} -> commit {pinned_stream_lua}",
        file=sys.stderr,
    )

    for name, repo_url, is_commit, tarball_pattern in deps:
        print(f"Fetching version for {name}...", file=sys.stderr)
        if name == "lua_resty_core":
            # NOT tracked_version(): Dependabot skips RC tags and would emit the
            # stable 0.1.32 while lua_nginx_module below is derived from
            # resty_core_ver - a pair that fails every resty test at runtime.
            ver = resty_core_ver
        elif name == "lua_nginx_module":
            ver = pinned_lua_nginx_module
        elif name == "openresty_streamlua":
            ver = pinned_stream_lua
        else:
            ver = tracked_version(repo_url)

        template_vars[f"ver_{name}"] = ver

        # Compute SHA256 hash of the tarball
        tarball_url = tarball_pattern.format(ver=ver)
        print(f"  Computing SHA256 for {tarball_url}...", file=sys.stderr)
        sha256 = compute_sha256(tarball_url)
        template_vars[f"sha256_{name}"] = sha256
        print(f"  {name} v{ver}: {sha256}", file=sys.stderr)

    # The pair below is what actually breaks at runtime when it desyncs
    # (every resty test bails with "ngx_http_lua_module X required"), and it
    # desyncs silently - fail the nightly here instead of in the image build.
    emitted_pin = get_resty_core_required_lua_module(
        template_vars["ver_lua_resty_core"]
    )
    # Numeric compare: 0.10.32rc8 satisfies a 0.10.32 requirement.
    if version_tuple(emitted_pin) != version_tuple(
        template_vars["ver_lua_nginx_module"]
    ):
        raise RuntimeError(
            f"version pair desync: lua-resty-core "
            f"{template_vars['ver_lua_resty_core']} requires lua-nginx-module "
            f"{emitted_pin}, but {template_vars['ver_lua_nginx_module']} is pinned"
        )

    # Format template with versions and hashes
    output = template.format(**template_vars)

    # Print the result
    print(output)


if __name__ == "__main__":
    main()
