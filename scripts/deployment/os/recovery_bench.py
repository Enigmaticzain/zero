"""Compare two checked-out project_store modules on one disposable filesystem."""
import importlib.util
import json
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time


def module(path):
    spec = importlib.util.spec_from_file_location("project_store", path)
    store = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(store)
    return store


def sample(store, folder, raw):
    start = time.perf_counter_ns()
    first = store.save(folder, raw)
    saved = time.perf_counter_ns()
    assert store.recover(folder) == (first, raw)
    opened = time.perf_counter_ns()
    newest = store.save(folder, raw)
    newest.write_bytes(b'incomplete')
    damaged = time.perf_counter_ns()
    assert store.recover(folder) == (first, raw)
    return (saved-start, opened-saved, time.perf_counter_ns()-damaged)


def main(before):
    stores = [module(before), module(Path(__file__).parent / 'rootfs/usr/local/lib/szm-forge/project_store.py')]
    body = dict(name="Fixture", type="box", lengthUnit="mm",
                size=dict(x=10, y=10, z=10), position=dict(x=0, y=0, z=0))
    raw = json.dumps(dict(version=1, savedAt=1, bodyParts=[
        dict(id=f"box-{n}", **body) for n in range(500)])).encode()
    results = [[], []]
    for i in range(22):
        for index in (i % 2, 1 - i % 2):
            with tempfile.TemporaryDirectory() as tmp:
                times = sample(stores[index], Path(tmp), raw)
                if i >= 2:
                    results[index].append(times)
    report = dict(bytes=len(raw), bodies=500, runs=20, warmups=2, unit="ms",
                  python=platform.python_version(), kernel=platform.release(), arch=platform.machine())
    for label, rows in zip(("before", "after"), results):
        report[label] = {
            stage: {k: round(f(t) / 1e6, 4) for k, f in
                    (("median", statistics.median), ("min", min), ("max", max))}
            for stage, t in zip(("save", "recover", "fallback"), zip(*rows))}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
