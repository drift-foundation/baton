"""07X: THE ONE INTERPRETER of the verifier-delivery fixture data, for a child
that can import only an installed image (`claude_foreground.py`,
`guarded_roles_entry.py`). Dependency-free: the parent harness
(`tests.manager.worker_temp.for_child`) writes `<root>/mountinfo` and
`<root>/verifier-roots.json` and copies this file to `<root>`; the child runs
it with `runpy.run_path` and calls `install`.

LABELLED SIMULATION: the verifier binds are synthetic mount-table lines (an
unprivileged test cannot mount), and only those paths' ancestor proofs are
stood down.
"""
import json


def install(claude_agent, root, omitted=None):
    """Point the adapter at the caller's delivery at
    `<root>/storage/attempt-1/scratch`, less `omitted` (`scratch` or
    `document`; `verifier-mount` is left out of the table by the parent)."""
    agent = claude_agent.ClaudeAgent
    scratch = (root / 'storage').resolve() / 'attempt-1' / 'scratch'
    held = [tuple(one) for one in json.loads((root / 'verifier-roots.json').read_text())]
    places = [place for _name, place in held]
    if omitted == 'document':
        (scratch / '.baton-temp-space.json').unlink()
    claude_agent.TEMP_DISK_ROOT = str(root / 'no-scratch') if omitted == 'scratch' else str(scratch)
    claude_agent.VERIFIER_TEMP_TARGET = places[0]
    claude_agent.VERIFIER_ROOT_TARGETS = tuple(held[1:])
    agent.MOUNTINFO = str(root / 'mountinfo')
    proved = agent._proved_ancestors
    agent._proved_ancestors = (
        lambda self, place, facts: None if place in places else proved(self, place, facts))
