#!/usr/bin/env bash
# Builds the release package: what somebody who runs Correl8 needs, and nothing else. The release workflow calls this,
# and so can you:  scripts/package.sh VERSION IMAGE [OUTDIR]
#   VERSION  such as 0.2.0
#   IMAGE    the published image, best with its digest: ghcr.io/dboudreau00/correl8:0.2.0@sha256:...
set -euo pipefail

[ $# -ge 2 ] || { echo "usage: scripts/package.sh VERSION IMAGE [OUTDIR]" >&2; exit 2; }
version=$1 image=$2 out=${3:-dist}
root=$(cd "$(dirname "$0")/.." && pwd -P)
printf '%s' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$' || { echo "not a version: $version" >&2; exit 2; }
printf '%s' "$image" | grep -Eq '^[a-z0-9._:/-]+(:[0-9A-Za-z._-]+)?(@sha256:[0-9a-f]{64})?$' || { echo "not an image name: $image" >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
dir=$work/correl8           # one name for every version, so a new release unpacks over the old and keeps .env
mkdir "$dir"

# The same compose file, with the published image as its default and nothing to build.
# shellcheck disable=SC2016  # the ${...} and the backticks are text in the file, not for this shell
sed -e "s|\${CORREL8_IMAGE:-correl8:local}|\${CORREL8_IMAGE:-$image}|" -e '/^  build: \.$/d' \
    -e '/^  # A checkout builds its own image/d' \
    -e 's/By hand, from a checkout: .*/Run `.\/install.sh --help` for what it can do./' "$root/compose.yml" > "$dir/compose.yml"
grep -qF "\${CORREL8_IMAGE:-$image}" "$dir/compose.yml" || { echo "compose.yml has no image line to replace" >&2; exit 1; }
! grep -Eq '^[[:space:]]*build:' "$dir/compose.yml" || { echo "compose.yml still builds" >&2; exit 1; }

cp "$root/install.sh" "$root/.env.example" "$root/LICENSE" "$root/NOTICE.md" "$dir/"
sed "s/@VERSION@/$version/g" "$root/scripts/INSTALL.md" > "$dir/INSTALL.md"
chmod 755 "$dir" "$dir/install.sh"
chmod 644 "$dir/compose.yml" "$dir/.env.example" "$dir/LICENSE" "$dir/NOTICE.md" "$dir/INSTALL.md"

mkdir -p "$out"
name=correl8-$version.tar.gz
tar -C "$work" --owner=0 --group=0 --sort=name -czf "$out/$name" correl8
(cd "$out" && sha256sum "$name" > SHA256SUMS)
echo "$out/$name"
