"""Publishes every AX1S package whose version is not on crates.io, those that others need first.

It can be run again at any time: what is there already is left alone. `--plan` only says what it would do.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request


def packages():
    """The packages in crates/ax1s, each after the ones it needs."""
    said = subprocess.run(["cargo", "metadata", "--no-deps", "--format-version", "1"], check=True, capture_output=True)
    found = {p["name"]: p for p in json.loads(said.stdout)["packages"] if "/crates/ax1s/" in p["manifest_path"]}
    order = []

    def add(name):
        if name in order:
            return
        for needed in found[name]["dependencies"]:
            if needed["name"] in found and needed["name"] != name:
                add(needed["name"])
        order.append(name)

    for name in sorted(found):
        add(name)
    return [found[name] for name in order]


def published(name, version):
    ask = urllib.request.Request(f"https://crates.io/api/v1/crates/{name}/{version}", headers={"User-Agent": "ax1s-release"})
    try:
        with urllib.request.urlopen(ask, timeout=30):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def publish(name):
    while True:
        done = subprocess.run(["cargo", "publish", "--locked", "-p", name], capture_output=True, text=True)
        print(done.stderr[-3000:], flush=True)
        if done.returncode == 0:
            return
        if "429" not in done.stderr and "too many" not in done.stderr.lower():
            sys.exit(f"{name} was not published")
        print("crates.io asks us to wait; trying again in ten minutes", flush=True)
        time.sleep(610)


def release(package):
    name, version = package["name"], package["version"]
    tag = f"ax1s/{name.removeprefix('ax1s-')}/{version}"
    if subprocess.run(["gh", "release", "view", tag], capture_output=True).returncode == 0:
        return
    notes = f"{package['description']}.\n\n```sh\ncargo add {name}@{version}\n```\n\nhttps://crates.io/crates/{name}/{version}"
    commit = os.environ["GITHUB_SHA"]
    subprocess.run(
        ["gh", "release", "create", tag, "--target", commit, "--title", f"{name} {version}", "--notes", notes, "--latest=false"],
        check=True,
    )


for package in packages():
    name, version = package["name"], package["version"]
    there = published(name, version)
    print(f"{name} {version}: {'there already' if there else 'new'}", flush=True)
    if "--plan" in sys.argv:
        continue
    if not there:
        publish(name)
    release(package)
