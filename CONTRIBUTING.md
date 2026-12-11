# Contributing

Thanks for taking the time to contribute!

## Getting started

1. Fork and clone the repo.
1. Install pre-commit hooks: `pre-commit install` (see `.pre-commit-config.yaml`).
1. Create a branch: `git checkout -b feat/short-description`.

## Making changes

- Keep changes focused; one logical change per PR.
- Update `docs/` and `examples/` when behavior changes.
- Ensure CI (`code-quality` + `security`) passes.

Don't edit `CHANGELOG.md` by hand — it's generated from commit messages by
release-please (see [Releases](#releases)).

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`,
`fix:`, `docs:`, `chore:`, etc. This keeps history readable and drives the
version bump: `fix:` → patch, `feat:` → minor, `feat!:` or a
`BREAKING CHANGE:` footer → major.

## Releases

Releases are automated by [release-please](.github/workflows/release.yml);
you don't tag or edit the changelog manually.

1. Merge `feat:`/`fix:` PRs into `main` as normal — **no tag is created**.
1. release-please keeps an open **release PR** ("chore: release X.Y.Z"),
   recalculating the next version and changelog on every merge.
1. When you're ready to ship, **merge the release PR** — that (and only that)
   creates the `vX.Y.Z` tag and the GitHub Release.

So `main` is not released per-commit: changes accumulate into the release PR,
and merging it is the deliberate release step.

The workflow runs release-please twice, and the order matters. The release is
cut as a *draft* (`"draft": true` in `release-please-config.json`) — the only
way to attach assets, since releases are immutable — and a draft has no tag
until it is published, so computing the next release PR in the same invocation
leaves release-please with no anchor: it walks the whole history and opens a PR
re-releasing everything. Phase 1 (`release-please`) cuts
the release, the jobs in between attach assets and publish the draft, and phase
2 (`release-pr`) computes the next release PR once the tag exists.

## Pull requests

Fill out the PR template, link related issues, and request review. Be kind. By
participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

Contributions are licensed under the [Apache 2.0](LICENSE) license.
