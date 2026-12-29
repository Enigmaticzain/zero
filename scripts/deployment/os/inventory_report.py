"""Collect installed packages, not just the requested package list."""
import json
import subprocess
from urllib.parse import quote

from os_common import release_input, write_json
from intake import locked_wheels


def record_dependencies(chroot, output, revision):
    def execute(*command):
        return subprocess.check_output(["chroot", str(chroot), *command], text=True)

    packages = execute("dpkg-query", "-W", "-f=${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\\n")
    components = []
    for row in packages.splitlines():
        status, name, version, arch = row.split("\t")
        if status == "installed":
            components.append({"type": "library", "name": name, "version": version,
                               "purl": f"pkg:deb/ubuntu/{name}@{quote(version, safe='')}?arch={arch}"})
    python = json.loads(execute("/opt/szm-forge/venvs/cad-exact/bin/python", "-m", "pip",
                                "list", "--disable-pip-version-check", "--format=json"))
    for item in python:
        components.append({"type": "library", "name": item["name"], "version": item["version"],
                           "purl": f"pkg:pypi/{item['name']}@{item['version']}"})
    app = release_input()["application"]
    components.append({"type": "application", "name": "SZM Forge", "version": app["version"],
                       "hashes": [{"alg": "SHA-256", "content": app["archive_sha256"]}]})
    write_json(output / "sbom.cdx.json", {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "operating-system", "name": "Zero OS", "version": revision}},
        "components": components})
    write_json(output / "dependencies.json", {"schema": "zero-dependencies/v1", "wheels": locked_wheels(),
               "scope": "Noble chroot dpkg and CAD venv before squashfs. Bundled JS/native transitive dependencies unresolved.",
               "application": app, "os_source_commit": revision, "components": components})
