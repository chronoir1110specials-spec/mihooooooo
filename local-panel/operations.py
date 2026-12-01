import copy
import re
import shlex

from nodes import profile
from remote import run


def collection(records, identifiers):
    if (
        not isinstance(identifiers, list)
        or not identifiers
        or len(set(identifiers)) != len(identifiers)
    ):
        raise ValueError("请选择要导出的节点")
    available = {
        n["id"]: n
        for machine in records.values()
        if "nodes" in machine
        for n in machine["nodes"]
    }
    chosen = []
    names = set()
    for ident in identifiers:
        node = copy.deepcopy(available.get(ident))
        if not node or node["status"] != "运行中" or node.get("internalExit"):
            raise ValueError("选中的节点已删除或停用，请刷新")
        name = node["proxy"]["name"]
        if name in names:
            name += "-" + ident[:8]
        names.add(name)
        node["proxy"]["name"] = name
        chosen.append(node)
    return profile({"nodes": chosen})


def service(client, node, operation):
    ident = node["id"]
    if not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise ValueError("实例编号无效")
    unit = f"local-vps-{ident}.service"
    path = "/opt/local-vps-panel/node-" + ident
    link = "/etc/systemd/system/" + unit
    # All actions target an instance installed by this panel.
    owner = f'test "$(readlink {link})" = {path}/{unit}'
    meter = f"local-vps-meter-{ident}.service"
    meterlink = "/etc/systemd/system/" + meter
    remove_meter = f'if [ "$(readlink {meterlink})" = {path}/{meter} ]; then systemctl disable --now {meter}; rm -f -- {meterlink}; fi'
    wants = f"/etc/systemd/system/multi-user.target.wants/{unit}"
    disable = f'systemctl stop {unit} && if [ -L {wants} ] && [ "$(readlink -f {wants})" = {path}/{unit} ]; then rm {wants}; fi; systemctl daemon-reload'
    commands = {
        "enable": f"systemctl enable --now {unit}",
        "disable": disable,
        "inspect": ":",
        "restart": f"systemctl restart {unit}",
        "start": f"systemctl start {unit}",
        "stop": f"systemctl stop {unit}",
        "logs": f"journalctl -b -u {unit} -n 35 --no-pager -o short-iso",
        "uninstall": f"{remove_meter} && systemctl disable --now {unit} && rm -f -- {link} && systemctl daemon-reload && rm -r -- {path}",
    }
    if operation not in commands:
        raise ValueError("未知服务操作")
    command = f"{owner} && {commands[operation]}"
    if operation not in ("logs", "uninstall"):
        command += f" && systemctl show -p ActiveState --value {unit}"
    if operation == "uninstall":
        command = f"if [ ! -e {path} ] && [ ! -L {link} ]; then exit 0; fi; " + command
    before_lock = (
        "test -d /opt/local-vps-panel || exit 0; " if operation == "uninstall" else ""
    )
    return run(
        client,
        before_lock
        + "flock -w 30 /opt/local-vps-panel/install.lock sh -ec "
        + shlex.quote(command),
    )
