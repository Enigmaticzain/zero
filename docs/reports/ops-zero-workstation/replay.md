# Independent review and private retention

[Run and digest register](validation.json) · [Build instructions](../../../scripts/deployment/os/README.md) · [Findings](defects.md)

## Custody comes first

The ZERO artifact custodian should first preserve the [PR #2 candidate](https://github.com/Enigmaticzain/zero/actions/runs/52567825712/artifacts/18166361539) before **2027-01-05 17:10:50 UTC**. The workstation candidates expire on January 6. Compact evidence and the approved Forge input have different January 28–29 deadlines. Use the exact UTC instants in the register. Keep the ZIP bytes as downloaded. Extracting and re-zipping invalidates the registered digest.

All listed runs were checked against authenticated GitHub metadata. Each compact archive was rehashed and its extracted JSON compared to the ZIP. The large candidate downloads could not be retained here. The GitHub API to blob download returned HTTP 403 and the large-file connector could not transfer the candidate. ISO verification was performed on the hosted builder. No approved permanent private destination was provided. The local clean-restore test is temporary.

Use a private account with Actions read access, an approved encrypted destination outside all source trees, private permissions, adequate free space and a second independent copy. Keep access and key recovery under separate custody. Store immutable versions with an expiry alarm and test restores. There are roughly 7.6 GB of candidate ZIPs alone. Do not expose API credentials, signed redirect URLs or raw logs in the review.

### Acquire by immutable ID

Read the reviewed register **from the submitted PR**, before switching checkouts. These commands are for an authorized custodian with Bash, GitHub CLI, jq, unzip and GNU coreutils on a private Linux host. The register is public-safe metadata. The downloads stay private. A failed or partial download must never be treated as an archive. Start with a new empty directory for each attempt.

```bash
set -euo pipefail
umask 077
register="$PWD/docs/reports/ops-zero-workstation/validation.json"
vault="${ZERO_BACKUP:?}/zero-qualification-20261230"
mkdir -m 700 "$vault"
cp "$register" "$vault/register.json"
jq -r '([.runs[].artifacts[] | ["Enigmaticzain/zero", .id, .sha256, .expires_at]] +
  [[.forge.repository, .forge.artifact, .forge.zip_sha256, .forge.expires_at]]) |
  sort_by(.[3])[] | @tsv' "$register" > "$vault/queue.tsv"
while IFS=$'\t' read -r repo id digest expiry
do
  url="repos/$repo/actions/artifacts/$id"
  gh api "$url" > "$vault/$id.metadata.json"
  jq -e --arg hash "sha256:$digest" --arg id "$id" \
    '(.id|tostring)==$id and .digest==$hash and .expired==false' "$vault/$id.metadata.json" >/dev/null
  gh api "$url/zip" > "$vault/$id.partial"
  printf '%s  %s\n' "$digest" "$vault/$id.partial" | sha256sum --check
  unzip -tq "$vault/$id.partial"
  mv -n "$vault/$id.partial" "$vault/$id.zip"
done < "$vault/queue.tsv"
sync -f "$vault"
```

If an ID is unavailable, keep previously verified copies intact and process other available IDs independently. Escalate exactly the missing ID. A new build, even from the same source, needs its own review. Never replace a recorded digest to accommodate a different archive.

Also retain the following under the same policy.

- The approved application tar and all locked wheels using [escrow.py](../../../scripts/deployment/os/escrow.py), the upstream run/attempt metadata and the reviewed lock and manifest. Verify after copying and again after restoring to a new path. The offline transfer intentionally excludes the AppImage.
- Full source with history and all required Git objects for ZERO and the approved Forge commit. Preserve named refs in a **private archival clone** for the receiving main, dependency head, GitHub test merge, every tested revision and final submitted PR head. Check `git fsck --full`, create a Git bundle containing these refs, run `git bundle verify` and test a disconnected checkout. A partial or shallow clone alone is insufficient. Retain required LFS or submodule objects separately if present. Respect upstream access restrictions.
- Signed Ubuntu indexes and package files for image and host, source packages, copyright and firmware notices, host tool versions, firmware blobs, Actions at the workflow SHAs, Python and Node toolchains, npm lock and tarballs, Playwright browser and runtime packages. Preserve timestamps and verification material under applicable rights. Keep raw QEMU logs and screenshots with the matching run. Restore on an isolated disposable machine, and record custodian, UTC time, immutable object versions, checksums and restore outcome privately.

The application transfer and temporary clean restore were exercised. A complete frozen Ubuntu mirror, a complete private source bundle and a post-expiry full rebuild remain outstanding. The chroot and browser depend on external package availability unless separately mirrored. ISO timestamps and Casper UUID can differ on a rebuild.

## Reviewer procedure

1. Use a fresh disposable Ubuntu 24.04 amd64 worker with the prerequisites from [os-live.yml](../../../.github/workflows/os-live.yml). Install the pinned UI dependencies and Chromium as in CI. Keep the GitHub token out of guest and image stages. Use Node 22 for the CI browser harness and Node 24 for the separate TypeScript oracle. Do not mount personal drives. The workflow and the test host both need enough disk space for the image, chroot and temporary readback.
2. Verify the PR base and submitted head. Retain a copy of the register outside the checkout. Work at the exact OS revision in the register with a clean Git tree. The historical PR #2 build used the GitHub merge revision. The run API shows the dependency branch head. Verify both parents. For each artifact compare the independently authenticated GitHub ZIP digest to the register and rehash before extracting in a separate empty directory.
3. With `REGISTER` set to the absolute retained register path, `EVIDENCE` to the root of the extracted final evidence, `ISO` to the extracted final ISO and `ZERO_BACKUP` to a trusted parent containing the verified escrow folder, run the following in the isolated source checkout. Restore into an empty build directory. These commands select only the last reviewed run, never the latest remote run.

```bash
set -euo pipefail
O=scripts/deployment/os
rev=$(jq -r '.runs[-1].tested' "$REGISTER")
digest=$(jq -r '.runs[-1].iso_sha256' "$REGISTER")
test "$(git rev-parse HEAD)" = "$rev"
test -z "$(git status --porcelain)"
python3 -B "$O/build.py" test --static-only
python3 -B "$O/audit.py" "$EVIDENCE" --revision "$rev" --iso-sha256 "$digest"
python3 -B "$O/compare.py" "$EVIDENCE" | cmp - "$EVIDENCE/performance.json"
printf '%s  %s\n' "$digest" "$ISO" | sha256sum --check
test ! -e build/os
mkdir -p build/os
cp "$ISO" build/os/szm-forge-live-x86_64-0.1.0-alpha.hybrid.iso
cp "$EVIDENCE"/{image-build,dependencies,sbom.cdx}.json build/os/
python3 -B "$O/verify_iso.py" verify --iso build/os/szm-forge-live-x86_64-0.1.0-alpha.hybrid.iso \
  --expected-sha256 "$digest" --report build/os/iso-verification.json
python3 -B "$O/escrow.py" --verify-only "$ZERO_BACKUP/forge-a5ceb21"
python3 -B "$O/escrow.py" "$ZERO_BACKUP/forge-a5ceb21" build/os/application
python3 -B "$O/qualify.py"
python3 -B "$O/audit.py" build/os --revision "$rev" --iso-sha256 "$digest"
python3 -B "$O/compare.py" build/os
```

Preserve any existing build output. The archive replay requires its own empty build path. A fresh build is a second experiment. Use `python3 -B scripts/deployment/os/build.py all --run-vm` on a separate authorized disposable builder, or supply `--app-archive` from a clean verified restore. Rehash and audit its own ISO and reports. No requirement for bit-identical rebuilt media is assumed.

4. Inspect the full QEMU commands, no-NIC firmware boots, reduced-memory interruption, native UI and CAD identity, two independent UI boots, mixed-unit edits and all disk digests. Decode the assembly PNG records and compare the displayed values. A QEMU display dump may show a supervisor, startup or failure state. Only the browser PNG demonstrates the visible guide edit. Inspect the guest desktop separately.
5. Challenge a selected damaged revision, an old valid one, a read-only folder, two concurrent saves, disabled AI and a backup to a second disposable volume. Reopen the backup in Forge. Use both keyboard and mouse to switch to recovery under Matchbox. Inspect diagnostics for path or project leakage. Check the effective sudo policy and listener scope in the actual guest. Record any mismatch before integration.
6. Record reviewer identity, exact checked revisions, input IDs, actual hardware or VM specification, timings, results, refusal cases, residual risk and decision on PR #3. This work does not authorize merging into #2, publication or physical deployment.
