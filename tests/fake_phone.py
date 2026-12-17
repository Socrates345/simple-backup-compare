"""Stands in for phone.ps1: same JSON lines, but the "phone" is a local folder.

argv[1] is a JSON file, read again for every command, so a test can change the phone's behaviour.
"""

import json
import os
import shutil
import sys
import time


def send(**data):
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()


class Fail(Exception):
    pass


def entries(spec, parts):
    folder = os.path.join(spec["root"], *parts)
    rel = "/".join(parts)
    if rel in spec.get("unreadable", []):
        raise Fail("missing")
    if rel in spec.get("looks_empty", []):
        return []
    if not os.path.isdir(folder):
        raise Fail("missing")
    found = []
    for e in sorted(os.scandir(folder), key=lambda e: e.name):
        st = e.stat()
        item = {"name": e.name, "dir": e.is_dir()}
        if not e.is_dir():
            item.update(size=st.st_size, modified=int(st.st_mtime * 1000))
        item.update(spec.get("override", {}).get(e.name, {}))
        found.append(item)
    return found + (spec.get("extra", []) if not parts else [])


def handle(spec, request):
    cmd, parts = request["cmd"], request.get("parts", [])
    with open(spec["log"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps([cmd, "/".join([*parts, request.get("name") or ""]).rstrip("/")]) + "\n")
    if cmd == "pick":
        return send(**spec["pick"])
    if cmd == "open":
        if spec.get("locked") or request["names"] != spec["names"]:
            raise Fail("gone")
        return send(ok=True)
    if cmd == "list":
        found = entries(spec, parts)
        while len(found) > 2:  # small batches
            send(items=found[:2], done=False)
            found = found[2:]
        return send(items=found, done=True)
    if cmd == "check":
        if spec.get("locked") or spec.get("lost"):
            raise Fail("gone")
        return send(any=bool(entries({**spec, "looks_empty": []}, parts)))
    if cmd == "copy":
        mode = spec.get("copy", {}).get(request["name"], "")
        if mode == "crash":
            sys.exit(1)
        if mode == "hang":
            time.sleep(60)
        src = os.path.join(spec["root"], *parts, request["name"])
        dst = os.path.join(request["to"], request["name"])
        shutil.copyfile(src, dst)
        if mode == "short":
            os.truncate(dst, 1)
        st = os.stat(src)
        return send(size=st.st_size, modified=int(st.st_mtime * 1000))


for line in sys.stdin:
    with open(sys.argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)
    try:
        handle(spec, json.loads(line))
    except Fail as exc:
        send(error=str(exc))
