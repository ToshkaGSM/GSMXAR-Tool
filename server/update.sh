#!/bin/bash
# Existing systemd install only. Never unpack the private bundle into a public directory.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
target=/opt/mtkguard
if [[ $EUID -ne 0 || ! -f $target/.env || ! -f $target/mtkguard_server.py ]]; then
    echo "Expected root and an existing Guard installation in $target." >&2
    exit 1
fi
if [[ $(pwd -P) == "$target" ]]; then
    echo "Extract the package in a private staging directory first." >&2
    exit 1
fi
systemctl is-active --quiet mtkguard.service || { echo "Existing service is not active."; exit 1; }
id mtkguard >/dev/null
if [[ -f $target/offline.key ]] && ! cmp -s offline.key "$target/offline.key"; then
    echo "Existing offline key differs. Check the client pin before rotating it." >&2
    exit 1
fi
if grep -Eq '^[[:space:]]*MTKGUARD_OFFLINE_KEY=' "$target/.env"; then
    echo "Custom MTKGUARD_OFFLINE_KEY detected. Check the key path manually." >&2
    exit 1
fi
/usr/bin/python3 -B selftest.py
backup=$(mktemp -d /var/backups/mtkguard-XXXXXXXX)
files=(guard_public.py guard_protocol.py offline_bot.py offline.key mtkguard_server.py)
for name in "${files[@]}"; do
    if [[ -L $target/$name ]]; then echo "Unexpected symlink for $name."; exit 1; fi
    if [[ -f $target/$name ]]; then cp -p "$target/$name" "$backup/"; fi
done
echo "Backup: $backup"
rollback() {
    trap - ERR
    echo "Update failed. Restoring the previous version." >&2
    for name in "${files[@]}"; do
        if [[ -f $backup/$name ]]; then
            cp -p "$backup/$name" "$target/$name"
        else
            rm -f -- "$target/$name"
        fi
    done
    systemctl restart mtkguard.service
    exit 1
}
trap rollback ERR
for name in "${files[@]}"; do
    install -o root -g "$(id -gn mtkguard)" -m 0640 "$name" "$target/$name"
done
systemctl restart mtkguard.service
sleep 3
systemctl is-active --quiet mtkguard.service
trap - ERR
echo "Guard updated. Test /offline in the configured group."
