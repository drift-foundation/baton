# Private verifier stop replay qualification

The failure reported on base `e17e252632362eb108efdca080ecc18784d68e21`
with Docker 29.1.3 was a second `POST /containers/{exact-id}/stop` returning
HTTP 304 after successful stop, followed by `ContractRefusal` after reopening
ControlStore. The response adapter now accepts 304 only on the stop POST.
Engine.stop then requires the exact ID, request and operation labels, Running
false and Status exited/dead. Missing runtime, unsupported state and other HTTP
errors retain the hold. An existing token binding is read and compared during
reconciliation; cancellation does not replay an acting bind through its fence.

## Deterministic evidence

Affected logical groups: tools-pure and manager-pure. Existing test modules were
extended; no registry or skip changes. Host-composition fixtures simulate HTTP,
Docker, quota and mount boundaries, while exercising production response parsing,
Engine, ControlStore, resource tokens, source custody and service replay.

Focused selection (from v12):

```sh
just test-one tests.tools.test_private_verifier_host tests.manager.test_private_verifier
sh python/verify-private-verifier.sh
```

The 28 focused tests passed in 3.229 seconds (zero failures/errors/skips).
`test-one` is unaccounted; this is not a full group or suite claim. The focused
log is `/scratch/verifier-focused.log` in the worker's private scratch, outside
the proposal. Its sibling `.summary.json` compares 28 collected IDs with the
28 passing log entries using the runner's accounting function; `.header.json`
records the interpreter and selection, and `.source-after.json` records source
identity after execution. No before-run source identity was captured, so this
does not claim the group runner's source-drift check. Preserve these scratch
files externally if needed beyond worker teardown. Initial launcher attempts failed before tests started because
/tmp is noexec; `TMPDIR=/scratch` fixed that. The first executed regression run
failed on fenced binding replay; the final run includes that correction.

New coverage includes cancellation while the command finishes with exit zero;
loss of stop reply before manager restart; repeated HTTP 304; exactly one token
return; one container and two execs (preparation and command); retained output;
no review handoff after cancellation; held ownership and conflicting acquisition
refusal for unknown/foreign runtime observations. Other HTTP statuses and 304 on
start/exec/inspect still refuse. Existing custody-drift and command-loss tests
remain required.

## Disposable host reproduction (required before release)

Not executed in the provider container. Run on a separately selected disposable
host Docker engine, never by exposing its socket to a worker. Prerequisites:
prepared v12 interpreter, explicit local socket, and a preloaded immutable Linux
image with `/bin/sh` and `sleep`. No image build or pull is implied. Set
`STOP_REPLAY_SOCKET`, `STOP_REPLAY_IMAGE` (sha256 identity) and
`STOP_REPLAY_EVIDENCE` (new private directory outside the proposal). Record
`docker version` against that same engine and the exact candidate diff/source
identity beside the log. From v12/python, execute the following with the prepared
interpreter and `PYTHONPATH=src` (redirect stdout/stderr to the evidence directory).

```python
import os
from datetime import datetime, timezone
from pathlib import Path
from baton_v12.contracts import digest
from baton_v12.worker_manager.store import ControlStore
from tests.manager.test_private_verifier import completed
from tools import private_verifier_engine as engine

root = Path(os.environ['STOP_REPLAY_EVIDENCE'])
root.mkdir(mode=0o700, exist_ok=False)
request, _ = completed()
image = os.environ['STOP_REPLAY_IMAGE']
assert image.startswith('sha256:') and len(image) == 71
request['toolchain']['image'] = image
request['limits']['shutdown_seconds'] = 2
statuses = []
original = engine.UnixConnection
class Trace(original):
    def request(self, method, url, *args, **kwargs):
        self.operation = (method, url)
        return super().request(method, url, *args, **kwargs)
    def getresponse(self):
        response = super().getresponse()
        statuses.append((*self.operation, response.status))
        print(*statuses[-1], flush=True)
        return response
engine.UnixConnection = Trace
api = engine.DockerAPI(os.environ['STOP_REPLAY_SOCKET'])
created = api.call('POST', '/containers/create', {
    'Image': image, 'Entrypoint': ['/bin/sh', '-c', 'exec sleep 120'],
    'Labels': {'baton.verifier.request': digest(request),
               'baton.verifier.operation': request['identity']['operation']},
    'HostConfig': {'NetworkMode': 'none', 'ReadonlyRootfs': True,
                   'CapDrop': ['ALL'], 'SecurityOpt': ['no-new-privileges:true']}})
runtime = {'id': created['Id']}
(root / 'runtime-id').write_text(runtime['id'])
api.call('POST', '/containers/' + runtime['id'] + '/start')
for incarnation in ('original', 'restarted'):
    with ControlStore.open(str(root / 'control.sqlite3'), incarnation=incarnation,
            clock=lambda: datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')) as control:
        adapter = engine.Engine(control, api=api, storage=None, resources=None,
                                uid=65532, gid=65532)
        observed = adapter.stop(request, runtime)
        assert observed['Id'] == runtime['id']
        assert observed['State']['Running'] is False
        assert observed['State']['Status'] in ('exited', 'dead')
assert [s for m, p, s in statuses if '/stop?' in p] == [204, 304]
# Remove only this recorded disposable container after positive cessation.
assert api.call('DELETE', '/containers/' + runtime['id']) is not None
```

If interrupted, retain the recorded ID and evidence, inspect that exact container
and finish its stop/cleanup on the host; do not remove by a guessed name. Run the
focused deterministic selection on the same candidate too. This reproduction
qualifies the actual response and cessation boundary only: broader storage and
native handoff qualification remain separate, and deterministic tests do not
certify Docker confinement or real storage provisioning.
