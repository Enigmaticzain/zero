# Zero OS developer guide

Start here for the Noble live workstation. The [repository agreement](../../../AGENTS.md) governs contributions. This guide owns the OS build, test and recovery procedures. [Component decisions](RESEARCH.md) record upstream options, license considerations and limitations.

## Run a candidate

Use the [live OS workflow](../../../.github/workflows/os-live.yml) on an authorized, reviewed Zero branch. One run builds one ISO and reuses it across all boots. A PR already triggers the workflow. Avoid dispatching an identical run.

```sh
gh workflow run os-live.yml --repo Enigmaticzain/zero --ref ops/zero-qualification
```

The job uses a standard Ubuntu 24.04 x86-64 runner. Checkout needs contents read. The GitHub API needs Actions read to obtain the pinned artifact. Only acquisition receives GH_TOKEN. Upload-artifact uses the job's artifact service. No release, repository write or OIDC grant is needed. An image build executes trusted build scripts with root in a disposable worker. Never run it on a workstation with user data or production credentials.

For quick feedback from the repository root use Python 3.12, OpenSSL 3, Git, GNU coreutils and the repository security suite's PyYAML dependency.

```sh
python3 -B scripts/deployment/os/build.py test --static-only
python3 -B scripts/security/security_check.py scan --fail-on error
python3 -B -m unittest discover -s tests/security
python3 -B -m unittest scripts.test_repo_guard
python3 -B scripts/repo_guard.py --base origin/main --head HEAD
python3 -B scripts/security/dependency_diff.py --base origin/main --head HEAD
```

For local end-to-end replay, provision a fresh disposable Noble amd64 VM with the same apt dependencies, Node 22, pinned Playwright browser, Python 3.12, GitHub CLI with read access and noninteractive sudo as in the workflow. Verify a clean checkout and allow space for the chroot, SquashFS, ISO and readback. Run as an ordinary user.

```sh
git status --short
python3 -B scripts/deployment/os/build.py all --run-vm
```

Only the image stage escalates. The driver rejects a root invocation of all. The individual check, download-application, image, metadata and test subcommands are available for debugging. Use qualify.py to rerun the complete matrix against matching files in build/os. An individual VM run or a structure check cannot qualify the workstation.

## What participates

| Part | Role |
|---|---|
| release.json, wheels.json, branding.json | Reviewed input contract, hash-locked Python wheels, display assets under assets/splash. The Forge API reports 0.3.0. The CMake project number is separate. |
| build.sh, build.py, os_common.py | Thin wrapper, stage driver and validated configuration. The image uses Noble live-build, Casper, SquashFS and GRUB. |
| intake.py, verify_application.py, ../../../scripts/verify_workshop_identity.py | Verify source run, archive digests, payload inventory, binary build marker, UI and CAD requirements. |
| config/package-lists, rootfs | Package list, LightDM session, Matchbox, X11, udev serial permissions, test-only network unit, supervisor and project snapshots. The session uses the packaged application, never the inherited source tree. |
| inventory_report.py, installed.py, verify_iso.py, release_metadata.py | Chroot inventory, host readback, media checks and publication-disabled candidate metadata. |
| qualify.py, vm_acceptance.py, workspace.cjs, audit.py, compare.py | Firmware and diagnostic starts, cross-boot UI exercise, evidence replay and measurement comparison. |
| new ui/package-lock.json, Playwright configuration, tests/e2e/open-example.spec.ts under new ui, tests/fixtures/metrology/cube_10mm.step | Host test runner and independent sample. No development Node installation in the live desktop. |
| tests/, escrow.py, staging_bench.py, update_trial.py | Regression fixtures, offline storage, a bounded file staging measurement and an isolated update exercise. |

