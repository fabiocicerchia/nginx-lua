#!/bin/bash
# Run by .github/workflows/dependency-sync.yml on Dependabot's pull requests:
# regenerates every file derived from deps/ and pushes it to the branch.
set -euo pipefail

python3 -m pip install --quiet --break-system-packages -r bin/requirements.txt
make auto-update

git add Dockerfile supported_versions nginx/ src/ docs/TAGS.md README.md fossa-deps.yml
if git diff --cached --quiet; then
    echo "Nothing to commit: the derived files already match deps/."
    exit 0
fi

# "[dependabot skip]" lets Dependabot rebase its pull request over this commit.
git -c user.name="github-actions[bot]" \
    -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    commit -m "Regenerate files derived from deps/ [dependabot skip]"
git push origin "HEAD:${GITHUB_HEAD_REF}"
