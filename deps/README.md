# Tracked versions

This directory is the one place where the versions nginx-lua is built from are chosen: nginx itself, the base image of each distribution, and the nginx modules and Lua libraries compiled in. [Dependabot](../.github/dependabot.yml) raises them; every other file that mentions a version is generated from here.

| Manifest | Tracks | Updated by Dependabot as |
| --- | --- | --- |
| `nginx-mainline/Dockerfile` | nginx mainline (odd minor) | `docker` |
| `nginx-stable/Dockerfile` | nginx stable (even minor) | `docker` |
| `distros/Dockerfile` | the base image tag of each distribution | `docker` |
| `modules/modules.yml` | nginx modules and Lua libraries, by GitHub tag or commit | `github-actions` |

None of these files is ever built or executed. They exist because Dependabot only reads formats it knows, and the files the build really uses are not among them: the Dockerfiles take their base image from build arguments, and `src/.env.dist` is a plain list of variables. So each manifest states a version in a form Dependabot does understand, and the generators copy it to where the build needs it.

## What happens on an update

1. Dependabot checks upstream once a day and opens a pull request that changes one of the manifests.
2. The [`dependency-sync`](../.github/workflows/dependency-sync.yml) workflow runs `make auto-update` on that branch and pushes the result as a second commit:
   - `supported_versions`, from the three `Dockerfile` manifests;
   - `src/.env.dist`, from `modules/modules.yml`, with the SHA256 of every source archive;
   - the `nginx/<version>/<distro>/<release>/` tree, the tag lists in `README.md` and `docs/TAGS.md`, and `fossa-deps.yml`;
   - the upstream entrypoint scripts in `src/`, taken from the newest `nginx/docker-nginx` tag.

   Before pushing, it checks that every base image in `supported_versions` exists for `amd64` and `arm64v8` on Docker Hub, and runs the unit tests in `bin/`. The generators run in a job whose token can only read; a second job checks that the result only touches the generated files and pushes it.
3. CircleCI builds and tests the branch. Review and merge it like any other pull request.

