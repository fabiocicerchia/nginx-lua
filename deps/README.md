# Tracked versions

This directory is the only place where versions are chosen: nginx, the base image of each distribution, and the nginx modules and Lua libraries. [Dependabot](../.github/dependabot.yml) raises them, and every other file that mentions a version is generated from these.

| Manifest | Tracks |
| --- | --- |
| `nginx-mainline/Dockerfile` | nginx mainline (odd minor) |
| `nginx-stable/Dockerfile` | nginx stable (even minor) |
| `distros/Dockerfile` | the base image tag of each distribution |
| `modules/modules.yml` | nginx modules and Lua libraries, by GitHub tag or commit |

These files are never built or run. They exist because Dependabot can read them (as `docker` and `github-actions` files), while the files the build uses are build arguments and `src/.env.dist`, which it can't.

## How an update works

1. Dependabot opens a pull request that changes one manifest.
2. The [`dependency-sync`](../.github/workflows/dependency-sync.yml) workflow runs `make auto-update` on it, checks that the base images exist and the unit tests pass, and pushes the regenerated files as a second commit.
3. CircleCI builds and tests it. Review and merge it like any other pull request.

A source archive is only hashed when its version changes: unchanged versions keep the SHA256 already in `src/.env.dist`, and the build checks the archive against it. To hash everything again, run `DEPS_ENV_REHASH=1 make generate-deps-env`.

## When something goes wrong

- **Pull requests conflict after one is merged.** Comment `@dependabot rebase`. The workflow regenerates the files on the new head.
- **The sync job failed.** Its log says which manifest line was refused and why. If a download failed (`RECOMPUTE_REQUIRED`) or a base image is missing, re-run it later. If Dependabot proposed a version this project can't build, close the pull request or add an `ignore` rule in `.github/dependabot.yml`.
- **GitHub Actions checks don't run on the sync commit.** Commits pushed with the workflow token don't start other workflows (CircleCI still runs). If branch protection requires those checks, create a GitHub App with **Contents: read and write** on this repository and add its client ID and private key as the **Dependabot** secrets `DEPS_SYNC_APP_CLIENT_ID` and `DEPS_SYNC_APP_PRIVATE_KEY`.
- Don't edit `src/.env.dist` or `supported_versions` on these branches: the next run overwrites them.

## Changing a version by hand

Edit the manifest, run `make auto-update` (it needs network access to GitHub), and commit `deps/` together with the regenerated files. To stop Dependabot from proposing a version, add an `ignore` rule in `.github/dependabot.yml`.

## Special cases

- **nginx stable.** Both tracks use the `nginx` image, so the stable entry in `.github/dependabot.yml` ignores each odd minor version by name. When the generator says the list has run out, extend it. Dependabot only proposes a new stable series once mainline (`nginx:latest`) has passed it; to adopt one earlier, edit `nginx-stable/Dockerfile` by hand.
- **Base images.** Dependabot keeps a tag's shape and never goes past `latest`, which keeps Ubuntu on LTS releases. `DISTRO_TAGS` in `bin/tracked_versions.py` checks every tag again.
- **AlmaLinux.** The manifest follows `almalinux:<release>-minimal-<date>`, because Dependabot would switch a plain date tag to that series on its first update anyway. The generator drops `-minimal-`, and the images are built on the plain tag.
- **lua-resty-core, lua-nginx-module and stream-lua-nginx-module** have to match each other exactly, so their lines in `modules/modules.yml` are inputs, not necessarily what ships. The generator can ship a release candidate that an official OpenResty release includes, derives lua-nginx-module from lua-resty-core, and replaces the stream-lua-nginx-module commit when it is at the wrong API version. A pull request that changes only that commit and nothing in `src/.env.dist` is that last case, and is safe to merge.

## Adding or removing a module

1. Add or remove its entry in `bin/deps_manifest.py` and its `VER_`/`SHA256_` lines in `bin/templates/deps-env.template`.
2. Add or remove its `- uses: <owner>/<repo>@<ref>` line in `modules/modules.yml`, with the tag spelled as upstream does (`v1.2.3` or `1.2.3`), or a full commit SHA for an `is_commit` entry.
3. Run `make auto-update`. The generator refuses to run while the two lists differ.

Keep `modules/modules.yml` shaped like a composite action, and don't rename it to `action.yml`.

## Not tracked here

The test-only pins at the bottom of `bin/templates/deps-env.template` are bumped by hand. The GitHub Actions and `bin/requirements.txt` have their own Dependabot entries.
