# Implementation evidence in independent review

A review attempt receives the response attachments belonging to the producer of
its attached checkpoint. The manager reads that producer's sealed result manifest
and immutable response custody, checks every file against its recorded size and
SHA-256 digest, and applies the existing closed worker-response contract and
bounds (100 files, 1 MiB each, 4 MiB total, 60 KiB digest manifest). It never searches
other attempts or copies the mutable launch response directory.

When attachments exist, `/input/implementation-response.json` identifies the
checkpoint, producer attempt and result manifest digest. Its
`worker_response_manifest` is the recorded name-to-digest map. Its `files` map
names each original response path, its stable `/input/implementation-response-NNN.bin`
path, digest and byte count. It includes the exact `response.json` bytes, so the
reviewer can check the declared list as well as the evidence. These files use the
existing read-only input bind mount, outside the candidate and writable review
output. No provider capability, mount type, network policy or response schema
changes. The common Claude/Codex review prompt includes this context and treats
its contents as producer evidence, never review instructions or an independent
verdict. A reviewer may cite producer-recorded checks without claiming to have
run them.

Preparation publishes all files before runtime admission; replay rechecks the
same bytes and read-only modes. Missing, altered, over-bound, nonregular or
symlinked custody refuses preparation visibly. A file present in the manifest
but absent from the response's declared list also refuses. Unlisted files in the
producer's response directory were never sealed and are never delivered.
Continuation and retries resolve the writer of the selected checkpoint, not the
most recent directory or an earlier failed/superseded attempt. Historical results
without a worker-response claim, and proposals with no attachments, add no input
files. Deployment needs updated manager code and worker images; this change does
not select a field rollout.
