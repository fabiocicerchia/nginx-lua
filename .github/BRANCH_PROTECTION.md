# Branch Protection Setup Guide

Follow the [OpenSSF SCM Best Practices Guide](https://best.openssf.org/SCM-BestPractices/)
to configure branch protection for your repository.

## Recommended Settings for `main` / `master` branch

### Required (OpenSSF Scorecard checks these)

- [x] **Require a pull request before merging**
  - Required approving reviews: 0. GitHub never lets an author approve their
    own PR, so on a single-maintainer repo 1 makes `main` unmergeable
  - Dismiss stale pull request approvals when new commits are pushed
  - Do not require review from Code Owners, for the same reason

- [x] **Require status checks to pass before merging**
  - Add your CI/test workflow as a required check
  - Leave "require branches to be up to date" off — it serialises merges behind
    a rebase per PR for a race these repos do not have

- [x] **Require signed commits** (if using Sigstore/GPG)

- [x] **Do not allow force pushes**

- [x] **Do not allow deletions**

### Recommended

- [x] **Require conversation resolution before merging**
- [x] **Require linear history** (encourages rebase/squash merges)
- [x] **Include administrators** in branch protection rules

## How to Set Up

### Via GitHub UI

1. Go to **Settings** > **Branches**
1. Click **Add branch protection rule**
1. Set **Branch name pattern** to `main` (or `master`)
1. Enable the settings listed above
1. Click **Create** / **Save changes**

### Via GitHub CLI

```bash
gh api repos/{owner}/{repo}/branches/main/protection \
  --method PUT \
  --field required_pull_request_reviews='{"required_approving_review_count":0,"dismiss_stale_reviews":true}' \
  --field required_status_checks='{"strict":false,"contexts":["ci"]}' \
  --field enforce_admins=true \
  --field restrictions=null \
  --field allow_force_pushes=false \
  --field allow_deletions=false
```

## Verification

After setting up branch protection, you can verify your configuration
using [OpenSSF Scorecard](https://scorecard.dev/):

```bash
scorecard --repo=github.com/fabiocicerchia/nginx-lua --checks=Branch-Protection
```

Or check the **Branch-Protection** check on your
[Scorecard results page](https://scorecard.dev/viewer/).
