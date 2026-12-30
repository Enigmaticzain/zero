# SZM Engineering OS — threat model

Companion to [OS_SECURITY_ARCHITECTURE.md](OS_SECURITY_ARCHITECTURE.md).

## Assets on the OS

| Asset | Impact if compromised |
| --- | --- |
| Boot chain (firmware, kernel, initramfs) | total loss of system integrity |
| System image integrity | persistence, backdoored tools |
| User project data (CAD, simulation, IP) | confidentiality and integrity loss |
| Signing keys for OS/app packages | malicious updates to all users |
| Update metadata | rollback attacks, withheld security fixes |
| Local model weights and datasets | poisoned inference, licence exposure |
| Credentials stored on the device | downstream compromise of GitHub/cloud |
| Recovery keys | permanent data loss if lost, total exposure if leaked |

## Current ZERO Noble live boundary

The scenarios and invariants below describe the **target** installed platform. The alpha live image has narrower controls. See the [operating guide](../../../scripts/deployment/os/README.md) for the supported save and recovery sequence.

| Boundary and failure | Current control and evidence | Exposure and owner action |
|---|---|---|
| Wrong build, altered input or malicious dependency | The OS workflow has read-only access and passes the GitHub token to acquisition. Run, repository, commit, ZIP, tar, UI, exact CAD lock and packed inventory must agree. See test_qualification, test_packed, test_escrow and the host SquashFS readback. | A trusted builder, source approval, Ubuntu mirrors and keys are still assumed. Supply-chain owner must review bundled code, dated advisories, source obligations and release attestations. Never give deployment credentials to this worker. |
| Startup or privilege failure | Read-only optical image, writable Casper session, no root desktop, restrictive umask, disabled core dumps and no-new-privileges on the supervisor tree. Check the inventory, non-root UID, CAD versions and native identity before ready. See test_supervisor and VM events. | Autologin, X11 and a common UID allow same-user access. The overlay can shadow files. Platform owner must test isolated identities, portals, resource bounds and confinement before multi-user or sensitive deployments. |
| Unnecessary network exposure | Normal session requests loopback for native and CAD APIs. Three firmware profiles use no NIC. The explicit VM diagnostic flag instead binds the native API on guest interfaces, with restricted QEMU networking and a host loopback forward. | Local clients remain trusted. Diagnostic mode must stay on isolated disposable guests. A no-NIC test cannot establish physical network egress control. Network owner must test listeners, deny-by-default egress and consent on connected hosts. |
| Untrusted geometry, stolen work or accidental loss | Only user-selected folders. Bounded regular files, no following final symlinks, strict v1 and supported mesh checks, SHA-256 names, mode 0600, directory lock, non-replacing publication, sync and fallback. See test_project_store and test_zero_storage. | Parser memory amplification, other formats, ancestor paths, uncooperative writers, changing mounts, storage faults and other same-user clients remain risks. Checksums give no authenticity. Storage owner must qualify private encrypted volumes and restores. Do not load untrusted designs in a sensitive session. |
| Leaking projects or credentials through logs | Export uses an exclusive temporary file and an allowlist of architecture, memory, kernel, firmware, rendering, source, free space, optional AI and application/service state. Supervisor regression tests check exclusions. | Release identifiers and resource details still identify configurations. Review even sanitized reports before sharing. Keep raw logs, serial captures and backups private. Security owner must examine inherited filename warnings without publishing values. |
| Unreviewed models, plugins or updates | No model download, automatic installation or production update endpoint in this work. CAD and Forge start without AI. update_trial uses a transient signing key and synthetic files. | Do not enable untrusted extensions. Runtime owner must gate provenance, data scope and cancellation. Release owner must establish trusted metadata, boot rollback and key custody separately. |

If a dependency or identity check fails, stop using the affected copy, keep projects and evidence separate, and restart from independently verified media. Recheck restored data with the matching Forge importer. Do not send project bytes or secrets in a diagnostic report.

## Proposed controls for an installed system

| Scenario | Control | Residual risk |
| --- | --- | --- |
| Evil-maid modifies disk while device is off | Secure Boot + signed initramfs + LUKS with TPM PCR binding | physical attacks on firmware remain possible |
| Malicious application reads project files | Flatpak portals, per-app filesystem permissions | a user granting broad access defeats it |
| Compromised model service reaches the host | loopback-only AI service, sandboxed app, no host filesystem | kernel/driver bugs |
| Malicious update served to the device | signed images + TUF metadata with rollback/freeze protection | signing key compromise |
| Rollback to a vulnerable image | metadata version monotonicity, image rollback only within a trusted window | attack on the bootloader's rollback counter |
| Stolen laptop | disk encryption, TPM-bound key, secure boot | cold-boot and DMA attacks; mitigate with IOMMU enabled |
| Plugin runs arbitrary code | plugins are separate sandboxed packages with declared permissions; unreviewed plugins refused | user-installed unsigned packages (documented as unsupported) |
| Supply-chain compromise of an app dependency | same repo gate as this project + Flatpak build isolation | upstream packages outside our control |
| Lost recovery phrase | none — data is unrecoverable | documented; user must store the phrase offline |

## Target security invariants

1. The system partitions are never writable at runtime.
2. Every executable that runs by default is covered by a signature the device
   trusts.
3. No privileged service listens on a non-loopback interface by default.
4. Project data is never required for the system to boot or recover.
5. An update either completes and verifies, or the previous image remains
   bootable.
6. A failed verification never degrades into "install anyway" without an explicit,
   logged owner override.

## Out of scope

Nation-state hardware implants, firmware-level persistence below UEFI, and
side-channel extraction from a running unlocked machine.
