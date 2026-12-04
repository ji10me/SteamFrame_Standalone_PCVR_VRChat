#!/usr/bin/env bash
# check-pins.sh [--offline] [pins-file]
# 1. Format of pins.txt: only kinds git (40-hex commit, https URL), file (SHA-256, https URL), image
#    (repository@sha256:<64 hex>, linux/amd64|linux/arm64) and value (a build setting that changes the bytes, e.g. fex-tune-cpu);
#    unique names; every git pin says why it is the commit it is supposed to be:
#      on=refs/heads/<branch> | on=refs/tags/<tag>   an official ref that contains it
#      valve=<proton pin>:<path>                     a submodule pin of Valve's Proton
#      fork-of=<pin>                                 a third-party fork; <pin> is its official base and has an on= or valve= claim itself
# 2. (unless --offline) those claims against the live repositories:
#      valve=  fetch that Proton commit and compare the gitlink at <path> with the commit this file pins
#      on=     the pinned commit must be the tip of, or in the history of, that ref of the repository it is fetched from
#              (GitHub also serves commits that only exist in forks of a repository by their id)
#      fork-of=  the base is an ancestor of the fork's commit, and the fork changes neither .gitmodules nor a submodule, so every
#              submodule of the build is the official project's own
#    Exit 1 on any violation, with both values.
# CI runs this for every build; run it by hand when a pin changes. Rebuilding a release (verify.sh) does not call it: it fetches
# the pinned commits by id, so a branch that is rewritten later does not keep an old release from being verified.
. "$(dirname "$0")/lib.sh"

offline=0
[ "${1:-}" = --offline ] && { offline=1; shift; }
PINS=${1:-$PINS}
[ -f "$PINS" ] || die "no such pins file: $PINS"

