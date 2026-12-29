"""Measure the ISO staging operation on a local synthetic file."""
import json
import os
from pathlib import Path
import shutil
import statistics
import tempfile
import time


def measure(parent=None):
    with tempfile.TemporaryDirectory(dir=parent) as root:
        directory = Path(root)
        source = directory / "filesystem.squashfs"
        with source.open("wb") as stream:
            for _ in range(128):
                stream.write(os.urandom(1024 * 1024))
            stream.flush()
            os.fsync(stream.fileno())
        data = {"copy": [], "hardlink": []}
        for iteration in range(6):
            for method in (list(data) if iteration % 2 == 0 else reversed(data)):
                target = directory / ("stage-" + method)
                start = time.perf_counter_ns()
                if method == "copy":
                    shutil.copy2(source, target)
                else:
                    os.link(source, target)
                ns = time.perf_counter_ns() - start
                data[method].append(round(ns / 1e6, 4))
                if source.read_bytes() != target.read_bytes() or source.samefile(target) != (method == "hardlink"):
                    raise ValueError("stage file or inode mismatch")
                target.unlink()
        return {"schema": "zero-staging-test/v1", "bytes": source.stat().st_size,
                "elapsed_ms": data, "median_ms": {k: statistics.median(v) for k, v in data.items()},
                "scope": "Six warm alternating trials. Timings exclude sync and content verification."}


if __name__ == "__main__":
    print(json.dumps(measure(Path.cwd()), indent=2))
