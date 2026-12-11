#!/usr/bin/env python3
"""Tests for the deps/ manifests and the generators that read them.

Covers tracked_versions.py (what counts as an acceptable manifest), the
version decisions generate-deps-env.py makes on top of it, and the manifests
committed under deps/. No network: every upstream lookup is replaced.

Run with: python3 bin/test_tracked_versions.py
"""

import contextlib
import importlib.util
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BIN_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN_DIR))

import common  # noqa: E402
import tracked_versions as tv  # noqa: E402
from deps_manifest import DEPENDENCIES  # noqa: E402

_spec = importlib.util.spec_from_file_location("generate_deps_env", BIN_DIR / "generate-deps-env.py")
deps_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deps_env)

DISTROS_OK = """\
# a comment
FROM almalinux:10.3-minimal-20261116
FROM alpine:3.24.4
FROM amazonlinux:2023.12.20261120.0
FROM debian:13.8
FROM fedora:45
FROM ubuntu:26.04
"""


class ManifestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def manifest(self, text, name="Dockerfile"):
        path = Path(self._tmp.name) / name
        path.write_text(text, encoding="utf-8")
        return path


class ReadImageTagsTest(ManifestCase):
    def test_reads_one_tag_per_image_and_skips_comments(self):
        path = self.manifest("# header\n\nFROM nginx:1.31.10\n  # indented comment\nFROM alpine:3.24.4\n")
        self.assertEqual(tv.read_image_tags(path), {"nginx": "1.31.10", "alpine": "3.24.4"})

    def test_rejects_anything_that_is_not_a_plain_tagged_from_line(self):
        for line in (
            "FROM nginx",  # no tag
            "FROM nginx:1.31.10@sha256:" + "a" * 64,  # digest
            "FROM nginx:1.31.10 AS base",  # stage name
            "FROM ${ARCH}/nginx:1.31.10",  # build argument
            "FROM nginx:$(id)",  # shell syntax
            "RUN echo hello",  # not a manifest line at all
        ):
            with self.subTest(line=line), self.assertRaises(tv.ManifestError):
                tv.read_image_tags(self.manifest(line + "\n"))

    def test_rejects_an_image_listed_twice(self):
        with self.assertRaisesRegex(tv.ManifestError, "listed twice"):
            tv.read_image_tags(self.manifest("FROM nginx:1.31.10\nFROM nginx:1.31.9\n"))

    def test_a_missing_manifest_is_a_manifest_error(self):
        with self.assertRaisesRegex(tv.ManifestError, "cannot read manifest"):
            tv.read_image_tags(Path(self._tmp.name) / "nope")


class NginxTracksTest(ManifestCase):
    def test_mainline_and_stable_accept_their_own_parity(self):
        self.assertEqual(tv.nginx_mainline(self.manifest("FROM nginx:1.31.10\n")), "1.31.10")
        self.assertEqual(tv.nginx_stable(self.manifest("FROM nginx:1.30.8\n")), "1.30.8")

    def test_mainline_refuses_a_stable_release(self):
        with self.assertRaisesRegex(tv.ManifestError, "stable release"):
            tv.nginx_mainline(self.manifest("FROM nginx:1.32.0\n"))

    def test_stable_refuses_a_mainline_release_and_points_at_the_ignore_list(self):
        with self.assertRaisesRegex(tv.ManifestError, r"mainline release.*dependabot\.yml"):
            tv.nginx_stable(self.manifest("FROM nginx:1.31.10\n"))

    def test_refuses_tags_that_are_not_a_full_version(self):
        for tag in ("1.31", "1.31.10-alpine", "mainline", "stable-perl"):
            with self.subTest(tag=tag), self.assertRaises(tv.ManifestError):
                tv.nginx_mainline(self.manifest(f"FROM nginx:{tag}\n"))

    def test_refuses_a_second_image_in_an_nginx_manifest(self):
        with self.assertRaisesRegex(tv.ManifestError, "exactly one line"):
            tv.nginx_mainline(self.manifest("FROM nginx:1.31.10\nFROM alpine:3.24.4\n"))


