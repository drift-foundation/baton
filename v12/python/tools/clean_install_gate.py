"""04E clean-install gate orchestration; effects belong to an injected runner.

The runner is a callable taking one JSON-compatible step and returning
{returncode: int, evidence: ...}. It owns a NEW isolated container and Docker
daemon for this plan, transfers the archive as bytes (never a host bind), and
implements the semantic probe operations using the shipped runtime. No implicit
host Docker/socket access, provider credentials or source checkout is allowed.

This slice defines and tests the plan/runner contract, not a production Docker
adapter or a working release hook. A fake runner proves ordering/refusals only.
The later release slice must supply that adapter and shipped deterministic probe
before treating this record as release evidence.
"""
from pathlib import Path
import hashlib

SCHEMA = 'baton.clean-install-gate/1'


def plan(tarball):
    archive = Path(tarball)
    archive_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    # A semantic plan avoids inventing installed CLI verbs for the fake-provider
    # fixture, which is not yet shipped by release.py. These are runner operations.
    return [
        {'name': 'fresh-container', 'operation': 'create', 'mounts': [],
         'environment': {}, 'docker_daemon': 'private', 'network': 'build-only'},
        {'name': 'unpack', 'operation': 'unpack-archive', 'sha256': archive_digest,
         'destination': '/opt/release', 'reject_links_and_traversal': True},
        {'name': 'build-images', 'operation': 'install-worker-context',
         'context': '/opt/release/worker-context', 'state': '/var/lib/baton/image-install'},
        {'name': 'bootstrap', 'operation': 'bootstrap-probe', 'provider': 'deterministic-fake',
         'runtime': '/opt/release/distro/baton-v12-stack', 'destination': '/var/lib/baton/instance',
         'workspace_group': 'allocate-local', 'broker_root': '/var/lib/baton/broker', 'credentials': []},
        {'name': 'job-end-to-end', 'operation': 'run-probe-job', 'jobs': 1,
         'require': ['terminal-run', 'retained-result', 'independent-review'], 'live_provider': False},
        {'name': 'status', 'operation': 'read-status', 'require': ['probe-job', 'terminal-run']},
        {'name': 'tui', 'operation': 'read-tui', 'require': ['probe-job', 'terminal-run']},
        {'name': 'cleanup', 'operation': 'remove-owned-container-and-daemon'},
    ]


def gate(tarball, *, run):
    """Run every step in order, stop at failure, and always request cleanup.

    `run` must be explicitly selected; this function never falls back to a host
    executor. The caller supplies the archive bytes to its runner at construction
    and the unpack step checks the plan's digest. Cleanup failure also fails the
    gate. Evidence is runner-observed, not inferred from an exit code here.
    """
    steps = plan(tarball)
    record = {'schema': SCHEMA, 'archive_sha256': steps[1]['sha256'], 'passed': False,
              'failed_step': None, 'steps': [], 'plan': steps}
    def execute(step):
        try:
            result = run(dict(step))
            if not isinstance(result, dict) or type(result.get('returncode')) is not int:
                raise ValueError('runner must return an integer returncode')
        except Exception as error:
            result = {'returncode': 1, 'error': str(error)}
        record['steps'].append({'name': step['name'], 'result': result})
        if result['returncode'] != 0 and record['failed_step'] is None:
            record['failed_step'] = step['name']
        return result['returncode'] == 0
    for step in steps[:-1]:
        if not execute(step):
            break
    execute(steps[-1])
    record['passed'] = record['failed_step'] is None
    return record
