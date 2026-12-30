# ZERO architecture and ownership

[Workstation review](progress.md) · [Build, save and recovery procedures](../../../scripts/deployment/os/README.md) · [Live threat model](../../security/os/OS_THREAT_MODEL.md)

## Implemented paths

```mermaid
flowchart TB
  subgraph build["Disposable Ubuntu 24.04 amd64 builder"]
    Inputs["Reviewed release.json, wheels.json and upstream run"] --> Intake["intake.py and verify_application.py"]
    Intake --> Prep["live-build chroot and szm-forge-prepare"]
    Apt["Ubuntu packages"] --> Prep
    Prep --> SBOM["dpkg, pip and CycloneDX records"]
    Prep --> Media["SquashFS, kernel, initrd and hybrid ISO"]
    SBOM --> Readback["installed.py reads packed bytes and metadata"]
    Media --> Readback
  end
  subgraph boot["Optical boot"]
    Media --> FW["SeaBIOS or x64 OVMF"]
    FW --> Grub["GRUB and Casper media UUID"]
    Grub --> Base["Linux and read-only lower layer"]
    Base --> Live["Volatile writable overlay and systemd"]
    Live --> Session["LightDM, X11 and Matchbox"]
  end
  subgraph user["Live desktop account"]
    Session --> Shell["Forge supervisor and diagnostics"]
    Shell --> Hardware["CPU, display, RAM, disk and installed identity"]
    Hardware --> CAD["Exact CAD on loopback 8010"]
    CAD --> Ready["CAD health and STEP capability"]
    Ready --> Forge["Approved native Forge and WebKit UI on 8000"]
    Forge --> Export["User exports Forge v1 bytes"]
    Export --> Store["Project snapshots in supervisor"]
    Store --> Volume["Chosen mounted project directory"]
    Volume --> Restore["Check selected or find latest"]
    Restore --> Forge
    Restore --> Spare["Checked independent copy in chosen backup folder"]
    CAD -. failure .-> Shell
    Forge -. failure .-> Shell
  end
  Readback --> QA["qualify.py on the host"]
  QA --> FW
  QA --> Diagnostic["Separate direct kernel test with restricted NIC and private 9p"]
  Diagnostic --> Live
  QA --> Audit["Hashed reports, captures and audit.py"]
```

The readback is a host acceptance gate. It is outside the boot trust chain. Read-only media and digest checks cannot attest the running kernel. The system has no installer, maintained A/B partitions, model daemon or public download integration.

| Owner and boundary | Data and startup dependency | Failure and recovery |
|---|---|---|
| ZERO build owner | The [release contract](../../../scripts/deployment/os/release.json) authorizes one upstream artifact. Check repository, workflow, run attempt, revision, ZIP, tar, manifest and wheel lock. Use privileged image assembly only on a clean worker. The prepare script checks the venv, CAD capability, native libraries and bundle as a non-root user where required. | Reject a mismatch. Restore the exact reviewed input from verified private storage or obtain new approval. No metadata sidecar can approve new bytes. |
| Platform owner | GRUB, Casper and the generic kernel start a volatile session over SquashFS. The live image does not choose a user disk. The recovery entry opens the supervisor before starting services. | If identity or media checks fail, keep project storage separate, reboot trusted media and recheck the installation. The recovery menu cannot fix unreadable boot media. |
| Session owner | The session wrapper clears development overrides and sets profile, cache, exports and CAD document paths. It requests software GL without a render node. The supervisor checks architecture, UID, session space and inventory. CPU, total RAM, kernel, firmware, DRI nodes and free space are observations. | A non-x86-64 session, root, less than 64 MiB available session storage or changed payload blocks startup. Failed health and stopped processes surface recovery controls. Export work before a restart. No estimate of usable VRAM or promise of GPU acceleration. |
| Forge owner | Native application, browser bundle and CAD API come from the approved tar. CAD startup precedes native identity checks. Projects, unit conversions, materials, joints, extension semantics and import compatibility belong to Forge. | Mesh-only fallback cannot satisfy exact CAD readiness. Recheck the locked environment. Credentials, AI and remote simulation are unnecessary for the tested path. |
| User and storage maintainer | A project is an exported file. The v1 bytes remain authoritative. ZERO stores named revisions and validates structural constraints. It retains no project catalog. The user chooses a folder per project and separate backups. | A selected damaged file is refused. Only the latest search may skip candidates. Keep the source if readback is uncertain. Preserve detached documents and work since the last export separately. |
| Test owner | Ordinary boot requests loopback. The opt-in diagnostic network enables one guest NIC without gateway or DNS and a loopback-only host forward. A second flag mounts only the synthetic 9p share with noexec, nosuid, nodev and no cache. | Do not enable diagnostic flags on a connected workstation. A VM-only child kill follows the first fixture save. No host partitions, user devices, firmware settings or real user documents participate. |
| Integrator | Compare independently obtained ZIP digests, source, approved application, ISO and VM reports. Only the owner can promote a release. | Quarantine inconsistent evidence. Retain the prior image and exports. Repeat on the exact intended integration revision. |

