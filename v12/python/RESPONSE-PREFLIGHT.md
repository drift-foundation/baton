# Response preflight in an open provider turn

The shared response instruction now gives tool-capable workers one command,
with the allowed outcomes for the current turn. For example:

```sh
python3 /opt/baton/worker_response.py --check proposal request
```

Review uses `--check review`; a clarification/finding answer uses `--check reply`.
Implementation without handoffs uses `--check proposal`; integration uses
`--check integration`. Run the exact command in the delivered prompt after
writing `/baton/out/response.json`, correct reported errors, and rerun before
ending the provider turn. Exit 0 prints `VALID:`; exit 1 prints `INVALID:` and
a correction. Unsupported command arguments exit 2. The research profile has
no shell tool: its single instruction is to use `mcp__baton__submit` and correct
reported errors. That tool writes the canonical response and findings file.

Preflight reads the current files without changing them, invoking a provider,
submitting a result, or settling an attempt. It uses the production envelope
and no-follow attachment collector plus the phase owners' body validators.
It does not judge the work, verify assignment/candidate bindings, run the required
verification command or guarantee future bytes. Final worker settlement rereads
the submission and remains authoritative; custody still checks the exact manifest.
An `unable` envelope can be structurally valid without representing success.
The CLI's explicit phase arguments are advisory, not authority to change phase.

Two field reproductions covered by the portable smoke:

| Field | Supplied | Expected | Correction |
| --- | --- | --- | --- |
| `attachments[0]` | `"depth-smoke.log"`, while the file exists under `attachments/` | Canonical path relative to `/baton/out/`, starting with `attachments/` | Use `"attachments/depth-smoke.log"` |
| `body.body` in outcome `reply` | Object (`dict`), e.g. `{"answer":"narrower"}` | Nonempty answer text as a JSON string | Use `"the narrower harness is the admitted one"`; keep `disposition`, `rationale`, `escalation` in the outer body |

Missing referenced files report the indexed field and path; write the named
file or remove its reference. A clean response prints its validated outcome.

## Offline verification

From a source checkout in an existing worker:

```sh
sh v12/python/verify-response-preflight.sh
```

This uses production code and deterministic providers through real worker
exchange, response collection, custody and Job settlement. Each malformed
review/reply is corrected before its single provider invocation ends, yielding
one verdict/answer. A successful preflight followed by invalid final bytes yields
no verdict. The smoke also covers clean responses, wrong-phase rejection and
missing files. It requires installed Python dependencies and Git, but no network,
engine, live model, prepared host environment or executable temporary files.
Affected focused groups: `manager-pure` and `tools-pure`.

## Image rollout and delivered-byte verification

The field observation supplied with this task was that **both deployed Codex
and Claude images carried a response module predating `de89f7707`**. Updating the
checkout or host package alone cannot change `/opt/baton/worker_response.py` in
those images. This change performs no image build, field deployment or live run.

For a separately authorized rollout, build both provider images from the same
reviewed v12 source context using `worker/Dockerfile.codex` and
`worker/Dockerfile.claude`; also rebuild any selected integration image using
`worker/Dockerfile.integration`. These recipes already copy the shared response
module, and the provider images copy the shared `claude_agent.py` body validators.
Install the matching reviewed host package and update the deployment's immutable
image/runtime bindings through its supported configuration workflow. Preserve
existing attempts and do not replace or patch files in a running worker. Record
source identity, image digests and resulting runtime selections.

Within each newly delivered worker, inspect the actual installed bytes:

```sh
sha256sum /opt/baton/worker_response.py /opt/baton/claude_agent.py
python3 /opt/baton/worker_response.py --help
python3 -c 'import sys; sys.path.insert(0,"/opt/baton"); import worker_response as r; print(r.instruction("review")); print(r.instruction("reply"))'
```

Compare the hashes with the reviewed source files, check that `--help` actually
prints the `--check` interface, and inspect the *delivered provider prompt* for
exactly one `Before ending the turn` instruction with the current turn's allowed
outcomes. Codex inherits the same phase prompt assembly as Claude. A standalone
module print proves installed capability, not prompt delivery. Old modules can
silently exit 0 when run as scripts; an exit code without the expected `VALID:`
output is not evidence of a working check.

In the open turn run the delivered command against the real response; retain its
output and the final settled outcome. Run the source smoke above to verify the
fixture reproductions without touching the attempt's real response. Keep image
byte verification separate from the source smoke: a mounted new checkout can pass
while `/opt/baton` still contains old code. A subsequent live qualification, if
selected, must retain both image identities and actual prompt/check evidence.
