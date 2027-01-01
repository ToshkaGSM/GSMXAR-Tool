#!/bin/bash
# First-time installation on the GSMXAR backend. Run from a verified staging
# folder containing app/, data/, location.conf and mtkclient-channel.service.
set -euo pipefail
umask 027
app=/opt/mtkclient-channel
root=/srv/mtkclient-v3
unit=/etc/systemd/system/mtkclient-channel.service
nginx_conf=/etc/nginx/conf.d/gsmxar.conf
for dst in "$app" "$root" "$unit" nginx.before; do
    test ! -e "$dst" || { echo "Existing path $dst, stopping."; exit 1; }
done
test -n "$CONF_SHA"
test "$(sha256sum "$nginx_conf"|cut -d' ' -f1)" = "$CONF_SHA"
nginx -t
test "$(systemctl is-active mtkguard)" = active
cp -p "$nginx_conf" nginx.before
python3 -I -B - <<'PY'
from pathlib import Path
src=Path("nginx.before").read_text()
mark="    location /mtkguard/ {"
if src.count(mark)!=1 or "/mtkguard/v3/" in src:
    raise SystemExit("Unexpected Guard location")
Path("nginx.after").write_text(src.replace(mark,Path("location.conf").read_text()+"\n"+mark))
PY
installed=0
rollback() {
    if [ "$installed" = 1 ]; then
        cp -p nginx.before "$nginx_conf"
        nginx -t && systemctl reload nginx
    fi
    systemctl disable --now mtkclient-channel.service 2>/dev/null || true
    echo "Installation halted. Original Guard stays on its current port."
}
trap rollback ERR
install -d -o root -g mtkguard -m 750 "$app" "$app/pro3" "$root" "$root/auth" "$root/files"
install -o root -g mtkguard -m 640 app/pro3/*.py "$app/pro3/"
install -o root -g mtkguard -m 640 app/pro3_channel.py "$app/"
install -o root -g mtkguard -m 640 data/catalog.json "$root/"
install -o root -g mtkguard -m 640 data/files/* "$root/files/"
if [ -f data/release.json ]; then
    install -o root -g mtkguard -m 640 data/release.json "$root/"
fi
(
    cd "$app"
    python3 -B -s - <<'PY'
from pro3_channel import audit, metadata, ROOT
import os, json, grp
print("Catalog verified",audit(ROOT))
for row in metadata(ROOT,"catalog")[0]["models"]:
    folder=ROOT/"auth"/row["id"]
    folder.mkdir(mode=0o750)
    os.chown(folder,0,grp.getgrnam("mtkguard").gr_gid)
    info=folder/"profile.json"
    info.write_text(json.dumps(row,ensure_ascii=False,indent=2))
    os.chown(info,0,grp.getgrnam("mtkguard").gr_gid)
    for attr,name in (("da","DA.bin"),("auth","OEM.auth")):
        if row[attr]:
            os.link(ROOT/"files"/row[attr]["sha256"],folder/name)
PY
)
install -o root -g root -m 644 mtkclient-channel.service "$unit"
systemd-analyze verify "$unit"
systemctl daemon-reload
systemctl enable --now mtkclient-channel.service
curl -fsS --retry 5 --retry-connrefused --retry-delay 1 --max-time 5 http://127.0.0.1:8711/health
code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 8 -H "Authorization: Bearer $(printf '%043d' 0)" -H "X-MTK-Hwid: CHECK-ONLY" http://127.0.0.1:8711/catalog.json)
if [ "$code" != 401 ]; then echo "Access check failed ($code)"; false; fi
test "$(sha256sum "$nginx_conf"|cut -d' ' -f1)" = "$CONF_SHA"
installed=1
cat nginx.after > "$nginx_conf"
nginx -t
systemctl reload nginx
curl -fsS --max-time 10 --retry 3 --retry-all-errors --resolve gsmxar.online:443:82.23.248.90 https://gsmxar.online/mtkguard/v3/health
systemctl is-active mtkclient-channel nginx mtkguard gsmxar
trap - ERR
echo "Read-only channel installed"
