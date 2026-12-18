"""05R: the installed entry points of integration, managed apply and research.

Run by `tests.manager.test_guarded_roles` as `python -B -c <this source>
<config.json>` in a child whose only import root is one staged image
(`/opt/baton/` of `Dockerfile.integration` or `Dockerfile.claude`). No test
package is importable here, so no harness default delivers a temp space: what
the adapter finds is exactly what the caller delivered with the manager's own
`temp_space.deliver`, less the one part `omitted` names.

LABELLED SIMULATIONS, the same two `claude_foreground.py` uses: the verifier's
bind is one synthetic mount-table line (an unprivileged test cannot mount), and
only that path's ancestor proof is stood down. The provider is a scripted child
at the adapter's own process seam. Nothing here is live-provider proof.

GIT IS REAL. The integration's revision read is the workload's own
`git_revision` child; the caller puts a recording pass-through `git` first on
PATH (it notes its argv and `TMPDIR`, then executes the real Git), so what a
case reads is what that real child was started with.
"""
import json
import subprocess
import sys
from pathlib import Path


def delivered(root, omitted):
    """Point the adapter at the caller's delivery, less `omitted`."""
    import claude_agent
    agent = claude_agent.ClaudeAgent
    agent.LAYOUT_DOCUMENT = str(root / 'absent-layout-selection')
    agent.LAYOUT_MARKER = str(root / 'absent-layout-marker')
    claude_agent.CREDENTIAL_ROOT = str(root / 'credentials')
    claude_agent.worker_response.ROOT = str(root / 'response')
    claude_agent.worker_response.PATH = str(root / 'response/response.json')
    scratch = (root / 'storage').resolve() / 'attempt-1' / 'scratch'
    verifier = scratch / '.baton-verifier-tmp'
    if omitted == 'document':
        (scratch / '.baton-temp-space.json').unlink()
    claude_agent.TEMP_DISK_ROOT = str(root / 'no-scratch') if omitted == 'scratch' else str(scratch)
    claude_agent.VERIFIER_TEMP_TARGET = str(verifier)
    table = root / 'mountinfo'
    table.write_text(Path('/proc/self/mountinfo').read_text()
                     + ('' if omitted == 'verifier-mount' else
                        '999999 1 0:999 / %s rw,relatime shared:1 - ext4 /dev/simulated rw\n' % verifier))
    agent.MOUNTINFO = str(table)
    proved = agent._proved_ancestors
    agent._proved_ancestors = (
        lambda self, place, facts: None if place == str(verifier) else proved(self, place, facts))
    return claude_agent


def recorded(root, name, value):
    place = root / name
    held = json.loads(place.read_text()) if place.exists() else []
    held.append(value)
    place.write_text(json.dumps(held))


def integration(root, given):
    """`integration_entry.main`, the ordinary one-shot delivery."""
    claude_agent = delivered(root, given.get('omitted'))
    import integration_entry

    def run(argv, **options):
        recorded(root, 'calls.json', {'argv0': argv[0], 'environment': options.get('env')})
        done = subprocess.run(
            [sys.executable, '-I', '-B', given['provider'], 'import', argv[-1]],
            cwd=options.get('cwd'), env=dict(options.get('env') or {}),
            stdout=options.get('stdout'), stderr=options.get('stderr'),
            timeout=options.get('timeout'))
        return subprocess.CompletedProcess(list(argv), done.returncode, None, None)

    return integration_entry.main(
        agent=claude_agent.ClaudeAgent(run=run, home=str(root / 'agent')),
        launch_place=given['launch_place'], assignment_root=given['assignment_root'],
        result_root=given['result_root'], bundle_root=given['bundle_root'],
        target_root=given['target_root'],
        # THE REAL GIT READER unless a case names a revision: the accepted
        # base of the staged bundle is a synthetic revision no repository
        # has, so the one case that needs an `integrated` ending answers it.
        revision=None if given.get('revision') is None else (lambda place: given['revision']))


def managed_apply(root, given):
    """`integration_entry.main` over a delivery that carries an apply request:
    the managed branch, through `baton_worker.main` and its command frames."""
    delivered(root, given.get('omitted'))
    import baton_worker
    import integration_entry
    baton_worker.INPUT_ROOT = str(root / 'input')
    baton_worker.OUTPUT_ROOT = str(root / 'output')
    return integration_entry.main(launch_place=str(root / 'launch.json'),
                                  bundle_root=str(root / 'input' / 'source'))


def research(root, given):
    """`dogfood_entry._production`, the Claude image's launch entry, for a
    launch whose role is research. Git children are RECORDED at the adapter's
    own `_research_git` and then run for real."""
    claude_agent = delivered(root, given.get('omitted'))
    import baton_worker
    import dogfood_entry
    import worker_inbox
    baton_worker.INPUT_ROOT = claude_agent.INPUT_ROOT = str(root / 'input')
    baton_worker.OUTPUT_ROOT = claude_agent.OUTPUT_ROOT = str(root / 'output')
    worker_inbox.available = lambda: False
    # THE REAL SELECTION GATE over a real /6 delivery: `_provider_selection`
    # and `provider_policy.validate_delivery` are the installed ones. Two
    # LABELLED SIMULATED MOUNTS stand for what only a container has. The
    # image's retained provider home is a directory of this case, named in
    # both the delivery and this process's policy; and the read-only
    # credential bind, which only a container's mount table can prove, is
    # taken as delivered. No provider is reached: `run` below answers.
    import provider_policy
    import provider_policy.home
    provider_policy.HOME = given['retained_home']
    provider_policy.ENVIRONMENT['HOME'] = given['retained_home']
    provider_policy.home.validate_readonly_mount = lambda *held, **named: None
    git = claude_agent._research_git

    def recording(repository, args, limit, deadline, *carried):
        recorded(root, 'git.json', {'args': list(args), 'carried': list(carried)})
        return git(repository, args, limit, deadline, *carried)

    claude_agent._research_git = recording
    work = claude_agent.ClaudeAgent.work

    def explained(self, *held, **named):
        # The exchange answer carries only the closed type; a case that fails
        # reads the sentence here.
        try:
            return work(self, *held, **named)
        except BaseException as failed:
            import traceback
            (root / 'failure.txt').write_text(repr(failed) + '\n' + traceback.format_exc())
            raise

    claude_agent.ClaudeAgent.work = explained

    def run(argv, **options):
        recorded(root, 'calls.json', {'argv0': argv[0]})
        return subprocess.CompletedProcess(list(argv), 1, None, None)

    return dogfood_entry._production(
        place=str(root / 'launch.json'),
        build=lambda: claude_agent.ClaudeAgent(run=run, home=str(root / 'scratch')))


def main():
    given = json.loads(Path(sys.argv[1]).read_text())
    root = Path(given['root'])
    return {'integration': integration, 'managed-apply': managed_apply,
            'research': research}[given['role']](root, given)


if __name__ == '__main__':
    raise SystemExit(main())
