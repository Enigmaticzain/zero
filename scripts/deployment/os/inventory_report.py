"""Collect installed packages, not just the requested package list."""
from collections import Counter
from email.parser import BytesHeaderParser
import json
import subprocess
from urllib.parse import quote

from os_common import load_json, release_input, write_json
from intake import locked_wheels


CAD_SITE = "opt/szm-forge/venvs/cad-exact/lib/python3.12/site-packages"
DPKG_FORMAT = "${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\\n"


def package_components(packages, python, app):
    components = []
    for row in packages.splitlines():
        status, name, version, arch = row.split("\t")
        if status == "installed":
            components.append({"type": "library", "name": name, "version": version,
                               "purl": f"pkg:deb/ubuntu/{name}@{quote(version, safe='')}?arch={arch}"})
    for item in python:
        components.append({"type": "library", "name": item["name"], "version": item["version"],
                           "purl": f"pkg:pypi/{item['name']}@{item['version']}"})
    components.append({"type": "application", "name": "SZM Forge", "version": app["version"],
                       "hashes": [{"alg": "SHA-256", "content": app["archive_sha256"]}]})
    return components


def check_packed(fs, output, revision):
    """Read only status and wheel metadata, never run a binary from the image."""
    deps = load_json(output / "dependencies.json")
    sbom = load_json(output / "sbom.cdx.json")
    app = release_input()["application"]
    if (deps["os_source_commit"] != revision or deps["application"] != app
            or deps["wheels"] != locked_wheels() or deps["components"] != sbom["components"]):
        raise ValueError("unexpected inventory source, approval, wheel lock or SBOM")
    status = fs / "var/lib/dpkg/status"
    if status.is_symlink() or not status.is_file():
        raise ValueError("missing installed package database")
    packages = subprocess.check_output(
        ["dpkg-query", f"--admindir={status.parent}", "-W", "-f=" + DPKG_FORMAT], text=True)
    python = []
    for path in sorted((fs / CAD_SITE).glob("*.dist-info/METADATA")):
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid CAD package metadata")
        with path.open("rb") as stream:
            metadata = BytesHeaderParser().parse(stream)
        if any(len(metadata.get_all(key, [])) != 1 for key in ("Name", "Version")):
            raise ValueError("missing or duplicate CAD package fields")
        python.append({"name": metadata["Name"], "version": metadata["Version"]})
    observed = package_components(packages, python, app)

    def records(items):
        return Counter(json.dumps(item, sort_keys=True) for item in items)

    actual, expected = records(observed), records(deps["components"])
    if not python or actual != expected:
        raise ValueError(f"packed package mismatch, extra {list(actual-expected)[:5]}, "
                         f"missing {list(expected-actual)[:5]}")
    return {"dpkg": len(observed) - len(python) - 1, "cad_python": len(python), "applications": 1}


def record_dependencies(chroot, output, revision):
    def execute(*command):
        return subprocess.check_output(["chroot", str(chroot), *command], text=True)

    packages = execute("dpkg-query", "-W", "-f=" + DPKG_FORMAT)
    python = json.loads(execute("/opt/szm-forge/venvs/cad-exact/bin/python", "-m", "pip",
                                "list", "--disable-pip-version-check", "--format=json"))
    app = release_input()["application"]
    components = package_components(packages, python, app)
    write_json(output / "sbom.cdx.json", {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "operating-system", "name": "Zero OS", "version": revision}},
        "components": components})
    write_json(output / "dependencies.json", {"schema": "zero-dependencies/v1", "wheels": locked_wheels(),
               "scope": "Noble chroot dpkg and CAD venv before squashfs. Bundled JS/native transitive dependencies unresolved.",
               "application": app, "os_source_commit": revision, "components": components})
