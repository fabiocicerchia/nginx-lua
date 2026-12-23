"""Fail when a locked dependency is younger than the cooldown, or has been pulled.

Dependabot's cooldown only governs the pull requests Dependabot opens. A version
can still reach a lockfile by a hand bump, a local upgrade or a transitive
range, and the cooldown never sees it. This reads what is actually locked —
every uv.lock, requirements*.txt (`==` pins), go.mod and package-lock.json in
the repo — and asks the public registry about each pin:

- published fewer than MIN_DAYS ago: inside the window in which hijacked
  releases are usually caught and taken down, so not trusted yet;
- yanked, or gone from the registry: the strongest signal there is that the
  version was malicious, and the lockfile still points at it.

Go has no "gone": proxy.golang.org caches a module forever and sum.golang.org
makes the content immutable, so for Go only the age is checked, and a module
the proxy does not know is private (or replaced) and skipped. Pins resolved
from a private registry are skipped too, rather than looked up on the public
one, where they would read as removed. Known-malicious versions are
osv-scanner's job, run alongside this.

On a pull request Dependabot opened (AGE_IS_WARNING=true), a young version is a
warning, not a failure: Dependabot's version updates already wait out the
cooldown, so a young version there is a security update, which skips it on
purpose. Yanked and removed versions still fail.

A registry that cannot be reached is reported per pin and does not fail the
run: unknown is not unhealthy, and a flaky registry must not read as a bad pin.

Standard library only, so the job needs no install step of its own.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import cache
from http import HTTPStatus
from pathlib import Path

MIN_DAYS = 7
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "vendor"}
WORKERS = 16
RETRIES = 3
# `require path version`: the two fields a go.mod pin line needs.
GO_PIN_FIELDS = 2

# A lookup's answer: (published, gone, private). `private` means the public
# registry does not serve it, so there is nothing to judge.
Answer = tuple[datetime | None, bool, bool]
Lookup = Callable[[str, str], Answer]
# One opener for every registry call; _get refuses anything but https.
_OPENER = urllib.request.build_opener()

# One pin to check: (lockfile, package, version, how to look it up).
Job = tuple[Path, str, str, Lookup]


def emit(line: str) -> None:
    """One line of output: a workflow command (`::error ...`) or the summary."""
    sys.stdout.write(line + "\n")


class UnreachableError(Exception):
    """The registry did not answer, after retries."""


def uv_pins(lock: str) -> list[tuple[str, str]]:
    """PyPI packages in a uv.lock; the project itself, path and private-index deps are skipped."""
    pkgs = tomllib.loads(lock).get("package", [])
    return [
        (p["name"], p["version"])
        for p in pkgs
        if p.get("source", {}).get("registry", "").startswith("https://pypi.org/")
    ]


def requirements_pins(text: str) -> list[tuple[str, str]]:
    """`name==version` lines of a requirements file. Ranges are not pins; options and URLs are skipped."""
    if re.search(r"^\s*(?:-i|--index-url)\s", text, re.MULTILINE):
        return []  # a private index: nothing here is PyPI's to judge
    return re.findall(
        r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;#\\]+)",
        text,
        re.MULTILINE,
    )


def go_pins(mod: str) -> list[tuple[str, str]]:
    """Every module go.mod requires, minus the replaced ones. Since Go 1.17 that is the whole build list."""
    pins, replaced, block = [], set(), None
    for raw in mod.splitlines():
        line = raw.split("//", 1)[0].strip()
        if block and line == ")":
            block = None
            continue
        if not block:
            m = re.match(r"(require|replace|exclude|retract)\s*(\(?)\s*(.*)", line)
            if not m:
                continue
            if m.group(2):
                block = m.group(1)
                continue
            kind, line = m.group(1), m.group(3)
        else:
            kind = block
        fields = line.split()
        if kind == "require" and len(fields) >= GO_PIN_FIELDS:
            pins.append((fields[0], fields[1]))
        elif kind == "replace" and fields:
            replaced.add(fields[0])
    return [(p, v) for p, v in pins if p not in replaced]


def npm_pins(lock: str) -> list[tuple[str, str]]:
    """Registry packages in a v2/v3 package-lock.json; workspaces and links are skipped."""
    out = set()
    for path, p in json.loads(lock).get("packages", {}).items():
        if "node_modules/" in path and p.get("resolved", "").startswith("https://registry.npmjs.org/"):
            out.add((path.rsplit("node_modules/", 1)[1], p["version"]))
    return sorted(out)


def verdict(released: datetime | None, gone: bool, now: datetime, min_days: int = MIN_DAYS) -> tuple[str, str] | None:
    """`(kind, reason)` when a pin fails — kind is "gone", "undated" or "young" — or None."""
    if gone:
        return "gone", "yanked or removed from the registry"
    if released is None:
        return "undated", "registry gives no publish date"
    age = now - released
    if age < timedelta(days=min_days):
        return "young", f"published {age.days}d ago, under the {min_days}d cooldown"
    return None


def _get(url: str) -> dict | None:
    """JSON from a registry; None on 404/410. Retries what a retry can fix."""
    # Registries only. A file: or custom-scheme URL reaching urlopen is the case
    # bandit's S310 exists for; every caller builds from an https:// base, and
    # this makes that a guarantee rather than a convention.
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-https registry URL: {url}")
    for attempt in range(RETRIES):
        try:
            with _OPENER.open(url, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (HTTPStatus.NOT_FOUND, HTTPStatus.GONE):
                return None
            retryable = e.code == HTTPStatus.TOO_MANY_REQUESTS or e.code >= HTTPStatus.INTERNAL_SERVER_ERROR
            if not retryable:
                raise UnreachableError(f"HTTP {e.code}") from e
            err: Exception = e
        except (urllib.error.URLError, TimeoutError) as e:
            err = e
        time.sleep(2**attempt)
    raise UnreachableError(str(err))


def pypi(name: str, version: str) -> Answer:
    d = _get(f"https://pypi.org/pypi/{name}/{version}/json")
    files = (d or {}).get("urls", [])
    if not files or all(f.get("yanked") for f in files):
        return None, True, False
    first = min(f["upload_time_iso_8601"] for f in files)
    return datetime.fromisoformat(first), False, False


def goproxy(path: str, version: str) -> Answer:
    # The proxy escapes capitals as "!" + lowercase.
    esc = re.sub(r"[A-Z]", lambda m: "!" + m.group().lower(), path)
    d = _get(f"https://proxy.golang.org/{esc}/@v/{version}.info")
    if d is None:
        return None, False, True  # private or replaced: the proxy never had it
    return datetime.fromisoformat(d["Time"]), False, False


@cache
def _npm_doc(name: str) -> dict | None:
    # One packument per package, however many versions of it are locked.
    return _get(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}")


def npm(name: str, version: str) -> Answer:
    d = _npm_doc(name)
    if d is None or version not in d.get("versions", {}):
        return None, True, False
    released = d.get("time", {}).get(version)
    return (datetime.fromisoformat(released) if released else None), False, False


def _parser(name: str) -> tuple[Callable[[str], list[tuple[str, str]]], Lookup] | None:
    if name == "uv.lock":
        return uv_pins, pypi
    if name == "go.mod":
        return go_pins, goproxy
    if name == "package-lock.json":
        return npm_pins, npm
    if re.fullmatch(r"(?:.*[-_.])?requirements(?:[-_.].*)?\.txt", name):
        return requirements_pins, pypi
    return None


def find_locks(root: Path) -> list[Path]:
    """Every lockfile under root, without descending into vendored trees."""
    found = []
    for here, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        found += [Path(here, f) for f in files if _parser(f)]
    return sorted(found)


def main() -> int:
    root = Path.cwd()
    now = datetime.now(UTC)
    age_is_warning = os.environ.get("AGE_IS_WARNING") == "true"
    jobs = []
    for lock in find_locks(root):
        parser = _parser(lock.name)
        if parser is None:
            continue
        parse, lookup = parser
        rel = lock.relative_to(root)
        jobs += [(rel, name, version, lookup) for name, version in parse(lock.read_text())]

    def check(job: Job) -> tuple[Job, Answer | None, UnreachableError | None]:
        _rel, name, version, lookup = job
        try:
            return job, lookup(name, version), None
        except UnreachableError as e:
            return job, None, e

    failures = warnings = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for (rel, name, version, _), answer, err in pool.map(check, jobs):
            where = f"file={rel}::{name}@{version}"
            if err or answer is None:
                warnings += 1
                emit(f"::warning {where}: registry unreachable ({err})")
                continue
            released, gone, private = answer
            if private:
                continue
            found = verdict(released, gone, now)
            if not found:
                continue
            kind, reason = found
            if kind == "young" and age_is_warning:
                warnings += 1
                emit(f"::warning {where}: {reason} (a Dependabot security update)")
            else:
                failures += 1
                emit(f"::error {where}: {reason}")
    emit(f"{len(jobs)} pins checked, {failures} failed, {warnings} warned")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
