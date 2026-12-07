#!/usr/bin/env python3
"""unreal_link_test.py - read/write one variable on the machine actor through
Unreal's Remote Control web server (default http://127.0.0.1:30010).

Usage:
  python unreal_link_test.py "<editor object path>" read  Target_X_cm
  python unreal_link_test.py "<editor object path>" write Target_X_cm 50
  python unreal_link_test.py "<editor object path>" write Direct_Mode true
Add --pie to talk to the copy that runs during Play / Simulate.

Object path example (ask the agent for yours):
  /Game/Maps/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_0
"""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:30010"


def pie_path(path):
    """Editor path -> path of the same actor while Play/Simulate is running."""
    pkg, rest = path.split(".", 1)
    folder, name = pkg.rsplit("/", 1)
    return "%s/UEDPIE_0_%s.%s" % (folder, name, rest)


def put(route, body):
    req = urllib.request.Request(BASE + route, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except urllib.error.URLError as e:
        return 0, "cannot reach Unreal: %s" % e.reason


def read_prop(path, name):
    return put("/remote/object/property",
               {"objectPath": path, "propertyName": name, "access": "READ_ACCESS"})


def write_prop(path, name, value):
    return put("/remote/object/property",
               {"objectPath": path, "propertyName": name, "access": "WRITE_ACCESS",
                "propertyValue": {name: value}})


def parse_value(text):
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    return float(text)


def main():
    a = [x for x in sys.argv[1:] if x != "--pie"]
    pie = "--pie" in sys.argv
    if len(a) < 3:
        print(__doc__)
        return
    path = pie_path(a[0]) if pie else a[0]
    print("object:", path)
    if a[1] == "read":
        print(*read_prop(path, a[2]))
    elif a[1] == "write" and len(a) >= 4:
        print(*write_prop(path, a[2], parse_value(a[3])))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