class DistroVersionsTest(ManifestCase):
    def test_returns_every_distro_in_supported_versions_order(self):
        versions = tv.distro_versions(self.manifest(DISTROS_OK))
        self.assertEqual(
            list(versions.items()),
            [
                ("almalinux", "10.3-20261116"),
                ("alpine", "3.24.4"),
                ("amazonlinux", "2023.12.20261120.0"),
                ("debian", "13.8"),
                ("fedora", "45"),
                ("ubuntu", "26.04"),
            ],
        )

    def test_almalinux_minimal_and_plain_dated_tags_give_the_same_version(self):
        plain = DISTROS_OK.replace("10.3-minimal-20261116", "10.3-20261116")
        self.assertEqual(
            tv.distro_versions(self.manifest(plain))["almalinux"],
            tv.distro_versions(self.manifest(DISTROS_OK))["almalinux"],
        )

    def test_refuses_tags_dependabot_should_not_have_proposed(self):
        bad = {
            "almalinux:10.3-minimal-20261116": "almalinux:10-kitten-minimal-20261116",
            "alpine:3.24.4": "alpine:20261101",
            "amazonlinux:2023.12.20261120.0": "amazonlinux:2023.12.20261120.0-minimal",
            "debian:13.8": "debian:13.8-slim",
            "fedora:45": "fedora:rawhide",
            "ubuntu:26.04": "ubuntu:26.10",  # interim release
        }
        for good, replacement in bad.items():
            with self.subTest(tag=replacement), self.assertRaisesRegex(tv.ManifestError, "does not look like"):
                tv.distro_versions(self.manifest(DISTROS_OK.replace(good, replacement)))

    def test_ubuntu_must_be_an_lts_release(self):
        with self.assertRaises(tv.ManifestError):
            tv.distro_versions(self.manifest(DISTROS_OK.replace("ubuntu:26.04", "ubuntu:27.04")))
        newer = tv.distro_versions(self.manifest(DISTROS_OK.replace("ubuntu:26.04", "ubuntu:28.04")))
        self.assertEqual(newer["ubuntu"], "28.04")

    def test_refuses_a_missing_or_an_unknown_distro(self):
        with self.assertRaisesRegex(tv.ManifestError, "no `FROM` line for fedora"):
            tv.distro_versions(self.manifest(DISTROS_OK.replace("FROM fedora:45\n", "")))
        with self.assertRaisesRegex(tv.ManifestError, "centos is not a supported distribution"):
            tv.distro_versions(self.manifest(DISTROS_OK + "FROM centos:7.9\n"))


