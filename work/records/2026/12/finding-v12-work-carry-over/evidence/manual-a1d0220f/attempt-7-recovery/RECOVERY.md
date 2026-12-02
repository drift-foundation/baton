# Writer-proof successor, implementation attempt 7

Job `24e32d74-a006-4939-a35b-c9c2ad0340c1`, attempt `5728de4ddc50c3a6d709f7fcaa58fd75f4853305e830a354e3eb00a98b0bfc8a`.

Unpack attempt-7.tar.gz into a new empty directory to recover the original proposal and oversized handoff. In a disposable clone containing base 81f018fd19abfcd9a16454ee44f5542ff09c47e7, run `git bundle verify /absolute/path/to/retained/proposal/objects.bundle` followed by `git fetch /absolute/path/to/retained/proposal/objects.bundle HEAD`. FETCH_HEAD must be 3d98109af91120e5244382ede92e65033901d113, tree a72f9c976120e2ee8882268941cb9a9e7d72b48f. The original output was recovered from mutable storage after the failed run. Baton did not seal it.

reviewer-probes.tar.gz contains K's proposed correction, regression source, probes and observations. These are separate from attempt 7. The process-exit race (R3), accounted verification, independent review and selected field qualification remain open. Consult the dated report for exact findings, package digests and limitations.
