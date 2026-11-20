#!/usr/bin/env python3
"""Build the app zip, and publish a release on GitHub that installed copies update to.

  python3 tools/release.py build      make dist/Webex-Breakout-Session-Manager.zip (the file to send to colleagues)
  python3 tools/release.py publish    run the tests, tag v<VERSION>, push, create the GitHub release with the zip

Before publishing: bump VERSION and add a "## <version>" section at the top of CHANGELOG.md
(its text becomes the release notes that the app shows in its update banner).
Publishing uses the GitHub login git already has (macOS keychain), via `git credential fill`.
"""
import json
import os
import subprocess
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "lucahki/webex-breakout-session-manager"
TOP = "Webex Breakout Session Manager"
ASSET = "Webex-Breakout-Session-Manager.zip"
INCLUDE_DIRS = ("core", "localapp", "web")
INCLUDE_FILES = ("app.py", "VERSION", "README.md", "CHANGELOG.md", "LICENSE", "Start (Mac).command", "Start (Windows).bat")


def version():
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as f:
        return f.read().strip()


def app_files():
    files = [f for f in INCLUDE_FILES if os.path.isfile(os.path.join(ROOT, f))]
    for d in INCLUDE_DIRS:
        for base, dirs, names in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for n in sorted(names):
                if n.endswith((".pyc", ".part")) or n == ".DS_Store":
                    continue
                files.append(os.path.relpath(os.path.join(base, n), ROOT).replace(os.sep, "/"))
    return sorted(files)


def build(out_dir=None, version_override=None):
    """Write the release zip. Returns its path."""
    out_dir = out_dir or os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, ASSET)
    files = app_files()
    manifest = {"version": version_override or version(), "files": files + ["MANIFEST.json"]}
    with zipfile.ZipFile(path + ".part", "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files:
            with open(os.path.join(ROOT, *rel.split("/")), "rb") as f:
                data = f.read()
            if rel == "VERSION" and version_override:
                data = (version_override + "\n").encode()
            if rel.endswith(".bat"):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            info = zipfile.ZipInfo(TOP + "/" + rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if rel.endswith(".command") else 0o644) << 16
            z.writestr(info, data)
        info = zipfile.ZipInfo(TOP + "/MANIFEST.json", date_time=(2026, 1, 1, 0, 0, 0))
        info.external_attr = 0o644 << 16
        z.writestr(info, json.dumps(manifest, indent=1))
    os.replace(path + ".part", path)
    return path


def _git(*args, check=True):
    return subprocess.run(["git", "-C", ROOT] + list(args), capture_output=True, text=True, check=check).stdout.strip()


def _token():
    r = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, check=True)
    for line in r.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("No GitHub login found for git. Push once with git so the keychain has it.")


def _gh(method, url, token, body=None, data=None, ctype="application/json"):
    req = urllib.request.Request(url, method=method, data=data if data is not None else
                                 (json.dumps(body).encode() if body is not None else None),
                                 headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                                          "Content-Type": ctype, "User-Agent": "webex-breakout-session-manager-release"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def release_notes(ver):
    try:
        with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    head = "## " + ver
    if head not in text:
        return ""
    part = text.split(head, 1)[1]
    part = part.split("\n## ", 1)[0]
    return part.split("\n", 1)[1].strip() if "\n" in part else ""


def publish():
    ver = version()
    tag = "v" + ver
    if _git("status", "--porcelain"):
        raise SystemExit("Commit your changes first (git status is not clean).")
    if _git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise SystemExit("Publish from the main branch.")
    if _git("tag", "-l", tag):
        raise SystemExit("Tag %s already exists: bump VERSION first." % tag)
    notes = release_notes(ver)
    if not notes:
        raise SystemExit("Add a '## %s' section to CHANGELOG.md first (it becomes the release notes)." % ver)
    print("Running the tests...")
    if subprocess.run([sys.executable, os.path.join(ROOT, "tests", "run_all.py")]).returncode != 0:
        raise SystemExit("Tests failed; nothing was published.")
    path = build()
    _git("tag", "-a", tag, "-m", "Release " + tag)
    _git("push", "origin", "main")
    _git("push", "origin", tag)
    token = _token()
    rel = _gh("POST", "https://api.github.com/repos/%s/releases" % REPO, token,
              {"tag_name": tag, "name": "Webex Breakout Session Manager " + ver, "body": notes})
    upload = rel["upload_url"].split("{", 1)[0] + "?name=" + ASSET
    with open(path, "rb") as f:
        _gh("POST", upload, token, data=f.read(), ctype="application/zip")
    print("Published %s: %s" % (tag, rel.get("html_url")))
    print("Zip to send to colleagues: %s" % path)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build":
        print(build())
    elif cmd == "publish":
        publish()
    else:
        raise SystemExit(__doc__)
