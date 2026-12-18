#!/usr/bin/env bash
# Maintainer workstation only. Uses an already signed tag, never handles private keys.
set -euo pipefail
[[ $# == 2 || ( $# == 3 && $3 == --publish ) ]] || {
    echo 'Usage: bash tools/release.sh SOAK_JSON TRUSTED_SIGNERS [--publish]' >&2
    exit 2
}
repo=Amiri04NG/servercore
version=$(git show HEAD:VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
tag=v$version
commit=$(git rev-parse HEAD)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
python3 - "$1" <<'PY'
import json, math, sys
with open(sys.argv[1]) as f:
    data=json.load(f)
keys=('requested','valid','seconds','cpu_error_pp_p95','ram_error_pp_p95')
if not all(type(data.get(k)) in (int,float) and math.isfinite(data[k]) for k in keys):
    sys.exit('Incomplete test report')
if not (data['requested']>=43200 and data['seconds']>=2*data['requested']
        and data['requested']*.99<=data['valid']<=data['requested']
        and all(0<=data[k]<=2 for k in keys[3:])):
    sys.exit('Sampling criteria not met')
PY
git fetch --no-tags "https://github.com/$repo.git" "refs/tags/$tag"
[[ $(git rev-parse 'FETCH_HEAD^{commit}') == "$commit" ]]
git cat-file tag FETCH_HEAD >"$tmp/tag"
[[ $(sed -n '2p' "$tmp/tag") == 'type commit' && $(sed -n '3p' "$tmp/tag") == "tag $tag" ]]
sed -n '/^-----BEGIN SSH SIGNATURE-----$/,$p' "$tmp/tag" >"$tmp/signature"
sed '/^-----BEGIN SSH SIGNATURE-----$/,$d' "$tmp/tag" |
    ssh-keygen -Y verify -I servercore -n git -f "$2" -s "$tmp/signature"
result=$(gh run list -R "$repo" --workflow validate.yml --commit "$commit" --event push --branch main --limit 1 --json conclusion --jq '.[0].conclusion')
[[ $result == success ]] || { echo 'No passing validation for this commit' >&2; exit 1; }
file=ServerCore-$version.tar.gz
git archive --prefix="ServerCore-$version/" --format=tar.gz "$commit" >"$tmp/$file"
(cd "$tmp" && sha256sum "$file" >SHA256SUMS && cat SHA256SUMS)
git show HEAD:CHANGELOG.md | awk -v ver="$version" '/^## / {active=($2==ver);next} active' >"$tmp/notes"
grep -q '[[:alnum:]]' "$tmp/notes"
if [[ ${3:-} == --publish ]]; then
    gh release create "$tag" -R "$repo" --verify-tag --title "ServerCore $version" --notes-file "$tmp/notes" "$tmp/$file" "$tmp/SHA256SUMS"
else
    echo 'Preflight passed. No release published.'
fi