bad=0
fail() { printf 'check-pins: %s\n' "$*" >&2; bad=1; }
declare -A kind=() commit=() url=() prov=() official=()
valves=() forks=() ons=()
while read -r -a f; do
  [ ${#f[@]} -gt 0 ] && [[ ${f[0]} != '#'* ]] || continue
  k=${f[0]} n=${f[1]:-} v=${f[2]:-} u=${f[3]:-}
  [[ $n =~ ^[A-Za-z0-9._-]+$ ]] || { fail "bad pin name '$n' in: ${f[*]}"; continue; }
  [ -z "${kind[$n]:-}" ] || fail "$n: duplicate pin name"
  kind[$n]=$k commit[$n]=$v url[$n]=$u
  case $k in
    git)
      [[ $v =~ ^[0-9a-f]{40}$ ]] || fail "$n: '$v' is not a full 40-hex commit id"
      [[ $u =~ ^https://[^[:space:]]+$ ]] || fail "$n: '$u' is not an https URL"
      for t in "${f[@]:4}"; do
        case $t in
          valve=*:*) valves+=("$n ${t#valve=}"); prov[$n]=1 official[$n]=1 ;;
          fork-of=*) forks+=("$n ${t#fork-of=}"); prov[$n]=1 ;;
          on=refs/heads/* | on=refs/tags/*)
            [[ ${t#on=} =~ ^refs/(heads|tags)/[A-Za-z0-9._/-]+$ ]] || fail "$n: bad ref in '$t'"
            ons+=("$n ${t#on=}"); prov[$n]=1 official[$n]=1 ;;
          *) fail "$n: unknown token '$t'" ;;
        esac
      done ;;
    file)
      [[ $v =~ ^[0-9a-f]{64}$ ]] || fail "$n: '$v' is not a SHA-256"
      [[ $u =~ ^https://[^[:space:]]+$ ]] || fail "$n: '$u' is not an https URL"
      [ ${#f[@]} -le 5 ] || fail "$n: too many fields" ;;
    image)
      [[ $v =~ ^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || fail "$n: '$v' is not repository@sha256:<64 hex>"
      [[ $u == linux/amd64 || $u == linux/arm64 ]] || fail "$n: platform '$u' is not linux/amd64 or linux/arm64"
      [ ${#f[@]} -eq 4 ] || fail "$n: image pins have exactly 4 fields" ;;
    value)
      [[ $v =~ ^[a-z0-9][a-z0-9._-]*$ ]] || fail "$n: '$v' is not a plain setting (lower-case letters, digits, . _ -)"
      [ ${#f[@]} -eq 3 ] || fail "$n: value pins have exactly 3 fields" ;;
    *) fail "$n: unknown pin kind '$k' (only git, file, image, value: no tags, no branches)" ;;
  esac
done <"$PINS"
for e in "${forks[@]}"; do
  read -r n ref <<<"$e"
  if [ "${kind[$ref]:-}" != git ]; then fail "$n: fork-of=$ref is not a git pin"
  elif [ -z "${official[$ref]:-}" ]; then fail "$n: fork-of=$ref, which has no on= or valve= claim of its own"; fi
done
for e in "${valves[@]}"; do
  read -r n claim <<<"$e"
  [ "${kind[${claim%%:*}]:-}" = git ] || fail "$n: valve=$claim does not name a git pin"
done
for n in "${!kind[@]}"; do
  [ "${kind[$n]}" = git ] || continue
  [ -n "${prov[$n]:-}" ] || fail "$n: no claim that it is official: add on=refs/heads/<branch> | on=refs/tags/<tag>, valve=, or fork-of="
done
[ $bad = 0 ] || die "$PINS violates the pin format"
log "pin format ok: ${#kind[@]} pins"
[ $offline = 1 ] && exit 0

# valve= claims: the gitlink at <path> in the pinned Proton commit must be exactly the commit pinned here
need git
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git init -q --bare "$tmp/proton"
for e in "${valves[@]}"; do
  read -r n claim <<<"$e"
  proton=${claim%%:*} path=${claim#*:}
  retry git -C "$tmp/proton" fetch -q --depth 1 --filter=blob:none --no-tags "${url[$proton]}" "${commit[$proton]}"
  got=$(git -C "$tmp/proton" ls-tree "${commit[$proton]}" -- "$path" | while read -r mode _ sha _; do [ "$mode" = 160000 ] && echo "$sha"; done)
  if [ "$got" = "${commit[$n]}" ]; then
    log "$n: Proton $proton (${commit[$proton]:0:12}) pins $path at ${commit[$n]}"
  else
    fail "$n: pinned ${commit[$n]} but $proton (${commit[$proton]}) pins $path at '${got:-no gitlink}'"
  fi
done
[ $bad = 0 ] || die "valve= claims do not match Valve's Proton"

# on= claims: the commit must be the tip of, or in the history of, the branch or tag, fetched from the repository of the pin itself
for e in "${ons[@]}"; do
  read -r n ref <<<"$e"
  git init -q --bare "$tmp/on-$n"
  retry git -C "$tmp/on-$n" fetch -q --filter=tree:0 --no-tags "${url[$n]}" "+$ref:refs/pin/ref"
  if git -C "$tmp/on-$n" merge-base --is-ancestor "${commit[$n]}" refs/pin/ref 2>/dev/null; then
    log "$n: ${commit[$n]:0:12} is on $ref of ${url[$n]}"
  else
    fail "$n: ${commit[$n]} is not on $ref of ${url[$n]}"
  fi
done
[ $bad = 0 ] || die "a pin is not on the official ref it names"

# fork-of= claims: the fork descends from its base and changes no submodule. The build fetches submodules from the URLs in the fork's
# .gitmodules at the commits the fork pins, so .gitmodules and every gitlink must be exactly the official project's own.
# Both commits are fetched by id (commits and trees only; the diff needs no blobs) into one repository.
for e in "${forks[@]}"; do
  read -r n b <<<"$e"
  git init -q --bare "$tmp/fork-$n"
  for p in "$b" "$n"; do retry git -C "$tmp/fork-$n" fetch -q --filter=blob:none --no-tags "${url[$p]}" "${commit[$p]}"; done
  if ! GIT_NO_LAZY_FETCH=1 git -C "$tmp/fork-$n" merge-base --is-ancestor "${commit[$b]}" "${commit[$n]}"; then
    fail "$n: ${commit[$n]} does not descend from its base $b (${commit[$b]})"
    continue
  fi
  # a raw diff line is ":<old mode> <new mode> <old id> <new id> <status><TAB><path>"; mode 160000 is a gitlink
  changed=$(git -C "$tmp/fork-$n" diff --raw --no-renames "${commit[$b]}" "${commit[$n]}" |
    awk -F'\t' '{ split($1, m, " ") } $2 == ".gitmodules" || m[1] == ":160000" || m[2] == "160000"')
  if [ -n "$changed" ]; then
    fail "$n: the fork changes a submodule or .gitmodules, so a submodule would no longer be the official project's own:"$'\n'"$changed"
  else
    log "$n: ${commit[$n]:0:12} descends from $b (${commit[$b]:0:12}) and changes no submodule"
  fi
done
[ $bad = 0 ] || die "a fork is not a plain descendant of its official base"