The generated files depend only on the manifests and on the templates in `src/` and `bin/templates/`, so running `make auto-update` twice gives the same result. The exceptions are the entrypoint scripts, which follow the newest `nginx/docker-nginx` tag, and the case described under [the lua-resty-core trio](#the-lua-resty-core-trio).

### Checksums

A source archive is only downloaded and hashed when its version changes. For every version that is already in `src/.env.dist`, the generator keeps the SHA256 pinned there, and the image build verifies the archive against it. If upstream moves a tag or GitHub serves a different archive for it, the build fails, and nothing re-pins it as a side effect of an unrelated update.

To hash every archive again on purpose (to repair a pin, say), run `DEPS_ENV_REHASH=1 make generate-deps-env` and review the `SHA256_` lines that changed.

## Working with the pull requests

- **Merging one makes the others conflict.** They all regenerate `README.md` and `docs/TAGS.md`. Dependabot rebases its open pull requests by itself after a while; comment `@dependabot rebase` to have it done now. The sync commit is marked `[dependabot skip]`, which is what allows Dependabot to replace it, and the workflow regenerates it on the new branch head.
- **The sync job failed.** Read its log: the generators say which manifest line they refuse and why. If a source archive could not be downloaded (`RECOMPUTE_REQUIRED`), re-run the job. If Dependabot proposed a tag this project cannot build from, close the pull request or add an `ignore` rule for that version in `.github/dependabot.yml`.
- **CircleCI runs twice.** Dependabot's own commit only touches a manifest, so the first run builds the versions already in the repository. The run on the sync commit is the one that tests the update.
- **GitHub Actions checks are missing on the sync commit.** A commit pushed with the workflow token does not start other workflows, so they ran on Dependabot's commit only, where `python-tests` is expected to fail until the derived files are regenerated. CircleCI is not affected. To have the checks run on the sync commit (needed if branch protection requires them), create a GitHub App with **Contents: read and write** on this repository, install it, and add its client ID and private key as the **Dependabot** secrets `DEPS_SYNC_APP_CLIENT_ID` and `DEPS_SYNC_APP_PRIVATE_KEY` (Settings → Secrets and variables → Dependabot; workflows started by Dependabot cannot read Actions secrets). The workflow then pushes with the App's token.
- **The base image check failed.** Dependabot proposed a tag that exists for one architecture only, or (for AlmaLinux) a `-minimal-` tag whose plain twin was not published with the same date. Wait for upstream, or close the pull request.
- **Do not edit `src/.env.dist` or `supported_versions` on such a branch.** They are overwritten by the next run.

## Changing a version by hand

Edit the manifest, then regenerate and commit:

```bash
make auto-update
```

```bash
git add deps/ supported_versions nginx/ src/ docs/TAGS.md README.md fossa-deps.yml
```

`make auto-update` needs network access to GitHub. The second command stages the same paths the workflow commits; the top-level `Dockerfile` is rewritten too and has never been part of the automated update.

To keep Dependabot away from a version you do not want, add an `ignore` rule to the matching entry in `.github/dependabot.yml`; otherwise it will propose it again.

## Where the manifest is not simply "the version that ships"

### nginx stable

Both tracks use the image `nginx` and the same kind of tag, and mainline is always the higher number. The stable entry in `.github/dependabot.yml` therefore ignores every odd minor version by name. When that list runs out, `bin/generate-supported-versions.py` refuses the mainline tag and says so.

Dependabot treats any tag newer than `nginx:latest` as a pre-release, and `latest` is mainline. A new stable series (1.32.0, say) is therefore proposed only once mainline has moved past it. To adopt it earlier, change `nginx-stable/Dockerfile` by hand.

### Base images

Dependabot only moves to a tag of the same shape as the current one, and never past the image's `latest` tag. That keeps Ubuntu on LTS releases and Fedora and Debian off unreleased ones, as before. `bin/tracked_versions.py` checks the shape of every tag again (`DISTRO_TAGS`) and stops the run on anything else.

**AlmaLinux** is built on `almalinux:<release>-<date>`, but the manifest follows `almalinux:<release>-minimal-<date>`, which is normally published together with it (the sync workflow checks that the plain tag exists). Dependabot treats both date-stamped families as one series when it starts from the plain tag, and would move the line to `-minimal-` on its first update; starting from `-minimal-` it only considers other `-minimal-` tags. The generator drops the word, and accepts either spelling.

### The lua-resty-core trio

lua-resty-core loads only against one exact lua-nginx-module version and one exact stream-lua-nginx-module API version. Three lines of `modules/modules.yml` are therefore inputs to `bin/generate-deps-env.py` and not necessarily what ends up in `src/.env.dist`:

- `openresty/lua-resty-core` and `openresty/lua-nginx-module` record the newest **stable** tag (Dependabot skips release candidates). The generator ships a release candidate that an official OpenResty bundle includes (`VERIFIED_RESTY_CORE_RC`, `VERIFIED_LUA_NGINX_MODULE_RC`) for as long as the stable tags are behind it, and always derives the lua-nginx-module version from what lua-resty-core requires.
- `openresty/stream-lua-nginx-module` is a commit that Dependabot moves to the head of the default branch. It ships while its API version is the one lua-resty-core requires. Once the branch has moved to another API version, the generator looks up the last commit that still had the right one. A pull request that changes this line and nothing in `src/.env.dist` is that case, and is safe to merge.

## Adding or removing a module

1. Add or remove its entry in `bin/deps_manifest.py`, and its `VER_`/`SHA256_` lines in `bin/templates/deps-env.template`.
2. Add or remove its `- uses: <owner>/<repo>@<ref>` line in `modules/modules.yml`. Use the tag exactly as upstream spells it (`v1.2.3` or `1.2.3`), or a full commit SHA for a dependency marked `is_commit`.
3. Run `make auto-update`.

The generator refuses to run while the two lists differ. Keep `modules/modules.yml` shaped like a composite action (`runs.steps[].uses`) and do not rename it to `action.yml`: Dependabot reads it as one, and nothing else should.

## Not tracked here

- The test-only pins at the bottom of `bin/templates/deps-env.template` (lua-resty-openssl, lua-cjson, memcached) are bumped by hand.
- The GitHub Actions used by the workflows and the Python packages in `bin/requirements.txt` have their own Dependabot entries.