The broader C++, Python AI, CAD and UI sources, the huge codes/ references, training material and numbered Forge plan are inherited. The separate full-build-release workflow is an application workflow. Its security job runs the same scanner, while its authorized tag job has a distinct publication role. It supplies no Zero release authority. The inherited build-application helper builds from a local Git object and cannot authorize an application. Use the approved upstream package. The repository guard still evaluates the exact Git comparison, including files absent from sparse checkout.

## Input custody and expiry

1. Review [release.json](release.json), the [upstream tar manifest](evidence/forge-artifact-manifest.json) and [wheel lock](wheels.json). The Forge run must be completed and successful in the expected repository, workflow, attempt and commit. Both repository IDs, the exact artifact ID, ZIP SHA-256, portable archive SHA-256 and complete inventory must agree. A locally changed checksum sidecar cannot authorize bytes.
2. Before expiry, retain the verified application directory on operator-selected, private backup storage. The following commands require existing parent folders. Set ZERO_BACKUP to an approved storage directory. They refuse to replace an existing destination.

```sh
python3 -B scripts/deployment/os/build.py download-application
python3 -B scripts/deployment/os/escrow.py build/os/application "${ZERO_BACKUP:?}/forge-a5ceb21"
```

3. After expiry, restore to a fresh build checkout. The offline copy includes the exact tar and wheels, excludes the standalone AppImage, and is verified against the reviewed checkout again. Ubuntu package acquisition still needs a trusted mirror.

```sh
mkdir -p build/os
python3 -B scripts/deployment/os/escrow.py "${ZERO_BACKUP:?}/forge-a5ceb21" build/os/application
python3 -B scripts/deployment/os/build.py all --run-vm --app-archive build/os/application/szm-forge-linux-x86_64.tar.gz
```

