# W197661 fixture agents

Deterministic test doubles for the one-image fixture worker of W197661 (worker
launch version mismatch). They were moved here verbatim on 2026-12-06 from the
retired record's `instance-201492/context/worker/`:

- `fixture_entry.py`: dispatches a delivery to the integration or the proposing workload;
- `importing_agent.py`, `importing_entry.py`: the importing integration agent and its entry;
- `proposing_agent.py`, `proposing_entry.py`: the proposing agent and its entry.

`tests.manager.test_fixture_dispatch`, `test_importing_fixture` and
`test_proposing_fixture` put this directory on the import path together with
TODAY's `v12/worker` and `v12/python/src/baton_v12`, the way the images lay out
top-level names. The historical worker copies, the `Dockerfile.fixture` recipe
and the episode's composed documents were not carried forward; the cases that
only described that retired image were retired with them.