class ModuleVersionsTest(ManifestCase):
    DEPS = [
        dict(key="ndk", repo_url="https://github.com/vision5/ngx_devel_kit", is_commit=False,
             tarball_pattern="https://github.com/vision5/ngx_devel_kit/archive/v{ver}.tar.gz"),
        dict(key="njs", repo_url="https://github.com/nginx/njs", is_commit=False,
             tarball_pattern="https://github.com/nginx/njs/archive/{ver}.tar.gz"),
        dict(key="cookie", repo_url="https://github.com/cloudflare/lua-resty-cookie", is_commit=True,
             tarball_pattern="https://github.com/cloudflare/lua-resty-cookie/archive/{ver}.tar.gz"),
    ]
    SHA = "f418d77082eaef48331302e84330488fdc810ef4"

    def modules(self, *uses):
        lines = ["name: pins", "runs:", "  using: composite", "  steps:"]
        lines += [f"    - uses: {entry}" for entry in uses]
        return self.manifest("\n".join(lines) + "\n", "modules.yml")

    def test_strips_the_tag_prefix_each_repository_uses(self):
        path = self.modules(
            "vision5/ngx_devel_kit@v0.3.4  # trailing comment",
            "nginx/njs@1.0.2",
            f"cloudflare/lua-resty-cookie@{self.SHA}",
        )
        self.assertEqual(
            tv.module_versions(path, self.DEPS), {"ndk": "0.3.4", "njs": "1.0.2", "cookie": self.SHA}
        )

    def test_refuses_refs_of_the_wrong_kind(self):
        good = ["vision5/ngx_devel_kit@v0.3.4", "nginx/njs@1.0.2", f"cloudflare/lua-resty-cookie@{self.SHA}"]
        bad = {
            0: ["vision5/ngx_devel_kit@0.3.4", "vision5/ngx_devel_kit@master", "vision5/ngx_devel_kit@v0.3.4;id"],
            1: ["nginx/njs@v1.0.2", "nginx/njs@release-1.0.2"],
            2: ["cloudflare/lua-resty-cookie@v0.1.0", "cloudflare/lua-resty-cookie@f418d77"],
        }
        for index, entries in bad.items():
            for entry in entries:
                uses = list(good)
                uses[index] = entry
                with self.subTest(entry=entry), self.assertRaises(tv.ManifestError):
                    tv.module_versions(self.modules(*uses), self.DEPS)

    def test_manifest_and_dependency_list_must_name_the_same_repositories(self):
        with self.assertRaisesRegex(tv.ManifestError, "no `- uses:` line for nginx/njs"):
            tv.module_versions(
                self.modules("vision5/ngx_devel_kit@v0.3.4", f"cloudflare/lua-resty-cookie@{self.SHA}"),
                self.DEPS,
            )
        with self.assertRaisesRegex(tv.ManifestError, "evil/repo is not declared"):
            tv.module_versions(
                self.modules(
                    "vision5/ngx_devel_kit@v0.3.4", "nginx/njs@1.0.2",
                    f"cloudflare/lua-resty-cookie@{self.SHA}", "evil/repo@v1.0.0",
                ),
                self.DEPS,
            )

    def test_refuses_a_malformed_or_repeated_uses_line(self):
        with self.assertRaisesRegex(tv.ManifestError, "expected `- uses:"):
            tv.read_module_refs(self.modules("vision5/ngx_devel_kit"))
        with self.assertRaisesRegex(tv.ManifestError, "listed twice"):
            tv.read_module_refs(self.modules("nginx/njs@1.0.2", "nginx/njs@1.0.3"))


