#!/bin/sh
set -eu
stage=$1
id=$2
engine=$3
operation=$4
dest=/opt/local-vps-panel/node-$id
unit=local-vps-$id.service
exec 9>/opt/local-vps-panel/install.lock
flock -w 30 9
[ "$(readlink "/etc/systemd/system/$unit")" = "$dest/$unit" ]
cd "$dest"
if [ "$operation" = rollback ]; then
    [ -f "$engine.previous" ] || { echo '无可回退版本'; exit 1; }
    install -m 0755 "$engine.previous" "$engine.next"
else
    install -m 0755 "$stage/new-core" "$engine.next"
fi
case "$engine" in
    sing-box) ./"$engine.next" check -c server.json ;;
    mihomo) ./"$engine.next" -t -d "$stage" -f "$dest/server.json" ;;
    *) exit 1 ;;
esac
if cmp -s "$engine.next" "$engine"; then rm "$engine.next"; exit 0; fi
cp -p "$engine" "$engine.restore"
restore() { mv "$engine.restore" "$engine"; systemctl restart "$unit" || true; }
trap restore EXIT
trap 'exit 1' INT TERM HUP
mv "$engine.next" "$engine"
systemctl restart "$unit"
sleep 2
systemctl is-active --quiet "$unit"
trap - EXIT INT TERM HUP
mv "$engine.restore" "$engine.previous"