An exact retained Actions ZIP is also usable with `download-application --mirror PATH`. That route still downloads the locked wheels. Neither route invents a fresh online run check. The compact manifest came from [Forge run 52430987941](https://github.com/Enigmaticzain/szm_forge/actions/runs/52430987941), artifact 18108746482, ZIP SHA-256 `2766258823b4423e7ae27be777867a1c7d3f21eef9877ff8eb60a7508e9d227f`. It proves no binary availability.

If no copy exists, ask the upstream maintainer to rebuild the exact clean commit with its normal full build. A fresh archive can differ even at the same commit. Require a new review. Record the new workflow path, successful run and attempt, head and repository IDs, artifact ID, name and digest, matching release manifest, actual bundle and UI hashes, API version, CAD versions and requirements digest. Resolve target wheels on Noble, check PyPI file hashes and yanked status, update wheels.json and its SHA-256 and run the same acceptance gates. Never select a latest run. Keep the previous input commit and its private backup for rollback. No signing or publication occurs here.

## Qualification and recovery

| Evidence directory | What must happen |
|---|---|
| vm-bios | SeaBIOS loads the optical image and GRUB. QEMU has no NIC. |
| vm-uefi | Read-only OVMF code and a fresh per-run variable file boot the same ISO offline. |
| vm-recovery | Interrupt during CAD start, then cold boot with 2048 MiB, two vCPUs, standard VGA and software rendering. |
| vm-ui | Direct kernel diagnostic with a restricted loopback forward. Check the served bytes and native API from the host, exercise example editing and corruption handling, save an edited project on disposable virtual storage, then kill the guest application. |
| vm-reopen | Boot a new guest using the same virtual folder. Check the recovered bytes and open them in a new browser profile. Compare part IDs, dimensions, units and positions. |

Profiles deliberately combine conditions. All attach an unrelated 64 MiB raw fixture and must leave its bytes unchanged. Standard VGA has no accelerated render node. The UI tests use a separate 9p folder inside a private temporary directory. No raw host devices, partitions or firmware stores are accepted. Only explicit UI diagnostic boots configure a guest NIC. The forwarded port is bound to host loopback with QEMU restrict enabled. The live desktop and CAD API otherwise use loopback. Never enable the test parameters on a shared network.

On a normal boot the live user sees the session status, checks hardware and storage, verifies application files, waits for exact CAD and validates the native UI. AI and external solvers are optional. On failure, inspect Settings, export sanitized diagnostics, and select Restart services after saving any available work. The recovery GRUB entry opens this interface without starting the services. Restarting from trusted media is necessary for modified resources. No password, project or raw service log belongs in diagnostic exports.

**Temporary data disappears at shutdown.** Save a v1 project with body geometry from File. In the supervisor use Project snapshots to select an existing writable folder on disposable virtual storage, one folder per project. Save the exported file or locate the newest complete snapshot and open it through File. Choosing a folder on the live overlay still leaves it temporary. Saves are limited to 32 MiB, use same-directory replacement and fsync, and keep older numbered snapshots. There is no automatic disk discovery, free-space eviction, whole-profile persistence or full validation of every Forge extension. The Forge importer remains authoritative. Back up snapshots independently.

## Review evidence

Download the matching zero-evidence and szm-forge-os-candidate artifacts from the same run and attempt. Validate the ZIP digests against GitHub first. Retention is 30 and 7 days respectively. Archive important reports privately before expiry. Use the exact checked-out OS revision, which can be a PR merge test commit. Supply the expected revision and digest from the reviewed build record, independently of guest events.

```sh
python3 -B scripts/deployment/os/audit.py "$EVIDENCE" --revision "$OS_REVISION" --iso-sha256 "$ISO_SHA256"
python3 -B scripts/deployment/os/compare.py "$EVIDENCE"
python3 -B scripts/deployment/os/verify_iso.py verify --iso "$ISO" --expected-sha256 "$ISO_SHA256" --report verification.json
```

The qualification manifest binds the source, ISO, approved package, SBOM, dependency inventory and VM reports. Inspect each vm-run.json for arguments, timings, disk hashes, hardware, CAD and UI observations. Read qualification errors even when an ISO exists. Audit checks consistency. Independent review still needs boot replay. Serial events alone cannot prove identity. No remote attestation, hardware compatibility or Secure Boot assertion follows from QEMU.

The [historical run](evidence/baseline.json) measured an ISO of 1,877,311,488 bytes, a 17,193,459-byte portable archive, 1,689,384.68 KiB of compressed filesystem, a 742-second image step and a 159-second offline step including teardown. Compare matching metrics only. For a controlled staging experiment run `python3 -B scripts/deployment/os/staging_bench.py` on a disposable filesystem. The [original local trials](evidence/staging.json) used six alternating copy and hard-link operations. The build avoids duplicating the immutable SquashFS in staging where hard links are available. It leaves runtime packages and compression unchanged until representative hardware is measured.

## Security and remaining release work

The [original import](https://github.com/Enigmaticzain/zero/pull/1) compared a README-only parent to the entire inherited tree. Replaying the guard on 90054893..7d90df8 produced 185,298 new-root findings, 1,356 generated-path findings and 16 credential-like filenames. All generated and credential-like paths were under codes/. They need owner review. Names alone do not prove secrets. No deletion or global exception was applied. The 19 inherited PY003 warnings concern optional AI requirement lists. The OS has its own wheel lock and the dependency diff checks its binding.

The chroot inventory records dpkg and Python packages before final filesystem packing. Bundled browser libraries, firmware terms, late package removal, security advisories and complete license closure still need release review. The immutable lower layer has a writable overlay. Services share an unprivileged account. Project confidentiality, process confinement, a signed boot chain and production anti-rollback are separate requirements.

Run `python3 -B scripts/deployment/os/update_trial.py` for a disposable OpenSSL Ed25519 trial. It verifies a signed version, architecture, expiry and package digest, records a pending trial, and preserves the last confirmed version until a health check succeeds. The fixture tests interruption, fallback, failed health, downgrade and tampering. A future installed updater must use a separately reviewed trust root, protected version state, durable boot selection and a limited fallback window. No real keys, external update endpoint, installer or public release are configured by this exercise.