class CommittedManifestsTest(unittest.TestCase):
    """The files under deps/ as they are in the repository."""

    def test_supported_versions_file_is_what_the_manifests_generate(self):
        expected = "".join(f"{name}={version}\n" for name, version in tv.supported_versions().items())
        self.assertEqual((tv.REPO_ROOT / "supported_versions").read_text(encoding="utf-8"), expected)

    def test_distro_rules_cover_exactly_the_supported_distros(self):
        self.assertEqual(list(tv.DISTRO_TAGS), common.SUPPORTED_OS)

    def test_module_manifest_tracks_every_dependency(self):
        versions = tv.module_versions()
        self.assertEqual(sorted(versions), sorted(dep["key"] for dep in DEPENDENCIES))

    def test_module_manifest_has_the_shape_dependabot_parses(self):
        # The github-actions updater only reads `uses:` below a root-level
        # `runs` (or `jobs`) key, and only from *.yml / *.yaml files.
        text = tv.MODULES_MANIFEST.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^runs:\n  using: composite\n  steps:\n")
        uses = [line for line in text.splitlines() if "uses:" in line and not line.lstrip().startswith("#")]
        self.assertEqual(len(uses), len(DEPENDENCIES))
        for line in uses:
            self.assertRegex(line, r"^    - uses: [\w.-]+/[\w.-]+@\S+$")

    def test_stable_ignore_list_covers_the_mainline_minor_in_use(self):
        # deps/nginx-stable only stays on even minors because .github/dependabot.yml
        # ignores the odd ones by name; the current mainline minor must be among them.
        minor = ".".join(tv.nginx_mainline().split(".")[:2])
        major, odd = minor.split(".")
        config = (tv.REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        self.assertIn(f'">= {minor}, < {major}.{int(odd) + 1}"', config)


class DepsEnvDecisionsTest(unittest.TestCase):
    """What generate-deps-env.py ships, given the manifest and what upstream says."""

    TRACKED_STREAM = "a" * 40
    DERIVED_STREAM = "b" * 40

    def generate(self, resty_core, lua_nginx_module="0.10.31", required_http="10032",
                 stream_versions=None, derived=None, pinned=None, environ=None):
        """Run main() against a fake manifest and fake upstream; return (stdout, stderr).

        pinned stands for what src/.env.dist already holds ({key: (version, sha256)});
        the mocked download is kept as self.download.
        """
        tracked = {dep["key"]: "1.0" for dep in DEPENDENCIES}
        tracked.update(
            lua_resty_core=resty_core,
            lua_nginx_module=lua_nginx_module,
            openresty_streamlua=self.TRACKED_STREAM,
        )
        base_lua = (
            f"if ngx.config.ngx_lua_version ~= {required_http} then error() end\n"
            "if subsystem == 'stream' then\n if ngx.config.ngx_lua_version ~= 20 then error() end\nend\n"
        )
        stream_versions = stream_versions or {self.TRACKED_STREAM: 20}
        self.download = mock.Mock(return_value="0" * 64)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(deps_env, "module_versions", return_value=tracked), \
             mock.patch.object(deps_env, "get_resty_core_base_lua", return_value=("base.lua", base_lua)), \
             mock.patch.object(deps_env, "get_stream_lua_api_version_at", side_effect=stream_versions.__getitem__), \
             mock.patch.object(deps_env, "get_stream_lua_commit_for_api_version", return_value=derived), \
             mock.patch.object(deps_env, "compute_sha256", self.download), \
             mock.patch.object(deps_env, "read_pinned_hashes", return_value=pinned or {}), \
             mock.patch.dict(deps_env.os.environ, environ or {}), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            deps_env.main()
        return out.getvalue(), err.getvalue()

    @staticmethod
    def pin(output, name):
        return re.search(rf"^VER_{name}=(.*)$", output, re.M).group(1)

    def test_verified_rc_is_kept_until_a_stable_resty_core_catches_up(self):
        for latest_stable, shipped in (
            ("0.1.32", "0.1.35rc3"),
            ("0.1.34", "0.1.35rc3"),
            ("0.1.35", "0.1.35"),
            ("0.1.36", "0.1.36"),
        ):
            with self.subTest(latest_stable=latest_stable):
                output, _ = self.generate(latest_stable)
                self.assertEqual(self.pin(output, "LUA_RESTY_CORE"), shipped)

    def test_lua_nginx_module_follows_resty_core_not_its_own_tracked_tag(self):
        output, progress = self.generate("0.1.32")
        self.assertEqual(self.pin(output, "LUA_NGINX_MODULE"), "0.10.32rc8")
        self.assertIn("lua-resty-core 0.1.35rc3 pins lua-nginx-module to 0.10.32rc8", progress)

        # A stable tag of the required version exists: the RC is no longer needed.
        output, _ = self.generate("0.1.32", lua_nginx_module="0.10.32")
        self.assertEqual(self.pin(output, "LUA_NGINX_MODULE"), "0.10.32")

        # The tracked tag ran ahead of what resty-core accepts: it must not ship.
        output, _ = self.generate("0.1.36", lua_nginx_module="0.10.34", required_http="10033")
        self.assertEqual(self.pin(output, "LUA_NGINX_MODULE"), "0.10.33")

    def test_other_dependencies_ship_exactly_the_tracked_version(self):
        output, _ = self.generate("0.1.32")
        self.assertEqual(self.pin(output, "LUAROCKS"), "1.0")
        self.assertEqual(self.pin(output, "CLOUDFLARE_COOKIE"), "1.0")
        self.assertNotIn("RECOMPUTE_REQUIRED", output)

    def test_tracked_stream_commit_ships_while_its_api_version_matches(self):
        output, _ = self.generate("0.1.32")
        self.assertEqual(self.pin(output, "OPENRESTY_STREAMLUA"), self.TRACKED_STREAM)

    def test_another_stream_commit_is_looked_up_when_the_tracked_one_moved_on(self):
        output, progress = self.generate(
            "0.1.32",
            stream_versions={self.TRACKED_STREAM: 21, self.DERIVED_STREAM: 20},
            derived=self.DERIVED_STREAM,
        )
        self.assertEqual(self.pin(output, "OPENRESTY_STREAMLUA"), self.DERIVED_STREAM)
        self.assertIn("lua-resty-core requires 20", progress)

    def test_a_looked_up_stream_commit_at_the_wrong_api_version_stops_the_run(self):
        with self.assertRaisesRegex(RuntimeError, "not the required 20"):
            self.generate(
                "0.1.32",
                stream_versions={self.TRACKED_STREAM: 21, self.DERIVED_STREAM: 21},
                derived=self.DERIVED_STREAM,
            )

    def test_an_unchanged_version_keeps_its_pinned_hash_without_downloading(self):
        kept = "1" * 64
        output, _ = self.generate("0.1.32", pinned={"luarocks": ("1.0", kept)})
        self.assertRegex(output, rf"(?m)^SHA256_LUAROCKS={kept}$")
        downloaded = [call.args[0] for call in self.download.call_args_list]
        self.assertFalse(any("luarocks" in url for url in downloaded), downloaded)

    def test_a_changed_version_is_hashed_again(self):
        output, _ = self.generate("0.1.32", pinned={"luarocks": ("0.9", "1" * 64)})
        self.assertRegex(output, rf"(?m)^SHA256_LUAROCKS={'0' * 64}$")
        self.assertTrue(any("luarocks" in call.args[0] for call in self.download.call_args_list))

    def test_rehash_hashes_every_archive_again(self):
        pinned = {"luarocks": ("1.0", "1" * 64)}
        output, progress = self.generate("0.1.32", pinned=pinned, environ={"DEPS_ENV_REHASH": "1"})
        self.assertRegex(output, rf"(?m)^SHA256_LUAROCKS={'0' * 64}$")
        self.assertEqual(self.download.call_count, len(DEPENDENCIES))
        self.assertIn("DEPS_ENV_REHASH", progress)

    def test_a_rejected_manifest_stops_the_run_without_printing_a_file(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(deps_env, "module_versions", side_effect=tv.ManifestError("bad ref")), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
             self.assertRaises(SystemExit) as stopped:
            deps_env.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("ERROR: bad ref", err.getvalue())


class PinnedHashesTest(ManifestCase):
    """Reading the versions and hashes src/.env.dist already pins."""

    def test_reads_version_and_hash_pairs(self):
        path = self.manifest(
            "# NJS\n"
            "VER_NJS=1.0.3\n"
            f"SHA256_NJS={'a' * 64}\n"
            "\n"
            "VER_OPENRESTY_STREAMLUA=" + "c" * 40 + "\n"
            f"SHA256_OPENRESTY_STREAMLUA={'b' * 64}\n",
            name=".env.dist",
        )
        self.assertEqual(
            deps_env.read_pinned_hashes(path),
            {"njs": ("1.0.3", "a" * 64), "openresty_streamlua": ("c" * 40, "b" * 64)},
        )

    def test_a_missing_or_placeholder_hash_pins_nothing(self):
        path = self.manifest(
            "VER_NJS=1.0.3\nSHA256_NJS=RECOMPUTE_REQUIRED\n"
            "VER_GEOIP=3.4\n"
            "# VER_LUAROCKS=3.13.0\n# SHA256_LUAROCKS=" + "a" * 64 + "\n",
            name=".env.dist",
        )
        self.assertEqual(deps_env.read_pinned_hashes(path), {})

    def test_a_missing_file_pins_nothing(self):
        self.assertEqual(deps_env.read_pinned_hashes(Path(self._tmp.name) / "absent"), {})

    def test_the_committed_file_pins_every_tracked_dependency(self):
        pinned = deps_env.read_pinned_hashes()
        self.assertEqual(sorted(set(pinned) & {d["key"] for d in DEPENDENCIES}),
                         sorted(d["key"] for d in DEPENDENCIES))


class StreamLuaLookupTest(unittest.TestCase):
    """Finding the last stream-lua-nginx-module commit at a given API version."""

    HEAD = "f" * 40

    def lookup(self, header_history, required):
        """header_history: (sha, api version, parent sha) for commits touching the header, newest first."""
        commits = [{"sha": sha, "parents": [{"sha": parent}]} for sha, _, parent in header_history]
        versions = {sha: version for sha, version, _ in header_history}
        with mock.patch.object(deps_env, "fetch_json", return_value=commits), \
             mock.patch.object(deps_env, "get_stream_lua_api_version_at", side_effect=versions.__getitem__), \
             mock.patch.object(deps_env, "get_latest_commit", return_value=self.HEAD):
            return deps_env.get_stream_lua_commit_for_api_version(required)

    def test_branch_head_when_the_required_version_is_still_current(self):
        self.assertEqual(self.lookup([("c2", 20, "p2"), ("c1", 19, "p1")], 20), self.HEAD)

    def test_parent_of_the_commit_that_bumped_the_version(self):
        self.assertEqual(self.lookup([("c3", 21, "p3"), ("c2", 20, "p2"), ("c1", 19, "p1")], 20), "p3")

    def test_header_edited_again_after_the_bump(self):
        # c4 touches the header without changing the version: its parent is
        # already at 21, so the answer is still the parent of the bump, c3.
        history = [("c4", 21, "p4"), ("c3", 21, "p3"), ("c2", 20, "p2")]
        self.assertEqual(self.lookup(history, 20), "p3")

    def test_version_that_skips_a_number(self):
        self.assertEqual(self.lookup([("c3", 22, "p3"), ("c2", 20, "p2")], 20), "p3")

    def test_unknown_version_stops_the_run(self):
        with self.assertRaisesRegex(RuntimeError, "Could not find"):
            self.lookup([("c2", 20, "p2"), ("c1", 19, "p1")], 18)


class GitHubTokenTest(unittest.TestCase):
    """The token is for the API rate limit: it must not reach any other host."""

    def opened_request(self, url):
        with mock.patch.dict(deps_env.os.environ, {"GITHUB_TOKEN": "secret"}), \
             mock.patch.object(deps_env.urllib.request, "urlopen") as urlopen:
            deps_env._open(url, timeout=1)
        return urlopen.call_args.args[0]

    def test_token_is_sent_to_the_api_as_an_unredirected_header(self):
        request = self.opened_request("https://api.github.com/repos/o/r/commits")
        self.assertEqual(request.unredirected_hdrs, {"Authorization": "Bearer secret"})
        self.assertNotIn("Authorization", request.headers)

    def test_token_is_not_sent_anywhere_else(self):
        for url in (
            "https://raw.githubusercontent.com/o/r/main/f",
            "https://github.com/o/r/archive/v1.tar.gz",
            "https://api.github.com.example.org/repos/o/r",
        ):
            with self.subTest(url=url):
                request = self.opened_request(url)
                self.assertEqual(request.unredirected_hdrs, {})
                self.assertNotIn("Authorization", request.headers)

    def test_plain_http_is_refused(self):
        with self.assertRaises(ValueError):
            deps_env._open("http://api.github.com/repos/o/r", timeout=1)


if __name__ == "__main__":
    unittest.main()
