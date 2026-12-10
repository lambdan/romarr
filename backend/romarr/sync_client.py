#!/usr/bin/env python3
"""romarr-sync: keep a folder (SD card, handheld, MiSTer) in sync with a romArr sync profile.

    python3 romarr-sync.py --server http://nas:6464 --profile "Pocket" /media/sdcard
    python3 romarr-sync.py --server http://nas:6464 --api-key KEY --profile 1 /media/fat --dry-run

Only the Python standard library is needed (3.8+), so it runs on the device itself.

Safety rules (also followed by the browser client):
- romArr writes `.romarr/manifest.json` in the folder: every file it wrote, with size, SHA-1
  and modification time.
- A file is only replaced or deleted if it is in the manifest and still exactly as romArr
  wrote it. Anything else (saves, your own files, files you changed) is never touched;
  a file romArr would write where one of yours is gets reported and skipped.
- Downloads go to a temporary name, are checked against the SHA-1, then renamed into place.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MANIFEST = os.path.join(".romarr", "manifest.json")
PART = ".romarr-part"
CHUNK = 1024 * 1024
MTIME_SLACK = 2  # FAT stores times in 2 second steps


class SyncError(Exception):
    pass


class Api:
    def __init__(self, server, api_key=None):
        self.server = server.rstrip("/")
        self.api_key = api_key

    def _open(self, path):
        req = urllib.request.Request(self.server + path, headers={"User-Agent": "romarr-sync"})
        if self.api_key:
            req.add_header("X-Api-Key", self.api_key)
        try:
            return urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("detail", detail)
            except ValueError:
                pass
            if exc.code == 401:
                detail = "romArr has a password: pass --api-key (Settings > Security)"
            raise SyncError(f"{exc.code} {path}: {detail}") from None
        except urllib.error.URLError as exc:
            raise SyncError(f"Can't reach {self.server}: {exc.reason}") from None

    def json(self, path, method="GET"):
        if method == "POST":
            req = urllib.request.Request(self.server + path, data=b"{}", method="POST")
            req.add_header("Content-Type", "application/json")
            if self.api_key:
                req.add_header("X-Api-Key", self.api_key)
            with urllib.request.urlopen(req, timeout=60) as res:
                return json.loads(res.read())
        with self._open(path) as res:
            return json.loads(res.read())

    def download(self, profile_id, rel, dest, sha1):
        q = urllib.parse.urlencode({"path": rel})
        digest = hashlib.sha1()
        with self._open(f"/api/sync/{profile_id}/file?{q}") as res, open(dest, "wb") as out:
            while True:
                chunk = res.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != sha1:
            os.remove(dest)
            raise SyncError(f"{rel} arrived damaged (checksum mismatch)")


def sha1_of(path):
    digest = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_path(target, rel):
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") for p in parts) or rel.startswith(".romarr"):
        raise SyncError(f"Refusing unsafe path {rel!r}")
    return os.path.join(target, *parts)


def load_manifest(target):
    path = os.path.join(target, MANIFEST)
    if not os.path.exists(path):
        return {"version": 1, "files": {}}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("files", {})
    return data


def save_manifest(target, manifest):
    path = os.path.join(target, MANIFEST)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def untouched(path, record):
    """Is the file still exactly as romArr wrote it?"""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return False
    if st.st_size != record["size"]:
        return False
    if abs(st.st_mtime - record.get("mtime", 0)) <= MTIME_SLACK:
        return True
    return sha1_of(path) == record["sha1"]


def remove_empty_dirs(path, target):
    folder = os.path.dirname(path)
    while os.path.abspath(folder) != os.path.abspath(target):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def plan_actions(target, plan, manifest):
    """Returns (write, keep, adopt, conflicts, delete, forget)."""
    files = manifest["files"]
    want = {e["path"]: e for e in plan["entries"]}
    write, keep, adopt, conflicts, delete, forget = [], [], [], [], [], []
    for rel, e in want.items():
        local = safe_path(target, rel)
        record = files.get(rel)
        if not os.path.exists(local):
            write.append(e)
        elif record and untouched(local, record):
            (keep if record["sha1"] == e["sha1"] else write).append(e)
        elif os.path.getsize(local) == e["size"] and sha1_of(local) == e["sha1"]:
            adopt.append(e)  # already the right file (copied by hand, or a lost manifest)
        else:
            conflicts.append(rel)
    for rel, record in files.items():
        if rel in want:
            continue
        local = safe_path(target, rel)
        if os.path.exists(local) and untouched(local, record):
            delete.append(rel)
        else:
            forget.append(rel)  # changed or gone: not ours to delete any more
    return write, keep, adopt, conflicts, delete, forget


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def find_profile(api, wanted):
    profiles = api.json("/api/sync")
    for p in profiles:
        if str(p["id"]) == wanted or p["name"].lower() == wanted.lower():
            return p
    names = ", ".join('"{}" ({})'.format(p["name"], p["id"]) for p in profiles) or "none"
    raise SyncError(f"No sync profile {wanted!r}. Profiles: {names}")


def sync(api, profile_id, target, dry_run=False, out=print):
    plan = api.json(f"/api/sync/{profile_id}/plan")
    manifest = load_manifest(target)
    if manifest.get("profile_id") not in (None, profile_id):
        raise SyncError(
            "{} is synced with another profile ({}): use another folder".format(
                target, manifest.get("profile_name")
            )
        )
    write, keep, adopt, conflicts, delete, forget = plan_actions(target, plan, manifest)
    needed = sum(e["size"] for e in write)
    out(
        "{}: {} games. {} to copy ({}), {} up to date, {} to delete.".format(
            plan["name"],
            plan["games"],
            len(write),
            human(needed),
            len(keep) + len(adopt),
            len(delete),
        )
    )
    for w in plan["warnings"]:
        out("Note: " + w)
    for rel in conflicts:
        out("Skipped (a different file of yours is there): " + rel)
    if dry_run:
        for e in write:
            out("would copy  " + e["path"])
        for rel in delete:
            out("would delete " + rel)
        return {"written": 0, "deleted": 0, "conflicts": len(conflicts)}

    os.makedirs(target, exist_ok=True)
    free = shutil.disk_usage(target).free
    if needed > free:
        raise SyncError(f"Not enough space: {human(needed)} needed, {human(free)} free")
    files = manifest["files"]
    manifest.update(profile_id=profile_id, profile_name=plan["name"], server=api.server)
    for rel in forget:
        files.pop(rel, None)
    for e in adopt:
        st = os.stat(safe_path(target, e["path"]))
        files[e["path"]] = {"size": e["size"], "sha1": e["sha1"], "mtime": st.st_mtime}
    for rel in delete:
        local = safe_path(target, rel)
        os.remove(local)
        remove_empty_dirs(local, target)
        files.pop(rel)
    save_manifest(target, manifest)

    done_bytes, started = 0, time.monotonic()
    for i, e in enumerate(write, 1):
        local = safe_path(target, e["path"])
        os.makedirs(os.path.dirname(local), exist_ok=True)
        part = local + PART
        api.download(profile_id, e["path"], part, e["sha1"])
        os.replace(part, local)
        files[e["path"]] = {"size": e["size"], "sha1": e["sha1"], "mtime": os.stat(local).st_mtime}
        done_bytes += e["size"]
        rate = done_bytes / max(time.monotonic() - started, 0.001)
        out("[{}/{}] {} ({}/s)".format(i, len(write), e["path"], human(rate)))
        if i % 20 == 0:
            save_manifest(target, manifest)  # so an interrupted sync resumes where it stopped
    save_manifest(target, manifest)
    api.json(f"/api/sync/{profile_id}/done", method="POST")
    out("Done.")
    return {"written": len(write), "deleted": len(delete), "conflicts": len(conflicts)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("target", help="the folder to sync, eg the SD card")
    parser.add_argument("--server", required=True, help="romArr's address, eg http://nas:6464")
    parser.add_argument("--profile", required=True, help="sync profile name or id")
    parser.add_argument("--api-key", default=os.environ.get("ROMARR_API_KEY"))
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    args = parser.parse_args(argv)
    api = Api(args.server, args.api_key)
    try:
        profile = find_profile(api, args.profile)
        sync(api, profile["id"], args.target, args.dry_run)
    except (SyncError, OSError) as exc:
        print(f"romarr-sync: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
