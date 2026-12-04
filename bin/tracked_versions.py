"""
Read the versions tracked in the manifests under deps/.

deps/ is where versions are chosen: Dependabot edits those files, and so does
anyone pinning a version by hand. Every other file that mentions a version
(supported_versions, src/.env.dist, the generated Dockerfiles, the docs) is
derived from them by the generate-* scripts, which read them through this
module.

The values end up in file paths, download URLs and env files that shell
scripts source, so each one is checked against the shape it is expected to
have. Anything else raises ManifestError: a tag Dependabot should not have
proposed has to stop the run, not be passed on to a build.

Standard library only, so the generators run on a bare Python.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPS_DIR = REPO_ROOT / "deps"

NGINX_MAINLINE_MANIFEST = DEPS_DIR / "nginx-mainline" / "Dockerfile"
NGINX_STABLE_MANIFEST = DEPS_DIR / "nginx-stable" / "Dockerfile"
DISTROS_MANIFEST = DEPS_DIR / "distros" / "Dockerfile"
MODULES_MANIFEST = DEPS_DIR / "modules" / "modules.yml"

NGINX_TAG = r"[0-9]\.[0-9]{1,2}\.[0-9]{1,2}"

# The tag each base image must carry: (regex matched against the whole tag, the
# same thing in words for the error message). Listed in the order the
# distributions appear in supported_versions.
DISTRO_TAGS = {
    # The build uses almalinux:<release>-<date>; the manifest follows its
    # "-minimal-" twin, which Dependabot can rank (see deps/README.md). Both
    # spellings are accepted and give the same supported_versions value.
    "almalinux": (r"[0-9]{1,2}\.[0-9]{1,2}(-minimal)?-[0-9]{8}", "<release>-minimal-<yyyymmdd>"),
    "alpine": (r"[0-9]\.[0-9]{1,2}\.[0-9]{1,2}", "<x>.<y>.<z>"),
    "amazonlinux": (r"202[3-9]\.[0-9]{1,2}\.[0-9]{8}(\.[0-9])?", "<year>.<n>.<yyyymmdd>.<n>"),
    "debian": (r"[0-9]{2}\.[0-9]{1,2}", "<release>.<point release>"),
    "fedora": (r"[0-9]{2}", "<release>"),
    # LTS releases only (April of an even year), which is what ubuntu:latest is.
    "ubuntu": (r"[0-9][02468]\.04", "<yy>.04, an LTS release"),
}

_FROM_LINE = re.compile(r"FROM\s+(?P<image>[a-z0-9][a-z0-9._/-]*):(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]*)")
_USES_LINE = re.compile(r"-\s+uses:\s+(?P<repo>[\w.-]+/[\w.-]+)@(?P<ref>\S+)")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"[0-9][0-9A-Za-z.-]*")


class ManifestError(Exception):
    """A manifest under deps/ is malformed, or holds a version that is not acceptable."""


def _display(path):
    """The path as it should appear in messages: relative to the repository when inside it."""
    path = Path(path)
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _lines(path):
    """Yield (location, text) for every non-blank, non-comment line of a manifest."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise ManifestError(f"{_display(path)}: cannot read manifest ({error.strerror})") from error

    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if line:
            yield f"{_display(path)}:{number}", line


def read_image_tags(path):
    """Return {image: tag} for a Dockerfile-shaped manifest.

    The file may hold nothing but comments and `FROM <image>:<tag>` lines, one
    per image. Digests, stage names and build arguments are rejected: none of
    them is a version this project can build from.
    """
    tags = {}
    for where, line in _lines(path):
        match = _FROM_LINE.fullmatch(line)
        if not match:
            raise ManifestError(f"{where}: expected `FROM <image>:<tag>`, found `{line}`")
        image, tag = match["image"], match["tag"]
        if image in tags:
            raise ManifestError(f"{where}: `{image}` is listed twice")
        tags[image] = tag
    return tags


def _single_nginx_tag(path):
    tags = read_image_tags(path)
    if list(tags) != ["nginx"]:
        raise ManifestError(f"{_display(path)}: expected exactly one line, `FROM nginx:<version>`")
    tag = tags["nginx"]
    if not re.fullmatch(NGINX_TAG, tag):
        raise ManifestError(
            f"{_display(path)}: nginx tag `{tag}` is not a plain <x>.<y>.<z> version"
        )
    return tag


def _nginx_minor(tag):
    return int(tag.split(".")[1])


