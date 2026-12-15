"""The broker root's contract version: the ONE place it is written.

A broker root is shared by every instance on a machine that runs the same user
on it, so its on-disk layout is a versioned contract (v12/README.md, "A second
instance on the same machine"; docs/BROKER-ACCOUNTS.md, "The broker root
contract"). `tools.credential_broker` imports this constant for the contract it
stamps and checks; `tools.release` reads it from a built commit's source with
`ast` and records it in that release's MANIFEST.json, so `just releases` shows
which releases agree on the broker root.

KEEP IT A PLAIN INTEGER LITERAL: the release build reads it without importing
anything. Raise it only together with the broker's compatibility rules in
`tools.credential_broker` (BROKER_CONTRACT_COMPATIBLE and the refusal of a
newer root). Nothing here reads or writes a broker root.

  1  03B/03D: <account>/<source>, `.broker-lock`, `.broker-inflight`, `.broker-relogin`.
  2  049: adds the root's `broker-contract.json` and an instance registry's `broker_root`.
"""

BROKER_CONTRACT_VERSION = 2
