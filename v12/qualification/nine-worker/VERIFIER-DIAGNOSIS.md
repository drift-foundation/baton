# Worker verifier diagnosis, 2026-12-04

Retained implementation input: `0874dee27f97a04f2ac33ea2182c6246a924cfe4`.
No implementation bytes were changed during diagnosis. The README applies the
owner's evidence wording correction. No new qualification pass is claimed.

The exact approved command reproduced exit **1** in **0.0047 seconds**, before
test collection or execution (zero tests started):

```sh
env -i HOME=/run/baton-verifier/home \
  PATH=/usr/local/bin:/usr/bin:/bin \
  TMPDIR=/run/baton-verifier/tmp \
  XDG_CACHE_HOME=/run/baton-verifier/cache \
  PYTHONPYCACHEPREFIX=/run/baton-verifier/pycache \
  sh -ec 'cd v12 && just test-one tests.tools.test_design_approval tests.tools.test_sticky_worker_assignment'
```

Run from the private repository root with the delivered verifier mounts in place.
Observed executable: `/usr/bin/just`; uid/gid: `1000:1000`. The selected layout
is `1423c3aa9e41d7a8719297435798252133af88a55a6031491238ce0e412bc472`,
image `sha256:2e7ee790ec68783b36cc61cee7c6bc09ad8addfe19467d7796923dc9245514f1`.
All four verifier roots are mode 0700 tmpfs mounts with `noexec,nosuid,nodev`.
Scratch and the checkout are disk-backed ext4. The sanitized environment above
comes from the delivered layout and adapter's `_layout_environment`; it carries
no provider credentials or provider HOME.

Observed stderr:

```text
error: Recipe `test-one` with shebang `#!/usr/bin/env bash` execution error: Permission denied (os error 13)
error: Recipe `test-one` failed on line 22 with exit code 1
```

`v12/python/justfile:224` uses an executable temporary shebang recipe. The
selected temporary mount disallows execution. This reproduces the reported exit
status and provides a concrete current failure; the earlier run's uncaptured
stderr remains unknown.

A separate read-only `python3 -m tools.environment status` probe from
`v12/python`, under that same sanitized environment, reports **absent** for
`/run/baton-verifier/home/.local/state/baton-v12-venv`. Thus fixing temporary
recipe execution alone does not supply the required hash-locked prepared
interpreter. The provider HOME has a ready Python 3.13.5 environment, but sharing
that HOME would violate the selected credential isolation boundary. No such
change, ambient fallback, test removal, image build or deployment change was made.
The tmpfs fixture-root constraint must also be checked after those prerequisites
are supplied; no test coverage is inferred from these environment probes.

Raw evidence stays outside the product change at `/scratch/verifier-diagnosis/`:

| File | SHA-256 |
| --- | --- |
| diagnosis.json | 758ecce42a1796b3bb1aa990f6719ad5a0d52184b1e7a84f69a8155302345532 |
| stderr.log | f110caf454314baa38d3a4ec83d729f6b01966dda514106282a8f1b0f69b86c9 |
| stdout.log | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| environment.log | d99d3dbdb2fa9448efd17b9ea5f3b9ca262a070f6e6b4027669c57e2b639fb37 |

Reviewer classification (response sequence 32438): both reproduced failures are
verifier layout/image defects, not candidate or test defects. Repair requires a
separately selected image/deployment change: an executable temporary filesystem
for just recipes and the hash-locked prepared interpreter inside verifier HOME.
The earlier uncaptured failure remains unattributed. Continue producer verification
where the prepared interpreter exists; it does not replace independent verification.
Keep the approved command, required tests and isolated credential boundary unchanged.
No provider-HOME sharing, ambient fallback, command rewrite, image or deployment
change is authorized. Independent verification remains pending those dependencies
and rechecking the tmpfs fixture-root constraint. Logical scheduling and the new
in-flight simulated-provider regression are separate evidence.
