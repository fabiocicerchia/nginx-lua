#!/usr/bin/env python3
"""
Generate dependencies environment file for nginx-lua.

The version of every dependency is chosen in deps/modules/modules.yml, the
manifest Dependabot keeps current. This script turns that manifest into the
environment file image builds consume, adding what Dependabot cannot work out:

  - the SHA256 of each source archive;
  - the lua-resty-core / lua-nginx-module / stream-lua-nginx-module versions,
    which have to match each other exactly (see main()).

A SHA256 is only computed for a version that changed. A version already in
src/.env.dist keeps the hash pinned there, so an upstream tag that moved (or an
archive GitHub serves differently) fails the image build, which verifies it,
instead of being re-pinned silently by an unrelated update. Set
DEPS_ENV_REHASH=1 to hash every archive again.

The file is printed to standard output; progress and warnings go to standard
error. Standard library only, so it runs on a bare Python.
"""

import functools
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from deps_manifest import DEPENDENCIES
from tracked_versions import ManifestError, module_versions

GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"

STREAM_LUA_REPO = "openresty/stream-lua-nginx-module"
STREAM_LUA_API_HEADER = "src/api/ngx_stream_lua_api.h"

# The file this script's output replaces (see generate-deps-env in the
# Makefile, which writes to a temporary file first, so it is still intact here).
PINNED_ENV_FILE = Path(__file__).resolve().parent.parent / "src" / ".env.dist"
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _open(url, timeout):
    """Open an HTTPS URL, authenticating GitHub API calls when a token is available.

    GITHUB_TOKEN (or GH_TOKEN) only raises the API rate limit: everything read
    here is public. It is sent to api.github.com alone, as an unredirected
    header so that it never follows a redirect to another host.
    """
    if not url.startswith("https://"):
        raise ValueError(f"Refusing to fetch a non-HTTPS URL: {url}")

    request = urllib.request.Request(url)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and url.startswith(f"{GITHUB_API}/"):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(request, timeout=timeout)  # nosec B310 - https only, checked above


def fetch_text(url, timeout=30):
    """Return the body of a URL as text."""
    with _open(url, timeout) as response:
        return response.read().decode("utf-8")


def fetch_json(url, params, timeout=30):
    """Return the decoded JSON body of a URL queried with the given parameters."""
    return json.loads(fetch_text(f"{url}?{urllib.parse.urlencode(params)}", timeout))


