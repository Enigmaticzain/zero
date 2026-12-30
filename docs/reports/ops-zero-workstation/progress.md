# ZERO engineering workstation review

**After a forced Forge exit and cold restart, ZERO recovered the first cube edit. It then saved a second edit and recovered it when the newest revision was damaged.** On the same approved application, a two-part guide retained its identities, positions, dimensions, material references and bolt connection. The tests cover explicitly exported projects. Unsaved changes, independent physical storage and release readiness remain outside that result.

**Retain the original candidate first.** Archive 18166361539 expires on 2027-01-05 at 17:10:50 UTC. See the [custody and independent replay procedure](replay.md). No permanent private copy has been confirmed.

| Assignment | Reference |
|---|---|
| Repository and ownership | [Enigmaticzain/zero](https://github.com/Enigmaticzain/zero) · ops-zero-workstation · ZERO workstation maintenance |
| Submission | [Draft PR #3](https://github.com/Enigmaticzain/zero/pull/3) · `feat/zero-workstation` · stacked for review only on `ops/zero-qualification` |
| Receiving main | `7d90df8d38362f66bdde72b49cb31486b4315416` |
| Dependency | [PR #2](https://github.com/Enigmaticzain/zero/pull/2) at `870c556cd711d15c9fd3d32e10c0fe8c60b70f2c` · unchanged |
| Final image source and checks | [05f51a7d3cf3d0e1f091d5af6643306a3ff4d9d6](https://github.com/Enigmaticzain/zero/commit/05f51a7d3cf3d0e1f091d5af6643306a3ff4d9d6) · [run 52759118547, attempt 1](https://github.com/Enigmaticzain/zero/actions/runs/52759118547) |
| Exact tested report parent | [return.json](return.json) field `tested`. GitHub records the submitted head in PR #3 and its description. The final report-only commit cannot embed its own ID. Confirm that the image-to-head diff is confined to this report directory. |
| Status | Draft. Independent maintainer boot and review, private retention and resolution of the dependency remain outstanding. No merge, installer, signed release, public download or hardware approval. |

[Architecture and decisions](architecture.md) · [Defects and owners](defects.md) · [Run register](validation.json) · [Measurements](benchmarks.json) · [Sources and rights](reuse.md) · [Compatibility and AI](compatibility.md) · [Reviewer procedure](replay.md)

## Starting point and evidence

The control checkout was clean on current main. PR #1 had merged the application-derived tree. PR #2 was already an open draft with no review decision. The remote branch, claims, issues and return check found no duplicate workstation task. A separate task worktree preserved the existing review. The sparse checkout excludes the 182,426 inherited paths under `codes/`. No application repository or shared workflow was modified.

The 42 original OS tests passed at the dependency head. The [previous workflow](https://github.com/Enigmaticzain/zero/actions/runs/52567825712) reports branch head 870c556c. Its actual image came from GitHub test merge `5c3cdd3aec97b2755c2facb52e135f60f5b0cf01`. Both parents matched. The authenticated compact ZIP hash, extracted files, audit and comparison agreed with that merge and ISO `f3da8591b36801eacdd5f2642758c64c2043a56f6895e76e618d0d81a2cf3dfa`. This was a replay of earlier records. The new firmware and UI boots took place on separate candidate builds. The final two CycloneDX files differed only in their OS revision field.

A bad length unit could previously win latest-revision selection despite a valid digest and refusal by Forge. The new store preserves raw files and checks compatibility before publishing. It adds verified historical selection, a separate backup destination, readback and explicit error states. The supervisor remains reachable after startup, asks before stopping running work and exports restricted diagnostics. Other changes check the packed package inventory, restore the approved application offline and test update refusal. [The register](defects.md) includes failures found during independent challenge and their repairs.

## What ran

- [First build 52698637763](https://github.com/Enigmaticzain/zero/actions/runs/52698637763) at f664787e passed five profiles with an initial cube change and a guide exercise. A separate technical reviewer repeated local checks, verified all 29 JSON files and challenged cancellation, damaged revisions and mesh bounds.
- [Expanded build 52755036044](https://github.com/Enigmaticzain/zero/actions/runs/52755036044) at 5706ec9a passed five profiles including the second guest edit and packed metadata readback. A reviewer found a weakness in the compact geometry comparison. The corrected audit accepted the original and rejected seven altered copies. The final workflow repeated the matrix with that check enabled.
- The final ISO was **1,879,226,368 bytes**, SHA-256 `a52bab46777166027ef812aae44f3e62649c6d7b650dc565fb8a4031a825da99`. [Evidence 18245798653](https://github.com/Enigmaticzain/zero/actions/runs/52759118547/artifacts/18245798653) and [candidate 18246056431](https://github.com/Enigmaticzain/zero/actions/runs/52759118547/artifacts/18246056431) have distinct digests and expiries. ZIP and ISO identities are recorded separately. CI verified the ISO. The compact ZIP and its JSON were independently checked here.
- 873 application files matched the approved Forge archive. The packed package database and CAD distribution metadata matched 496 dpkg components, 61 Python distributions and one application. The guest reported UID 1000, x86_64, software rendering and no optional AI. Exact Open CASCADE through CadQuery 2.8.0 reported exact B-rep and qualified STEP round trip. This does not qualify numerical solvers.
- The browser ran in fresh Chromium profiles on the host against the guest's real Forge UI over a restricted local forward. The UI profiles use a direct diagnostic boot of the matching image. Independent firmware profiles have no NIC. Firmware boot and browser editing are separate observations. All five unrelated 64 MiB disposable disks had equal before and after SHA-256.

| Final cold profile | Seconds to Forge ready | Result |
|---|---:|---|
| SeaBIOS | 141.686 | Optical GRUB, offline native and exact CAD identity |
| OVMF | 142.188 | Read-only x64 firmware code and a fresh variable store, offline |
| Recovery | 143.167 | Prior boot interrupted during CAD startup, fresh 2048 MiB software-rendered run |
| UI | 136.176 | Save confirmed by guest and host, then guest Forge exited with code −9 |
| Reopen | 135.175 | New guest, two verified edits, bad latest file refused, second save recovered |

### Project evidence

1. In Forge's example, move the 10 mm cube from 100 to 150 mm. The manual 100 mm block remains at −100 mm. Pass the complete exported bytes to the guest on an explicitly configured private 9p share. The guest stores revision 1. The host checks the name and every byte before accepting the controlled exit.
2. On the next cold guest start, re-read the same revision and open it through the actual project file control. Move X to 175 mm and publish revision 2 in the guest. Open it in another fresh browser. Create a third synthetic file containing valid earlier JSON under revision 2's digest. The guest and host independently recover revision 2 and Forge verifies the edit again. IDs, both units and dimensions survive. Cube size tolerance is 0.0001 mm per axis. Exact saved bytes and identity fields must match.
3. The additional guide uses the guest-served application and a separate **host-side** project store. A 160 × 8 × 60 mm mounting plate and an 18 × 20 × 40 mm adjustable stop have IDs plate-001 and stop-002 and material references m1 and m2. Check the 6 mm bolt connection, project material and the 26 → 40 → 55 mm position changes. After damage to the second guide revision, fallback returns 40 mm. Both browser captures were rehashed and visually checked. The selected POS X fields show 40.0 and 55.0 mm. The in-progress mass calculation in those captures provides no solver evidence. The host-only importer test separately changes width from 18 to 22 mm and reopens saved files with the actual Forge codec.
4. A local dialog exercise with preselected synthetic folders used Enter on a damaged third revision, the mouse to find the second and a separate backup folder. The result had mode 0600, an independent inode and identical bytes. This did not exercise the final guest window switcher. No touch or physical-media result follows.
5. Three additional unprivileged trials used a mode 0500 folder, an 80-byte child file limit and 12 processes released together. The read-only and file-limit attempts left the previous bytes intact. Writers retried only after lock contention. All three trials recovered all 13 revisions with distinct sequence numbers. The default UI asks the user to retry. Disk-full and late directory sync faults were injected separately by the regression suite.

## Measured cost

Two alternating experiments ran on the same disposable overlay with 500 bodies, 73,933 bytes, 20 measured runs per implementation after two warmups. Values are milliseconds, median with minimum–maximum. See [benchmarks.json](benchmarks.json) for versions, host and profile observations.

| Operation | PR #2 base | Final implementation |
|---|---:|---:|
| Save, sync and readback | 6.16 (4.28–8.16) | 7.18 (6.01–11.71) |
| Verify and recover | 2.69 (1.63–3.90) | 4.06 (3.09–7.99) |
| Skip damaged newest | 2.54 (1.76–5.43) | 4.53 (2.63–8.19) |

The additional checks cost time. In the separate paired comparison with the first hardened writer, replacing a second object decode with an exact comparison to validated bytes reduced median save from 10.57 to 6.99 ms. The optimization preserves sync and detects a changed readback. The two experiments have different reference implementations. Neither measures a complete desktop save or predicts device latency.

Hosted BIOS power-on to ready was 140.163 seconds for the dependency and 141.686 seconds for this build. The final image used 1,691,256.0 KiB compressed. CAD startup took 63.064 guest seconds and native startup 3.318 seconds. Idle CAD and Forge RSS were 572,284 and 188,756 KiB. QEMU peak RSS was 4,392,028 KiB. Different hosted workers and guest clock drift prevent a speed comparison. Desktop first paint, full installed size, warmed caches, large model performance, solver and service restart times, input latency, thermals, energy and GPU acceleration remain unmeasured. No service or scheduling change was justified by these samples.

## Readiness

| Capability | Status | Evidence | Limitation | Next action |
|---|---|---|---|---|
| Application startup | VM passed | Native and served identities, non-root session | Desktop focus coverage incomplete | Check supervisor switching |
| BIOS | VM passed | SeaBIOS optical | Emulated x86 only | Replay on independent worker |
| UEFI | VM passed | OVMF fresh variables | No Secure Boot claim | Verify a signed chain separately |
| Offline operation | VM passed | Three no-NIC profiles, absent AI | Build needs retained dependencies | Test disconnected rebuild with mirrors |
| Exact CAD | VM passed | OCP, STEP health, cube UI | No solver accuracy result | Expand reference parts |
| Project preservation | VM and local passed | Guest revision bytes, guide, backup | Explicit v1 exports only | Test separate durable volume |
| Recovery after interruption | VM and local passed | Child kill, new boot, damaged newest, interrupted write | No device power loss | Repeat on supported storage |
| Service isolation | Partial | Non-root, no-new-privileges wrapper, loopback defaults | Shared UID and X11 | Check effective privileges and separate services |
| Dependency integrity | Partial | Pinned input, 873 files, 558 recorded components | Embedded and mirror closure incomplete | Retain inputs and reconcile bundled licenses |
| Update and rollback | Prototype | Signed disposable trial, A preserved then B accepted | No real boot selector | Test isolated slot deployment |
| Hardware qualification | Open | q35 and software rendering only | No physical test | Define an authorized lab matrix |
| ARM64 | Blocked | Availability survey and wrong-architecture refusal | No approved build or OEM boot proof | Obtain platform support and separate locks |
| Production distribution | Blocked | Publication disabled | Custody, rights, trust and approval remain open | Keep draft and obtain independent acceptance |

## Continuation

The next owner is an independent ZERO maintainer. Preserve artifacts first, verify the exact PR head and replay the final run using [the procedure](replay.md). The only listed collaborator was the PR author, so review is requested in the PR body and remains unassigned. The independent technical challenges were performed by another agent. They do not confer acceptance or replace a separate boot.

**Resume from a clean PR #3 checkout** with `python3 -B scripts/deployment/os/build.py test --static-only`. Keep the original dependency worktree unchanged. The [return](return.json) lists actual checks and limitations. If #2 integrates, reconcile the branch against its receiving main under integrator authority and requalify that exact revision. Do not merge into #2. For rollback, retain all user exports, the last verified application and both boot images. Replay the unchanged dependency in a separate disposable checkout. Its preflight is weaker, so verify the chosen file with the matching Forge importer. Never roll back the only copy of a project.

## Method, commands and ownership

The reconstruction skill tied the UI's File actions to the upstream importer and unchanged bytes. The codebase exploration skill established session, storage and build callers. Debugging isolated the invalid latest revision, verifier path failure and evidence gap. Safe refactoring kept the file format and moved only dialog responsibilities. Change review challenged previous assumptions and checked the scoped diff. Secure development guided the untrusted file, diagnostic and package controls. Resource sharing kept the dependency immutable, separated importer, escrow and VM work and reserved independent technical checks for another reviewer. No optional code graph or installed Reverse Engineer Anything package was available. The read-only reconstruction used owned source, documented contracts, authenticated run metadata, approved archive contents, identity probes and synthetic input/output changes. No external source was copied into a divergent Forge implementation.

| Check on the candidate | Observed |
|---|---|
| Local Python 3.12.14 on Debian 13 x86_64 | 63 OS tests, 96 security tests and 15 repository guard tests passed |
| Security policy and dependency diff | Zero scan errors, 19 inherited optional AI warnings, zero dependency diff errors or warnings. The indicator check had no matches across seven active lockfiles. Scheduled CodeQL and advisory audit are separate. |
| Real codec on Node 24.22.3 and three 0.185.1 | Six fresh Node processes, three revisions, exact byte readback, fallback and seven refused importer cases |
| Verified restore | Approved tar of 17,193,459 bytes and 60 wheels totaling 476,867,425 bytes survived two private temporary transfers. A clean restore passed the read-only verification. |
| Local verifier limitations | Missing local WebKitGTK prevented native execution. Relative-path static verification passed after the path repair. Local VM prerequisites lacked qemu-system-x86_64 and qemu-img. The separate Noble workflow executed the target-native check and real QEMU boots. |
| OpenSSL 3.5.7 update exercise | Temporary signed A/B files only. Project unchanged. Wrong architecture, payload, signature and downgrade refused. Failed health and interrupted trial kept A. Valid B promoted. |

Run from the repository root with the locked UI dependencies installed. Use the [OS guide](../../../scripts/deployment/os/README.md) for setup. The full command and result list is in [return.json](return.json).

```bash
python3 -B scripts/deployment/os/build.py test --static-only
python3 -B scripts/security/security_check.py scan --fail-on error
python3 -B scripts/security/security_check.py shai-hulud
python3 -B -m unittest discover -s tests/security
python3 -B -m unittest scripts.test_repo_guard
python3 -B scripts/repo_guard.py --base origin/main --head HEAD
python3 -B scripts/security/dependency_diff.py --base origin/main --head HEAD
node --check scripts/deployment/os/workspace.cjs
python3 -B scripts/deployment/os/tests/forge_roundtrip.py
python3 -B scripts/deployment/os/update_trial.py
scratch=$(mktemp -d)
for revision in 870c556cd711d15c9fd3d32e10c0fe8c60b70f2c f664787e1c11bbf7d1abe0bb6bc5786b074c8e8a
do
  git show "$revision:scripts/deployment/os/rootfs/usr/local/lib/szm-forge/project_store.py" > "$scratch/prior.py"
  python3 -B scripts/deployment/os/recovery_bench.py "$scratch/prior.py"
done
```

### Changes for review

The [PR commit list](https://github.com/Enigmaticzain/zero/pull/3/commits) preserves the initial reproducer and dependency declaration. Review [storage](https://github.com/Enigmaticzain/zero/commit/f582905b), [supervisor](https://github.com/Enigmaticzain/zero/commit/212da687), [escrow](https://github.com/Enigmaticzain/zero/commit/6c2b16cf), [assembly](https://github.com/Enigmaticzain/zero/commit/ddd384e7), [measurement](https://github.com/Enigmaticzain/zero/commit/f3419a64), [update](https://github.com/Enigmaticzain/zero/commit/617ebe02), [readback](https://github.com/Enigmaticzain/zero/commit/f2587ed8), [inventory](https://github.com/Enigmaticzain/zero/commit/da88556c), [guest recovery](https://github.com/Enigmaticzain/zero/commit/5706ec9a) and [audit](https://github.com/Enigmaticzain/zero/commit/968b7206) separately. For review use the complete SHAs from Git, the register and the PR head.