## Repository boundaries

The OS source is under `scripts/deployment/os`. The real service modules live under `rootfs/usr/local/lib/szm-forge` and entry points under `rootfs/usr/local/bin`. The project path runs through `forge_shell.py → snapshot_dialog.py → project_store.py`. The only added JavaScript runs on the test host. Existing Python, shell and TypeScript boundaries avoid a second project codec and a new privileged daemon.

- Keep the OS workflow, security and dependency gates, approved artifact manifest, branding, metrology fixture, identity helper, UI lock and Playwright tests. The host importer regression reads five TypeScript files from the matching UI Git tree. Removing that tree today breaks this check.
- The inherited C++ application, AI and simulator trees are outside live image assembly. The local build helper, application workflow and tooling may still consume them. The payload itself contains optional AI and web assets. Removing similarly named trees from the checkout cannot remove those bytes from an approved archive.
- Treat older security architecture documents as design targets. Use the OS guide for actual operations. The website has no role in this build. Never publish through it as a side effect of qualification.
- Keep generated `build/os`, caches, private mirrors and raw diagnostic logs outside Git. Excluding `codes/` from OS checkout saves space. It does not remove it from the repository or exempt paths from change review.

A read-only grouping of regular-file entries by Git blob ID at `05f51a7d` counted 185,323 paths and 4,460 repeated blob groups covering 26,069 paths. Of those groups 4,333 were entirely under `codes/`. The only shared OS blob was the empty tests package initializer. Identical bytes do not prove identical ownership or that a file may be removed.

**Cleanup proposal for the integrator.** On a full read-only clone record `git ls-tree -r -l HEAD` and group repeated blob IDs by source, generated artifact, fixture and reference ownership. Trace build helper, package manifests, identity scripts, UI imports, path filters and every Actions workflow with `git grep`. Verify provenance and licenses with each owner. Preserve a private restorable copy of all affected revisions first. Separate historical references, generated outputs, old application duplicates and redundant documentation into individual reviewed proposals. Migrate the importer test to a verified upstream source input before considering UI removal. Compare a clean build, SBOM, effective payload inventory and full firmware/UI matrix on each proposal. Restore the original paths on any unexplained difference. No removals, history rewrites or policy exceptions in this task.

## Update boundary

**Exercised.** [update_trial.py](../../../scripts/deployment/os/update_trial.py) uses temporary directories and an ephemeral OpenSSL Ed25519 key. Signed candidate metadata covers architecture, expiry, increasing version and SHA-256. A pending B is separate from active A. Failure or interrupted trial re-verifies A. A successful probe and second verification promote B. A separate synthetic project is checked throughout. The fixture has no boot selector, secure counter, genuine interrupted download or production channel.

**Proposed.** Use a reviewed trust root with role separation, expiring TUF metadata and authenticated version state. Acquire resumable, content-addressed chunks into an inactive target. Recheck the whole payload and OS, application, CAD ABI, model and architecture contract before activation. Apply the same rules to authenticated offline media. Keep OS and application targets separate with explicit compatible pairs. Never switch both independently without a tested pair. Preserve a confirmed fallback and a bounded number of trial boots. Require boot, display, CAD and application health and an isolated copy of a compatibility fixture before confirmation. On watchdog failure or operator rollback select a still-trusted preceding pair. Never migrate the user's only copy to a format the fallback cannot read. A real design requires key rotation, expiry handling without network time, trusted rollback state and power-cut tests. Assess RAUC for fixed slots and systemd-sysupdate for versioned transfers after a target exists.
