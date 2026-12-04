# Worker response delivery

The worker image and the manager agree on one attempt-private mount. A provider
writes its decision to `/baton/out/response.json` and lists any supporting files
under `attachments/`. The adapter consumes that decision and produces the
phase's typed outputs. Review still decides whether to accept a proposal.
Research uses the single local submission tool to write findings or declare
inability. Its input accepts text and has no filesystem path operand.

Install matching worker images and manager code for new attempts. A historical
review whose findings were missing still needs an explicit owner disposition.
Updating the runtime does not recreate that reviewer's verdict.

The response manifest names the exact bytes consumed by the adapter. For
ordinary typed outputs carrying this manifest, host sealing reads them again
after the worker stops and compares the digests before retaining them. The
qualified implementation and review path used an installed manager, Docker
and a deterministic provider. This exercise made no live model request.

Managed integration publishes a version 2 result carrying the digest of each
response file it consumed. Before settlement, the manager waits for cessation,
compares those digests, retains the blobs, and records the verified result in
the private attempt directory. A changed response or missing attachment holds
the target. Operator diagnostics distinguish a provider declaring inability,
a missing response, invalid JSON, and a missing referenced attachment.
