#!/usr/bin/env bash
# Rewrite every `uses: owner/repo@tag` in .github/workflows/*.yml to `uses: owner/repo@<full sha> # <tag>`.
# Needs network access to github.com (git ls-remote). Annotated tags are dereferenced to the commit.
set -euo pipefail
cd "$(dirname "$0")/../.."
for f in .github/workflows/*.yml; do
  grep -oE 'uses: [A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(/[A-Za-z0-9_./-]+)?@[A-Za-z0-9_.-]+$' "$f" | sort -u | while read -r _ ref; do
    repo="${ref%@*}"; tag="${ref#*@}"; repo="$(echo "$repo" | cut -d/ -f1,2)"
    [[ "$tag" =~ ^[0-9a-f]{40}$ ]] && continue
    # git ls-remote needs no API token; the peeled ^{} line is the commit an annotated tag points at.
    refs="$(git ls-remote "https://github.com/$repo" "refs/tags/$tag" "refs/tags/$tag^{}")"
    sha="$(echo "$refs" | awk '/\^\{\}$/ {print $1}')"
    [[ -z "$sha" ]] && sha="$(echo "$refs" | awk 'NR==1 {print $1}')"
    [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "cannot resolve $repo@$tag" >&2; exit 1; }
    sed -i -E "s#(uses: ${ref%@*})@${tag}\$#\\1@${sha} \# ${tag}#" "$f"
    echo "$f: ${ref%@*}@$tag -> $sha"
  done
done
