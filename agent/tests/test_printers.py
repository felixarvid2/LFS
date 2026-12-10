"""Printers as the agent sees them: lpstat output (captured from a real
cupsd 2.4 with one paused and one unreachable queue) and the health check."""

import datetime as dt
import subprocess

from ai_agent import health, printers

PRINTERS = """\
printer kontor disabled since Thu Dec 10 23:20:01 2026 -
\treason unknown
\tForm mounted:
\tContent types: any
\tDescription: Kontoret
\tAlerts: paused
\tLocation: 
\tUsers allowed:
\t\t(all)
\tDefault port settings:
printer trasig now printing trasig-1.  enabled since Thu Dec 10 23:19:33 2026
\tThe printer may not exist or is unavailable at this time.
\tForm mounted:
\tDescription: trasig
\tAlerts: none
printer hemma is idle.  enabled since Thu Dec 10 22:00:00 2026
\tForm mounted:
\tDescription: 
\tAlerts: media-empty-warning, toner-low-report
"""
ACCEPTING = """\
kontor accepting requests since Thu Dec 10 23:20:01 2026
trasig not accepting requests since Thu Dec 10 23:19:33 2026 -
\tUnderhåll
hemma accepting requests since Thu Dec 10 22:00:00 2026
"""
JOBS = """\
trasig-1                root              1024   Thu Dec 10 23:19:33 2026
kontor-2                felix             2048   Thu Dec 10 23:19:34 2026
min-skrivare-13                           10   Thu Dec 10 23:30:00 2026
"""
OUT = {"-r": "scheduler is running\n", "-d": "system default destination: kontor\n",
       "-l": PRINTERS, "-a": ACCEPTING, "-o": JOBS}


def fake(outputs):
    def run(argv):
        return subprocess.CompletedProcess(argv, 0, outputs.get(argv[1], ""), "")
    return run


def test_parse():
    ps = printers.parse_printers(PRINTERS)
    assert [(p["name"], p["state"], p["printing"]) for p in ps] == [
        ("kontor", "stopped", None), ("trasig", "printing", "trasig-1"), ("hemma", "idle", None)]
    assert ps[0]["message"] is None and ps[0]["reasons"] == ["paused"]
    assert ps[0]["description"] == "Kontoret" and ps[2]["description"] is None
    assert ps[1]["message"].startswith("The printer may not exist")
    assert ps[2]["reasons"] == ["media-empty-warning", "toner-low-report"]
    acc = printers.parse_accepting(ACCEPTING)
    assert acc["trasig"] == {"accepting": False, "reason": "Underhåll"}
    assert acc["kontor"] == {"accepting": True, "reason": None}
    jobs = printers.parse_jobs(JOBS)
    assert [(j["printer"], j["number"], j["owner"]) for j in jobs] == [
        ("trasig", 1, "root"), ("kontor", 2, "felix"), ("min-skrivare", 13, None)]
    assert jobs[0]["size_bytes"] == 1024 and jobs[0]["submitted"].startswith("2026-12-10T23:19:33")


def test_status():
    assert printers.status(fake(OUT), have=lambda: False) == {"installed": False}
    off = printers.status(fake({"-r": "scheduler is not running\n"}), have=lambda: True)
    assert off["running"] is False and off["printers"] == []
    s = printers.status(fake(OUT), have=lambda: True)
    assert s["default"] == "kontor"
    by = {p["name"]: p for p in s["printers"]}
    assert by["kontor"]["default"] and by["kontor"]["jobs"] == 1
    assert by["trasig"]["accepting"] is False and by["trasig"]["rejecting_reason"] == "Underhåll"
    assert by["hemma"]["jobs"] == 0 and len(s["jobs"]) == 3


def test_health():
    local = dt.datetime(2026, 12, 10, 23, 40).astimezone()
    st = printers.status(fake(OUT), have=lambda: True)
    found = {f["id"]: f for f in health.printers(lambda: st, now=local)}
    assert set(found) == {"printer:stopped:kontor"}             # trasig-1 is only 20 min old
    f = found["printer:stopped:kontor"]
    assert f["severity"] == "warning" and "1 job waiting" in f["detail"]
    assert "cupsenable kontor" in f["detail"] and "paused" in f["detail"]

    later = local + dt.timedelta(hours=2)
    found = {f["id"]: f for f in health.printers(lambda: st, now=later)}
    assert set(found) == {"printer:stopped:kontor", "printer:stuck:trasig"}
    assert "1 job has waited" in found["printer:stuck:trasig"]["detail"]
    assert "may not exist" in found["printer:stuck:trasig"]["detail"]

    st["jobs"] = [j for j in st["jobs"] if j["printer"] != "kontor"]
    st["printers"][0]["jobs"] = 0
    [f] = [f for f in health.printers(lambda: st, now=local)]
    assert (f["id"], f["severity"]) == ("printer:stopped:kontor", "info")
    assert health.printers(lambda: {"installed": False}) == []
    assert health.printers(lambda: {"installed": True, "running": False}) == []
