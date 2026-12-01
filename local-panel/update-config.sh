#!/bin/sh
set -eu
stage=$1
id=$2
engine=$3
port=$4
transport=$5
dest=/opt/local-vps-panel/node-$id
unit=local-vps-$id.service
link=/etc/systemd/system/$unit
exec 9>/opt/local-vps-panel/install.lock
flock -w 30 9
[ "$(readlink "$link")" = "$dest/$unit" ]
cd "$dest"
if cmp -s server.json "$stage/candidate"; then
    exit 0
fi
case "$engine" in
    mihomo) ./mihomo -t -d "$stage" -f "$stage/candidate" ;;
    sing-box) ./sing-box check -c "$stage/candidate" ;;
    *) exit 1 ;;
esac
active=$(systemctl show -p ActiveState --value "$unit")
install -m 0600 "$stage/candidate" server.next
cp -p server.json server.previous
mv server.next server.json
if [ "$active" = inactive ]; then exit 0; fi
if systemctl restart "$unit" && sleep 1 && systemctl is-active --quiet "$unit"; then
    pid=$(systemctl show -p MainPID --value "$unit")
    ready=yes
    for net in $transport; do
        ss -H "-ln${net}p" "sport = :$port" | grep -Fq "pid=$pid," || ready=no
    done
    if [ "$ready" = yes ]; then exit 0; fi
fi
mv server.previous server.json
systemctl restart "$unit"
exit 1