def nginx_mainline(path=NGINX_MAINLINE_MANIFEST):
    """Return the tracked nginx mainline version (odd minor)."""
    tag = _single_nginx_tag(path)
    if _nginx_minor(tag) % 2 == 0:
        raise ManifestError(
            f"{_display(path)}: nginx {tag} is a stable release (even minor version), "
            "but this manifest tracks mainline (odd minor version)"
        )
    return tag


def nginx_stable(path=NGINX_STABLE_MANIFEST):
    """Return the tracked nginx stable version (even minor)."""
    tag = _single_nginx_tag(path)
    if _nginx_minor(tag) % 2 == 1:
        raise ManifestError(
            f"{_display(path)}: nginx {tag} is a mainline release (odd minor version), "
            "but this manifest tracks stable (even minor version). Dependabot is kept "
            "off mainline releases here by the `ignore` list of the /deps/nginx-stable "
            "entry in .github/dependabot.yml: add this minor version to it"
        )
    return tag


def distro_versions(path=DISTROS_MANIFEST):
    """Return {distro: base image tag to build on}, in supported_versions order."""
    tags = read_image_tags(path)

    missing = [distro for distro in DISTRO_TAGS if distro not in tags]
    unknown = [image for image in tags if image not in DISTRO_TAGS]
    if missing:
        raise ManifestError(f"{_display(path)}: no `FROM` line for {', '.join(missing)}")
    if unknown:
        raise ManifestError(
            f"{_display(path)}: {', '.join(unknown)} is not a supported distribution "
            "(see DISTRO_TAGS in bin/tracked_versions.py)"
        )

    versions = {}
    for distro, (pattern, shape) in DISTRO_TAGS.items():
        tag = tags[distro]
        if not re.fullmatch(pattern, tag):
            raise ManifestError(
                f"{_display(path)}: {distro} tag `{tag}` does not look like {shape}"
            )
        versions[distro] = tag
    versions["almalinux"] = versions["almalinux"].replace("-minimal-", "-")
    return versions


def supported_versions():
    """Return the content of supported_versions as an ordered {name: version} dict."""
    return {
        "nginx_mainline": nginx_mainline(),
        "nginx_stable": nginx_stable(),
        **distro_versions(),
    }


def read_module_refs(path=MODULES_MANIFEST):
    """Return {"owner/repo": ref} for every `- uses: owner/repo@ref` line of the manifest."""
    refs = {}
    for where, line in _lines(path):
        if "uses:" not in line:
            continue
        match = _USES_LINE.fullmatch(line)
        if not match:
            raise ManifestError(f"{where}: expected `- uses: <owner>/<repo>@<ref>`, found `{line}`")
        repo, ref = match["repo"], match["ref"]
        if repo in refs:
            raise ManifestError(f"{where}: `{repo}` is listed twice")
        refs[repo] = ref
    return refs


def _version_from_ref(dep, ref, path):
    """Turn a manifest ref into the version string used in src/.env.dist."""
    repo = dep["repo_url"].removeprefix("https://github.com/")
    if dep["is_commit"]:
        if not _COMMIT.fullmatch(ref):
            raise ManifestError(
                f"{_display(path)}: {repo} is pinned by commit, but `{ref}` is not a full commit SHA"
            )
        return ref

    # The archive URL decides how upstream spells its tags: v1.2.3 or 1.2.3.
    prefix = "v" if "v{ver}" in dep["tarball_pattern"] else ""
    version = ref.removeprefix(prefix) if ref.startswith(prefix) else ""
    if not _VERSION.fullmatch(version):
        raise ManifestError(
            f"{_display(path)}: {repo} ref `{ref}` is not a release tag of the form {prefix}<version>"
        )
    return version


def module_versions(path=MODULES_MANIFEST, dependencies=None):
    """Return {deps_manifest key: tracked version} for the module manifest.

    The manifest and bin/deps_manifest.py must list the same repositories, so a
    dependency cannot be added to one and forgotten in the other.
    """
    if dependencies is None:
        from deps_manifest import DEPENDENCIES as dependencies

    refs = read_module_refs(path)
    by_repo = {dep["repo_url"].removeprefix("https://github.com/"): dep for dep in dependencies}

    unknown = [repo for repo in refs if repo not in by_repo]
    missing = [repo for repo in by_repo if repo not in refs]
    if unknown:
        raise ManifestError(
            f"{_display(path)}: {', '.join(unknown)} is not declared in bin/deps_manifest.py"
        )
    if missing:
        raise ManifestError(f"{_display(path)}: no `- uses:` line for {', '.join(missing)}")

    return {
        dep["key"]: _version_from_ref(dep, refs[repo], path) for repo, dep in by_repo.items()
    }
