import copy
import time
from datetime import datetime, timezone, timedelta

from control import collect, issue, notify, sync_machine
from policies import META, event, inventory


def snapshot(state):
    data = state.vault.data
    if data is None or not data.get(META, {}).get("preferences", {}).get("auto"):
        return None
    return copy.deepcopy(data)


def tick(state):
    with state.mutex:
        data = snapshot(state)
        if data is None:
            return
        ids = [m["id"] for m in inventory(data) if m["pin"] and m["nodes"]]
        certs = list(data[META]["certs"])
    # Collect every machine before evaluating a quota spanning several exits.
    for phase in ("collect", "sync"):
        for ident in ids:
            with state.mutex:
                data = snapshot(state)
                if data is None:
                    return
                m = data.get(ident)
                if m is None:
                    continue
                try:
                    if phase == "collect":
                        collect(data, m)
                    else:
                        sync_machine(data, m, state.vault.save)
                    status = "online"
                except Exception:
                    status = "error"
                if m.get("health") != status:
                    event(data[META], status, m["name"])
                    m["health"] = status
                state.vault.save(data)
            time.sleep(0.02)
    current = datetime.now(timezone.utc)
    for ident in certs:
        with state.mutex:
            data = snapshot(state)
            if data is None:
                return
            cert = data[META]["certs"].get(ident)
            if (
                not cert
                or not cert.get("expires")
                or datetime.fromisoformat(cert["expires"]) - current
                > timedelta(days=30)
            ):
                continue
            if cert.get("expiryAlert") != cert["expires"]:
                event(data[META], "cert-expiring", cert["name"])
                cert["expiryAlert"] = cert["expires"]
                state.vault.save(data)
            if (
                cert["provider"] == "import"
                or current.timestamp() - cert.get("lastAttempt", 0) < 86400
            ):
                continue
            cert["lastAttempt"] = current.timestamp()
            state.vault.save(data)
            before = copy.deepcopy(cert)
        try:
            issue(cert, state.vault.path.parent, scheduled=True)
            kind = "cert-renew"
        except Exception:
            kind = "cert-error"
        with state.mutex:
            data = snapshot(state)
            if data is not None and data[META]["certs"].get(ident) == before:
                data[META]["certs"][ident] = cert
                event(data[META], kind, cert["name"])
                state.vault.save(data)
    with state.mutex:
        records = snapshot(state)
        if records is None:
            return
        settings = records[META]
        thresholds = settings["preferences"].get("thresholds", [80, 95, 100])
        for m in inventory(records):
            used = max(
                0,
                sum(sum(n.get("bytes", [0, 0])) for n in m["nodes"])
                - m.get("trafficOffset", 0),
            )
            markers = {
                f"node-quota-{t}"
                for t in thresholds
                if m.get("quotaGB") and used * 100 >= m["quotaGB"] * 1e9 * t
            }
            if (
                m.get("expires")
                and m["expires"] <= (current + timedelta(days=7)).date().isoformat()
            ):
                markers.add("node-expiring")
            update_alerts(settings, m, markers)
        for u in settings["users"].values():
            used = sum(u["usage"].values())
            markers = {
                f"user-quota-{t}"
                for t in thresholds
                if u["quota"] and used * 100 >= u["quota"] * t
            }
            if u.get("expires") and datetime.fromisoformat(u["expires"]) <= current:
                markers.add("user-expired")
            update_alerts(settings, u, markers)
        for job in settings.get("schedules", {}).values():
            if time.time() < job["next"]:
                continue
            channel = settings["channels"].get(job["channel"])
            if channel and channel["enabled"]:
                import uuid

                settings.setdefault("deliveries", []).append(
                    {
                        "id": uuid.uuid4().hex,
                        "channel": channel["id"],
                        "kind": job["name"],
                        "message": f"{len(inventory(records))} 台机器 · {len(settings['users'])} 位用户",
                        "attempt": 0,
                        "after": 0,
                    }
                )
            job["next"] = time.time() + job["interval"] * 60
        state.vault.save(records)


def update_alerts(settings, item, markers):
    for marker in sorted(markers - set(item.get("alertMarkers", []))):
        event(settings, marker, item["name"])
    item["alertMarkers"] = sorted(markers)


def monitor(state):
    while True:
        time.sleep(30)
        try:
            tick(state)
        except Exception as exc:
            with state.mutex:
                data = snapshot(state)
                if data is not None:
                    event(data[META], "scheduler-error", type(exc).__name__)
                    state.vault.save(data)


def deliver_notifications(state):
    while True:
        time.sleep(2)
        with state.mutex:
            data = state.vault.data
            if data is None:
                continue
            settings = data.get(META, {})
            job = next(
                (
                    j
                    for j in settings.get("deliveries", [])
                    if j["after"] <= time.time()
                ),
                None,
            )
            if not job:
                continue
            channel = settings["channels"].get(job["channel"])
        success = False
        if channel and channel["enabled"]:
            try:
                notify(channel, "VPS " + job["kind"], job["message"])
                success = True
            except Exception:
                pass
        with state.mutex:
            if state.vault.data is None:
                continue
            data = copy.deepcopy(state.vault.data)
            settings = data.get(META, {})
            current = next(
                (j for j in settings.get("deliveries", []) if j["id"] == job["id"]),
                None,
            )
            if not current:
                continue
            current["attempt"] += 1
            if success or not channel or current["attempt"] >= 3:
                settings["deliveries"].remove(current)
                event(
                    settings,
                    "notification-delivered" if success else "notification-failed",
                    job["kind"],
                )
            else:
                current["after"] = time.time() + 60 * current["attempt"]
            state.vault.save(data)
