#!/usr/bin/env bash
# Offline integration test: mock only systemctl; use a real local Git remote.
# Run as a non-root user. Never touches the real home or a real service.
set -euo pipefail
((EUID != 0)) || { echo "Run without sudo." >&2; exit 1; }
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home" XDG_CONFIG_HOME="$tmp/home/.config"
export MOCK_SYSTEMCTL_LOG="$tmp/systemctl.log"
mkdir -p "$HOME" "$tmp/bin" "$tmp/installed"
cat > "$tmp/bin/systemctl" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK_SYSTEMCTL_LOG"
if [[ "$*" == *" -p ActiveState --value" ]]; then printf 'active\n'; fi
MOCK
chmod +x "$tmp/bin/systemctl"
export PATH="$tmp/bin:$PATH"
app="$tmp/installed"
for f in .gitignore .gitattributes README.md README.de.md CHANGELOG.md config.example.toml sportityscraper.py install.sh update.sh uninstall.sh systemd tests; do
    cp -a -- "$source_dir/$f" "$app/"
done
cd "$app"
unit="$XDG_CONFIG_HOME/systemd/user/sportityscraper.service"
# First installation creates config but does not enable/start without review.
./install.sh --start
test -f config.toml
test -f "$unit"
! grep -q 'enable --now' "$MOCK_SYSTEMCTL_LOG"
sed -i 's|archive_dir = "archive"|archive_dir = "/tmp/SportityScraper-example-private-archive"|' config.toml
hash="$(sha256sum config.toml)"
# An existing service may not be changed without explicit approval.
if ./install.sh --mount-point /proc; then echo "Unexpected replacement" >&2; exit 1; fi
./install.sh --mount-point /proc --replace-service --start
grep -Fxq 'ExecStartPre=/usr/bin/mountpoint -q /proc' "$unit"
grep -q 'enable --now' "$MOCK_SYSTEMCTL_LOG"
if ./install.sh --replace-service; then echo "Mount check wrongly removed" >&2; exit 1; fi
test "$hash" == "$(sha256sum config.toml)"
grep -Fq "ExecStart=/usr/bin/python3 $app/sportityscraper.py --config $app/config.toml" "$unit"
# A real local Git remote: no network or credentials.
git init -q -b main
git config user.name "Test Fixture"
git config user.email "fixture@example.invalid"
git add .gitignore .gitattributes README.md README.de.md CHANGELOG.md config.example.toml sportityscraper.py install.sh update.sh uninstall.sh systemd tests
git commit -qm initial
git check-ignore -q config.toml
printf 'PRIVATE TEST ONLY\n' > secrets.env
git check-ignore -q secrets.env
git init -q --bare --initial-branch=main "$tmp/remote.git"
git remote add origin "$tmp/remote.git"
git push -qu origin main
git clone -q "$tmp/remote.git" "$tmp/developer"
git -C "$tmp/developer" config user.name "Test Fixture"
git -C "$tmp/developer" config user.email "fixture@example.invalid"
printf '\nLocal integration test update\n' >> "$tmp/developer/CHANGELOG.md"
git -C "$tmp/developer" commit -qam 'update'
git -C "$tmp/developer" push -q
./update.sh
test "$hash" == "$(sha256sum config.toml)"
grep -q '^PRIVATE TEST ONLY$' secrets.env
grep -q '^--user stop sportityscraper.service$' "$MOCK_SYSTEMCTL_LOG"
grep -q '^--user start sportityscraper.service$' "$MOCK_SYSTEMCTL_LOG"
test "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)"
# Local edits must prevent updates, even when remote is unchanged.
printf '\nLocal edit\n' >> README.md
if ./update.sh; then echo "Unexpected dirty update" >&2; exit 1; fi
git restore README.md
# Candidate that tracks a private local file must be refused.
printf '# not a valid repository config\n' > "$tmp/developer/config.toml"
git -C "$tmp/developer" add -f config.toml
git -C "$tmp/developer" commit -qm 'bad candidate'
git -C "$tmp/developer" push -q
old="$(git rev-parse HEAD)"
log_before="$(sha256sum "$MOCK_SYSTEMCTL_LOG")"
if ./update.sh; then echo "Private-config update unexpectedly succeeded" >&2; exit 1; fi
test "$(git rev-parse HEAD)" == "$old"
test "$hash" == "$(sha256sum config.toml)"
test "$log_before" == "$(sha256sum "$MOCK_SYSTEMCTL_LOG")"
# Monitored service removal retains private settings.
./uninstall.sh
test ! -e "$unit"
test "$hash" == "$(sha256sum config.toml)"
test -f secrets.env
grep -q 'disable --now' "$MOCK_SYSTEMCTL_LOG"
printf 'Offline install/update/uninstall integration tests passed.\n'
