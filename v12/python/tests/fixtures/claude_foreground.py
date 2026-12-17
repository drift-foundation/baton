"""Scripted CLI boundary for the installed-layout foreground regression.

This models the CLI's documented background switch; it is not live Claude proof.
All paths are supplied by the fixture and stay in its private temporary root.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

PROVIDER = r'''
import json, os, subprocess, sys
from pathlib import Path
root, response, turn = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
def event(value):
    with (root / 'events').open('a') as stream:
        stream.write(json.dumps([turn, value]) + '\n')
event('background-requested')
# Two verification tasks may execute concurrently, but their caller must join
# both before it returns control. A pipe gate makes the incomplete state exact.
children = [subprocess.Popen([sys.executable, '-c',
    "import sys; from pathlib import Path; sys.stdin.buffer.read(1); Path(sys.argv[1]).write_text('passed')",
    str(root / ('verified-%s-%s' % (turn, index)))], stdin=subprocess.PIPE)
    for index in range(2)]
assert all(child.poll() is None for child in children)
foreground = os.environ.get('CLAUDE_CODE_DISABLE_BACKGROUND_TASKS') == '1'
if not foreground:
    event('control-returned-early')
for child in children:
    child.stdin.write(b'x'); child.stdin.close()
for child in children:
    assert child.wait(timeout=10) == 0
if not foreground:
    sys.exit(9)
assert all((root / ('verified-%s-%s' % (turn, index))).read_text() == 'passed' for index in range(2))
event('verification-finished')
event('control-returned')
Path('harness.py').write_text("print('verified candidate')\n")
if turn == 2:
    response.write_text(json.dumps({'schema': 'baton.worker-response/1', 'outcome': 'proposal', 'body': {}, 'attachments': []}))
    event('response-written')
print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'done'}))
'''


def main():
    import baton_worker
    import claude_agent
    import dogfood_entry
    import worker_inbox
    root = Path(sys.argv[1])
    # The staged image is this fixture's legacy container, not its enclosing
    # worker image. Keep both topology inputs inside the private fixture root.
    claude_agent.ClaudeAgent.LAYOUT_DOCUMENT = str(root / 'absent-layout-selection')
    claude_agent.ClaudeAgent.LAYOUT_MARKER = str(root / 'absent-layout-marker')
    baton_worker.INPUT_ROOT = claude_agent.INPUT_ROOT = str(root / 'input')
    baton_worker.OUTPUT_ROOT = claude_agent.OUTPUT_ROOT = str(root / 'output')
    claude_agent.CREDENTIAL_ROOT = str(root / 'credentials')
    claude_agent.worker_response.ROOT = str(root / 'response')
    claude_agent.worker_response.PATH = str(root / 'response/response.json')
    worker_inbox.available = lambda: False
    # 05J: the manager-delivered disk temp space this container is given. The
    # caller delivers it at <root>/storage/attempt-1/scratch (a link to disk
    # storage, resolved here) with the manager's own `temp_space.deliver`;
    # the verifier's bind is one SIMULATED mount-table line, and only that
    # path's ancestor proof is stood down. `sys.argv[2]`, when given, OMITS
    # one part of that delivery (`scratch`, `document` or `verifier-mount`),
    # exactly as a manager that failed to deliver it would.
    omitted = sys.argv[2] if len(sys.argv) > 2 else None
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
    claude_agent.ClaudeAgent.MOUNTINFO = str(table)
    proved = claude_agent.ClaudeAgent._proved_ancestors
    claude_agent.ClaudeAgent._proved_ancestors = (
        lambda self, place, facts: None if place == str(verifier) else proved(self, place, facts))
    calls = []
    def run(argv, **options):
        if argv[0] == 'claude':
            calls.append({'environment': options['env'], 'timeout': options['timeout']})
            (root / 'calls.json').write_text(json.dumps(calls))
            return subprocess.run([sys.executable, '-c', PROVIDER, str(root),
                                   claude_agent.worker_response.PATH, str(len(calls))], **options)
        return subprocess.run(argv, **options)
    status = dogfood_entry._production(place=str(root / 'launch.json'),
        build=lambda: claude_agent.ClaudeAgent(run=run, home=str(root / 'scratch')))
    with (root / 'events').open('a') as stream:
        stream.write(json.dumps([0, 'worker-returned']) + '\n')
    return status


if __name__ == '__main__':
    raise SystemExit(main())
