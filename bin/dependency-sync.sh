#!/bin/bash
# The steps of .github/workflows/dependency-sync.yml, which finishes the pull
# requests Dependabot opens against deps/ (see deps/README.md).
#
# Usage, from the root of the checkout to work on:
#   bin/dependency-sync.sh regenerate          rebuild every file derived from deps/
#   bin/dependency-sync.sh check-base-images   check that every base image exists for amd64 and arm64v8
#   bin/dependency-sync.sh test                run the unit tests in bin/
#   bin/dependency-sync.sh package PATCH       write the changes to the generated files to PATCH
#   bin/dependency-sync.sh push PATCH BRANCH   apply PATCH, commit it and push it to BRANCH
#
# package records changed=true or changed=false in $GITHUB_OUTPUT when it is
# set. push needs PUSH_TOKEN and GITHUB_REPOSITORY in the environment.
set -euo pipefail

# The files the generators own. The root Dockerfile is rewritten by
# generate-dockerfiles as well and is left out on purpose: it has never been
# part of the automated update.
GENERATED_FILES=(supported_versions nginx/ src/ docs/TAGS.md README.md fossa-deps.yml)
# The same set, as a pattern for the paths in a patch. git quotes unusual
# paths, which the pattern rejects, and refuses ".." on its own.
GENERATED_PATHS='^(supported_versions|README\.md|fossa-deps\.yml|docs/TAGS\.md|src/[^"]+|nginx/[^"]+)$'

usage() {
    sed -n '5,10p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

regenerate() {
    make auto-update

    if grep -n "RECOMPUTE_REQUIRED" src/.env.dist; then
        echo "::error file=src/.env.dist::A source archive could not be downloaded, so its SHA256 is missing. Re-run this job; if it keeps failing, the tag may not exist upstream."
        return 1
    fi
}

# The images are built FROM <arch>/<distro>:<tag>. AlmaLinux is tracked
# through its "-minimal-" tag, so the plain tag the build uses is only assumed
# to exist: check it, and the others, before CircleCI tries.
check_base_images() {
    local name tag arch image failed=0

    while IFS='=' read -r name tag; do
        case "$name" in nginx_* | '') continue ;; esac
        for arch in amd64 arm64v8; do
            image="$arch/$name:$tag"
            if docker manifest inspect "$image" >/dev/null; then
                echo "ok: $image"
            else
                echo "::error file=supported_versions::$image does not exist on Docker Hub, so the $name images cannot be built on it."
                failed=1
            fi
        done
    done <supported_versions

    return "$failed"
}

run_tests() {
    python3 -m unittest discover --start-directory bin --pattern 'test_*.py'
}

package() {
    local patch="$1" changed=false

    git add "${GENERATED_FILES[@]}"

    if git diff --cached --quiet; then
        echo "Nothing to commit: the derived files already match deps/."
    else
        mkdir -p "$(dirname "$patch")"
        git diff --cached --binary --no-renames >"$patch"
        git diff --cached --stat
        changed=true
    fi

    echo "changed=$changed" >>"${GITHUB_OUTPUT:-/dev/null}"
}

push() {
    local patch="$1" branch="$2" outside
    : "${PUSH_TOKEN:?PUSH_TOKEN is not set}" "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is not set}"

    # The patch was built by a job that ran the branch's code. Accept it only
    # if it stays inside the files the generators own.
    outside=$(git apply --numstat "$patch" | cut -f3- | grep -Ev "$GENERATED_PATHS" || true)
    if [ -n "$outside" ]; then
        echo "::error::The regenerated patch touches files outside the generated set:"
        printf '%s\n' "$outside"
        return 1
    fi

    git apply --index "$patch"
    git -c user.name="github-actions[bot]" \
        -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit --quiet -m "deps: regenerate files derived from deps/ [dependabot skip]"

    # Not a force push: if Dependabot moved the branch while this ran, the
    # push is rejected and the run for the new head takes over.
    git push "https://x-access-token:${PUSH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" \
        "HEAD:refs/heads/${branch}"
}

main() {
    case "${1:-}" in
    regenerate) regenerate ;;
    check-base-images) check_base_images ;;
    test) run_tests ;;
    package)
        [ $# -eq 2 ] || usage
        package "$2"
        ;;
    push)
        [ $# -eq 3 ] || usage
        push "$2" "$3"
        ;;
    *) usage ;;
    esac
}

main "$@"
