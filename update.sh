#!/usr/bin/env bash
# Fetch and validate a fast-forward update before interrupting the service.
set -euo pipefail
app_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$app_dir"
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
if [[ "${1:-}" == -h || "${1:-}" == --help ]]; then
    printf 'Usage: ./update.sh\nFetches the configured upstream, tests it offline, then updates a clean checkout and restarts an active user service.\n'
    exit 0
fi
(($# == 0)) || die "No arguments expected."
((EUID != 0)) || die "Run without sudo."
command -v git >/dev/null || die "git not found"
[[ "$(git rev-parse --show-toplevel 2>/dev/null)" == "$app_dir" ]] || die "Not a SportityScraper Git checkout"
[[ -f config.toml ]] || die "Missing config.toml"
[[ -z "$(git status --porcelain --untracked-files=normal)" ]] || die "Commit or move local changes before updating."
branch="$(git symbolic-ref --quiet --short HEAD)" || die "Checkout a branch before updating."
upstream="$(git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null)" || die "No upstream configured yet."
old="$(git rev-parse HEAD)"
git fetch --prune
target="$(git rev-parse "$upstream")"
if [[ "$old" == "$target" ]]; then
    printf 'Already up to date.\n'; exit 0
fi
git merge-base --is-ancestor "$old" "$target" || die "Branch is ahead of or diverged from upstream; update manually."
# Refuse a candidate that mistakenly tracks private runtime files. Check
# before running its tests and before stopping the currently active service.
while IFS= read -r -d '' private_path; do
    case "$private_path" in
        config.toml|config.local.toml|secrets.env|.env|.env.*|archive/*|.sportityscraper/*|*.sqlite3|*.sqlite3-*|*.pem|*.key)
            die "Upstream tracks private file: $private_path" ;;
    esac
done < <(git ls-tree -r --name-only -z "$target")
# Test exact target commit in an isolated worktree. No external service calls.
tmp="$(mktemp -d)"
worktree="$tmp/checkout"
cleanup() {
    if [[ -d "$worktree" ]]; then git worktree remove --force "$worktree" >/dev/null 2>&1 || true; fi
    rmdir "$tmp" 2>/dev/null || true
}
trap cleanup EXIT
git worktree add --quiet --detach "$worktree" "$target"
(
    cd -- "$worktree"
    /usr/bin/python3 -m unittest discover -s tests -v
    /usr/bin/python3 -c 'import sys; from pathlib import Path; from sportityscraper import load_config; load_config(Path(sys.argv[1]))' "$app_dir/config.toml"
) || die "Candidate did not pass tests/config validation; running installation unchanged."
[[ "$(git rev-parse HEAD)" == "$old" && "$(git symbolic-ref --quiet --short HEAD)" == "$branch" && -z "$(git status --porcelain --untracked-files=normal)" ]] || die "Checkout changed during validation."
state="$(systemctl --user show sportityscraper.service -p ActiveState --value)" || die "Cannot query user service"
case "$state" in
    active|activating|reloading|refreshing) restart=true ;;
    inactive|failed) restart=false ;;
    *) die "Unexpected service state: $state; retry when stable." ;;
esac
if "$restart"; then
    systemctl --user stop sportityscraper.service
fi
if ! git merge --ff-only "$target"; then
    if "$restart" && [[ "$(git rev-parse HEAD)" == "$old" ]]; then
        systemctl --user start sportityscraper.service || true
    fi
    die "Fast-forward failed; previous revision: $old"
fi
if "$restart"; then
    systemctl --user start sportityscraper.service || die "Updated but service failed to start. Previous revision: $old. Check journalctl."
fi
printf 'Updated %s -> %s\n' "$old" "$target"
printf 'Configuration, archive and installed service unit retained.\n'
if ! git diff --quiet "$old" "$target" -- systemd/sportityscraper.service; then
    printf 'Service template changed; review and run install.sh with your mount/replace options if necessary.\n'
fi
