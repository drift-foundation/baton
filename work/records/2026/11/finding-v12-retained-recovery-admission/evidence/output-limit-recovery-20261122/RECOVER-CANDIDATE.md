# Recover the original candidate.tar

The November 22 candidate archive is reproducible from the pushed proposal bundle and its prerequisite in the repository history. In a fresh full clone of the Baton remote, run the following with Bash. Set the current directory to a disposable clone. The archive is written under a new temporary directory.

```bash
set -euo pipefail
d=work/records/2026/11/finding-v12-retained-recovery-admission/evidence/output-limit-recovery-20261122
out=$(mktemp -d)
git show "e7b2851e142721aa58e69a25d49ec3cbf7d89b3f:$d/proposal/objects.bundle" > "$out/objects.bundle"
git bundle verify "$out/objects.bundle"
git fetch "$out/objects.bundle" HEAD
test "$(git rev-parse FETCH_HEAD)" = 5bc260b6dcbe970c8729424fa826b88dbc1a9d0f
git archive --format=tar FETCH_HEAD > "$out/candidate.tar"
echo "9bd90a0e78aad8305523abe592ef007ac24f31d350592568495a8f7de40bd549  $out/candidate.tar" | sha256sum -c -
```

Recovery was verified in an independent bare clone of remote main. The regenerated tar stream and the original 1,349,335,040-byte file both matched the SHA-256 recorded in manifest.json. This establishes recovery of the original archive bytes. Candidate review and acceptance are recorded separately.
