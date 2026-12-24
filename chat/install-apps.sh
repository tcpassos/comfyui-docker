#!/bin/bash
# =============================================================================
#  Install arthouse and mcp-danbooru from GitHub into the volume, at the refs the
#  template names (ARTHOUSE_REF, DANBOORU_REF: a branch, a tag or a commit).
#
#  Each app is installed once per commit: the commit a ref points to is resolved
#  first, and an app already installed at that commit is kept as it is. Without
#  network, the last installed version is used. Everything lives under
#  /workspace, so a stopped pod comes back without reinstalling.
#
#  usage: arthouse-install-apps arthouse|danbooru
# =============================================================================
set -euo pipefail

APPS="${WORKSPACE:-/workspace}/apps"
export UV_CACHE_DIR="${WORKSPACE:-/workspace}/.uv-cache"
# venvs point at their interpreter, so the interpreter must outlive the container too
export UV_PYTHON_INSTALL_DIR="${WORKSPACE:-/workspace}/.uv-python"
mkdir -p "$APPS"

say() { echo "[install] $*"; }

resolve() {  # resolve <repo url> <ref> -> commit sha (empty when offline)
    local repo="$1" ref="$2"
    if [[ "$ref" =~ ^[0-9a-f]{40}$ ]]; then echo "$ref"; return; fi
    # An annotated tag is listed twice: the tag object, then the commit it points to
    # (`^{}`). Take the commit; a branch or a lightweight tag has only the one line.
    git ls-remote "$repo" "refs/heads/$ref" "refs/tags/$ref" "refs/tags/$ref^{}" 2>/dev/null \
        | awk '$2 ~ /\^\{\}$/ {peeled = $1} NR == 1 {first = $1} END {print peeled ? peeled : first}'
}

installed() { cat "$1/.installed-commit" 2>/dev/null || true; }

install_arthouse() {
    # Each commit gets its own folder, never moved (a venv holds absolute paths);
    # $APPS/arthouse is a link to the one in use.
    local link="$APPS/arthouse" repo="${ARTHOUSE_REPO:-https://github.com/tcpassos/arthouse}"
    local ref="${ARTHOUSE_REF:-main}" sha
    sha="$(resolve "$repo" "$ref")"
    if [[ -z "$sha" ]]; then
        [[ -n "$(installed "$link")" ]] && { say "arthouse: offline, keeping $(installed "$link")"; return; }
        say "arthouse: cannot reach $repo and nothing is installed"; exit 1
    fi
    if [[ "$(installed "$link")" == "$sha" ]]; then say "arthouse: $ref already at $sha"; return; fi
    say "arthouse: installing $ref ($sha)"
    local dir="$APPS/arthouse-$sha"
    rm -rf "$dir" && mkdir -p "$dir"
    git -C "$dir" init -q
    git -C "$dir" fetch -q --depth 1 "$repo" "$sha"
    git -C "$dir" checkout -q FETCH_HEAD
    (cd "$dir" && UV_PROJECT_ENVIRONMENT="$dir/.venv" uv sync --frozen --no-dev --python 3.12 -q)
    echo "$sha" > "$dir/.installed-commit"
    ln -sfn "$dir" "$link.new" && mv -T "$link.new" "$link"
    # keep only the version in use
    find "$APPS" -maxdepth 1 -name 'arthouse-*' ! -name "arthouse-$sha" -exec rm -rf {} +
    # and nothing from before the rename (the project was called easel until 0.7.0)
    find "$APPS" -maxdepth 1 \( -name 'easel' -o -name 'easel-*' \) -exec rm -rf {} +
    say "arthouse: ready at $sha"
}

install_danbooru() {
    local dir="$APPS/mcp-danbooru"
    local repo="${DANBOORU_REPO:-https://github.com/tcpassos/mcp-danbooru}"
    local ref="${DANBOORU_REF:-v0.3.0}" sha
    sha="$(resolve "$repo" "$ref")"
    if [[ -z "$sha" ]]; then
        [[ -n "$(installed "$dir")" ]] && { say "danbooru: offline, keeping $(installed "$dir")"; return; }
        say "danbooru: cannot reach $repo and nothing is installed"; exit 1
    fi
    if [[ "$(installed "$dir")" == "$sha" ]]; then say "danbooru: $ref already at $sha"; return; fi
    say "danbooru: installing $ref ($sha)"
    rm -rf "$dir"
    uv venv -q "$dir" --python 3.12
    # no package name: it changed with the repository's (mcp-danbooru-characters until 0.2.0)
    uv pip install -q --python "$dir/bin/python" "git+${repo}@${sha}"
    # the embedding model for suggest_tags, into the volume, once
    "$dir/bin/python" -c "from mcp_danbooru.tag_search import warm; warm()"
    echo "$sha" > "$dir/.installed-commit"
    say "danbooru: ready at $sha"
}

case "${1:-}" in
    arthouse) install_arthouse ;;
    danbooru) install_danbooru ;;
    *) echo "usage: $0 arthouse|danbooru" >&2; exit 2 ;;
esac
