#!/bin/sh
set -eu
stage=$1
id=$2
port=$3
transport=$4
engine=${5:-sing-box}
root=/opt/local-vps-panel
dest=$root/node-$id
unit=local-vps-$id.service
svcuser=vps-$(printf '%.20s' "$id")
link=/etc/systemd/system/$unit
meter=local-vps-meter-$id.service
meterlink=/etc/systemd/system/$meter
umask 077
[ "$(id -u)" = 0 ] || { echo "部署需要 root"; exit 1; }
command -v ss >/dev/null && command -v flock >/dev/null || { echo "缺少 ss 或 flock"; exit 1; }
systemctl show-environment >/dev/null
version=$(systemctl --version | awk 'NR == 1 {print $2}')
[ "$version" -ge 240 ] || { echo "需要 systemd 240 或更新版本"; exit 1; }
install -d -m 0755 "$root"
exec 9>"$root/install.lock"
flock -w 30 9
socket() {
    for net in $transport; do ss -H "-ln$net" "sport = :$port"; done
}
listening() {
    pid=$(systemctl show -p MainPID --value "$unit")
    for net in $transport; do
        ss -H "-ln${net}p" "sport = :$port" | grep -Fq "pid=$pid," || return 1
    done
}
owns_unit() { [ "$(readlink "$link")" = "$dest/$unit" ]; }
if [ -e "$dest" ]; then
    if cmp -s "$stage/server.json" "$dest/server.json" && owns_unit && systemctl is-active --quiet "$unit" && listening; then
        exit 0
    fi
    echo "存在同名未就绪实例，请检查 $unit"
    exit 1
fi
[ ! -e "$link" ] && [ ! -L "$link" ] || { echo "服务名称已占用"; exit 1; }
listeners=$(socket)
[ -z "$listeners" ] || { echo "所选端口已占用"; exit 1; }
mkdir -m 0755 "$dest"
cleanup() {
    if [ "$(readlink "$meterlink")" = "$dest/$meter" ]; then
        systemctl disable --now "$meter" >/dev/null 2>&1 || true
        rm -f "$meterlink"
    fi
    if owns_unit; then
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "$link"
        systemctl daemon-reload || true
    fi
    rm -rf -- "$dest"
}
trap 'cleanup' EXIT
trap 'exit 1' HUP INT TERM
install -m 0755 "$stage/$engine" "$dest/$engine"
install -m 0600 "$stage/server.json" "$dest/server.json"
case "$engine" in
    sing-box)
        "$dest/$engine" check -c "$dest/server.json"
        input="StandardInput=file:$dest/server.json"
        launch="$dest/sing-box run -c stdin" ;;
    mihomo)
        [ "$version" -ge 247 ] || { echo "需要 systemd 247 或更新版本"; exit 1; }
        command -v python3 >/dev/null || { echo "需要 python3 采集流量"; exit 1; }
        "$dest/$engine" -t -d "$stage" -f "$dest/server.json"
        input="LoadCredential=node.yaml:$dest/server.json"
        launch="$dest/mihomo -d /run/$svcuser -f \${CREDENTIALS_DIRECTORY}/node.yaml" ;;
    *) exit 1 ;;
esac
cat >"$dest/$unit" <<EOF
[Unit]
Description=Local VPS panel instance $id
After=network-online.target

[Service]
User=$svcuser
DynamicUser=yes
RuntimeDirectory=$svcuser
RuntimeDirectoryMode=0700
$input
ExecStart=$launch
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 "$dest/$unit"
ln -s "$dest/$unit" "$link"
if [ "$engine" = mihomo ]; then
    install -m 0644 "$stage/meter.py" "$dest/meter.py"
    cat >"$dest/$meter" <<EOF
[Unit]
Description=VPS traffic counters $id
After=$unit

[Service]
User=$svcuser
DynamicUser=yes
StateDirectory=$svcuser-meter
StateDirectoryMode=0700
ExecStart=/usr/bin/env python3 $dest/meter.py /run/$svcuser/controller.sock /var/lib/$svcuser-meter
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
RestrictAddressFamilies=AF_UNIX

[Install]
WantedBy=multi-user.target
EOF
    chmod 0644 "$dest/$meter"
    ln -s "$dest/$meter" "$meterlink"
fi
systemctl daemon-reload
systemctl enable --now "$unit"
if [ "$engine" = mihomo ]; then systemctl enable --now "$meter"; fi
sleep 1
systemctl is-active --quiet "$unit" && listening || { echo "服务未监听所选端口"; exit 1; }
trap - EXIT HUP INT TERM