def compute_sha256(url, attempts=3):
    """Download a file and compute its SHA256 hash. Returns 'RECOMPUTE_REQUIRED' on failure."""
    for attempt in range(1, attempts + 1):
        try:
            h = hashlib.sha256()
            with _open(url, timeout=60) as resp:
                for chunk in iter(lambda: resp.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()
        except Exception as e:
            print(
                f"WARNING: Could not download {url} for SHA256 computation: {e}",
                file=sys.stderr,
            )
            # A 4xx will not get better: the archive is not there.
            gone = isinstance(e, urllib.error.HTTPError) and e.code < 500
            if gone or attempt == attempts:
                break
            time.sleep(2 * attempt)
    return "RECOMPUTE_REQUIRED"


def read_pinned_hashes(path=PINNED_ENV_FILE):
    """Return {key: (version, sha256)} for every dependency pinned in an env file.

    key is the lowercase name used in deps_manifest.py (VER_<KEY.upper()>).
    Only a dependency with both a VER_ line and a well-formed SHA256_ line
    counts: a RECOMPUTE_REQUIRED placeholder, or a missing file, pins nothing.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}

    values = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if sep:
            values[name.strip()] = value.strip()

    pinned = {}
    for name, version in values.items():
        if not name.startswith("VER_"):
            continue
        suffix = name.removeprefix("VER_")
        sha256 = values.get(f"SHA256_{suffix}", "")
        if version and _SHA256.fullmatch(sha256):
            pinned[suffix.lower()] = (version, sha256)
    return pinned


def github_owner_repo(repo_url):
    """Extract owner/repo from a GitHub URL."""
    parsed = urllib.parse.urlparse(repo_url)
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


@functools.lru_cache(maxsize=None)
def get_resty_core_base_lua(tag):
    """Return (url, source) of resty/core/base.lua at lua-resty-core <tag>."""
    url = f"{GITHUB_RAW}/openresty/lua-resty-core/v{tag}/lib/resty/core/base.lua"
    return url, fetch_text(url)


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
    url, base_lua = get_resty_core_base_lua(tag)

    # The first `~= NNNNN` guard is the HTTP subsystem (ngx_http_lua_module).
    match = re.search(r"ngx_lua_version\s*~=\s*(\d+)", base_lua)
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
    url, base_lua = get_resty_core_base_lua(tag)

    match = re.search(
        r"subsystem == 'stream'.*?ngx_lua_version\s*~=\s*(\d+)", base_lua, re.S
    )
    if not match:
        raise RuntimeError(f"Could not find stream ngx_lua_version check in {url}")

    return int(match.group(1))


def get_stream_lua_api_version_at(sha):
    """Return the ngx_stream_lua_version stream-lua-nginx-module defines at a commit."""
    url = f"{GITHUB_RAW}/{STREAM_LUA_REPO}/{sha}/{STREAM_LUA_API_HEADER}"
    m = re.search(r"ngx_stream_lua_version\s+(\d+)", fetch_text(url))
    if not m:
        raise RuntimeError(
            f"Could not find ngx_stream_lua_version in {sha}:{STREAM_LUA_API_HEADER}"
        )
    return int(m.group(1))


def resolve_stream_lua_commit(tracked_commit, required_version):
    """Return the stream-lua-nginx-module commit to ship.

    deps/modules/modules.yml pins a commit that Dependabot moves to the head of
    the default branch. That commit ships as long as it is at the
    ngx_stream_lua_version lua-resty-core requires, which makes the output a
    function of the manifest alone. Once the branch has moved to another API
    version the tracked commit cannot ship, and the newest commit that can is
    looked up instead (get_stream_lua_commit_for_api_version).
    """
    tracked_version = get_stream_lua_api_version_at(tracked_commit)
    if tracked_version == required_version:
        return tracked_commit

    print(
        f"stream-lua-nginx-module: tracked commit {tracked_commit} is at "
        f"ngx_stream_lua_version {tracked_version}, lua-resty-core requires "
        f"{required_version} - looking up the newest commit at {required_version}",
        file=sys.stderr,
    )
    commit = get_stream_lua_commit_for_api_version(required_version)
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise RuntimeError(f"Unexpected stream-lua-nginx-module commit id: {commit!r}")

    found_version = get_stream_lua_api_version_at(commit)
    if found_version != required_version:
        raise RuntimeError(
            f"stream-lua-nginx-module commit {commit} is at ngx_stream_lua_version "
            f"{found_version}, not the required {required_version}"
        )
    return commit


def get_stream_lua_commit_for_api_version(required_version):
    """Return the newest stream-lua-nginx-module commit at ngx_stream_lua_version
    == required_version.

    The module bumps src/api/ngx_stream_lua_api.h's #define in its own commits
    (e.g. "bumped api version to 18"), so the commit tracking the *latest*
    fixes at our required version is the parent of whichever commit moves the
    define away from it. Auto-tracking the latest commit on the default branch
    (as for other is_commit deps) desyncs from whatever ngx_stream_lua_version
    lua-resty-core actually requires - this is the stream-subsystem equivalent
    of get_resty_core_required_lua_module().
    """
    # Commits that touched the header, newest first.
    header_commits = fetch_json(
        f"{GITHUB_API}/repos/{STREAM_LUA_REPO}/commits",
        {"path": STREAM_LUA_API_HEADER, "per_page": 100},
    )

    # Walk back to the newest header commit still at the required version. The
    # header commit after it is the one that changed the version, so its parent
    # is the last commit that can ship. (Not "the parent of a commit at
    # required_version + 1": the header can be edited again after a bump.)
    following = None
    for commit in header_commits:
        if get_stream_lua_api_version_at(commit["sha"]) == required_version:
            if following is None:
                # Still the current API version: take the latest commit on the
                # default branch to include any other bugfixes, security
                # patches, etc.
                return get_latest_commit(f"https://github.com/{STREAM_LUA_REPO}")
            parents = following.get("parents", [])
            if not parents:
                raise RuntimeError(
                    f"Commit {following['sha']} moving ngx_stream_lua_version away "
                    f"from {required_version} has no parent"
                )
            return parents[0]["sha"]
        following = commit

    raise RuntimeError(
        f"Could not find a stream-lua-nginx-module commit at ngx_stream_lua_version "
        f"{required_version} in the history of {STREAM_LUA_API_HEADER}"
    )


def get_latest_commit(repo_url):
    """Get the latest commit SHA from a GitHub repository's default branch via API."""
    owner_repo = github_owner_repo(repo_url)
    commits = fetch_json(f"{GITHUB_API}/repos/{owner_repo}/commits", {"per_page": 1})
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
    deps = [(dep["key"], dep["tarball_pattern"]) for dep in DEPENDENCIES]

    # The version of each one is tracked in deps/modules/modules.yml, where
    # Dependabot raises it.
    try:
        tracked = module_versions()
    except ManifestError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    template_vars = {}

    # Hashes already pinned for a version are kept (see the module docstring).
    if os.environ.get("DEPS_ENV_REHASH"):
        print("DEPS_ENV_REHASH is set: hashing every archive again", file=sys.stderr)
        pinned_hashes = {}
    else:
        pinned_hashes = read_pinned_hashes()

    # lua-resty-core pins lua-nginx-module to an exact version (see
    # get_resty_core_required_lua_module), so resolve resty-core first and
    # derive the module version from it instead of taking each library's
    # tracked tag independently - that desyncs them whenever lua-nginx-module
    # ships a stable release before its matching lua-resty-core does.
    #
    # The manifest only follows stable tags (Dependabot skips release
    # candidates), which would pin us to v0.1.32 indefinitely - lua-resty-core
    # hasn't cut a non-RC release since, and its own newer tags (v0.1.33+) are
    # all RC-only. VERIFIED_RESTY_CORE_RC is a floor, not a permanent
    # override: OpenResty's own official v1.31.9.1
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
    latest_stable_resty_core = tracked["lua_resty_core"]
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
    latest_stable_lua_nginx_module = tracked["lua_nginx_module"]
    if (
        version_tuple(latest_stable_lua_nginx_module) < version_tuple(pinned_lua_nginx_module)
        and version_tuple(VERIFIED_LUA_NGINX_MODULE_RC) == version_tuple(pinned_lua_nginx_module)
    ):
        pinned_lua_nginx_module = VERIFIED_LUA_NGINX_MODULE_RC
    print(
        f"lua-resty-core {resty_core_ver} pins lua-nginx-module to "
        f"{pinned_lua_nginx_module}",
        file=sys.stderr,
    )

    # Same lock as lua-nginx-module above, for the stream subsystem.
    required_stream_api_version = get_resty_core_required_stream_lua_api_version(resty_core_ver)
    pinned_stream_lua = resolve_stream_lua_commit(
        tracked["openresty_streamlua"], required_stream_api_version
    )
    print(
        f"lua-resty-core {resty_core_ver} pins ngx_stream_lua_version to "
        f"{required_stream_api_version} -> commit {pinned_stream_lua}",
        file=sys.stderr,
    )

    for name, tarball_pattern in deps:
        print(f"Resolving version for {name}...", file=sys.stderr)
        if name == "lua_resty_core":
            # NOT the tracked tag: that is the newest stable one and would
            # emit 0.1.32 while lua_nginx_module below is derived from
            # resty_core_ver - a pair that fails every resty test at runtime.
            ver = resty_core_ver
        elif name == "lua_nginx_module":
            ver = pinned_lua_nginx_module
        elif name == "openresty_streamlua":
            ver = pinned_stream_lua
        else:
            ver = tracked[name]

        template_vars[f"ver_{name}"] = ver

        tarball_url = tarball_pattern.format(ver=ver)
        pinned_ver, pinned_sha256 = pinned_hashes.get(name, (None, None))
        if pinned_ver == ver:
            # Unchanged version: keep the hash the build already verifies against.
            print(f"  Keeping the SHA256 pinned for {ver}", file=sys.stderr)
            sha256 = pinned_sha256
        else:
            # Compute SHA256 hash of the tarball
            print(f"  Computing SHA256 for {tarball_url}...", file=sys.stderr)
            sha256 = compute_sha256(tarball_url)
        template_vars[f"sha256_{name}"] = sha256
        print(f"  {name} v{ver}: {sha256}", file=sys.stderr)

    # The pair below is what actually breaks at runtime when it desyncs
    # (every resty test bails with "ngx_http_lua_module X required"), and it
    # desyncs silently - fail the update here instead of in the image build.
    emitted_pin = get_resty_core_required_lua_module(template_vars["ver_lua_resty_core"])
    # Numeric compare: 0.10.32rc8 satisfies a 0.10.32 requirement.
    if version_tuple(emitted_pin) != version_tuple(template_vars["ver_lua_nginx_module"]):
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
