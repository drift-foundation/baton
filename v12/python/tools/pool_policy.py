"""Explicit execution-policy selection for future Jobs; historical operands stay frozen."""
from tools import command_errors
from copy import deepcopy
from contextlib import contextmanager

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import scheduler

MEMBER = 'execution_policy_selection'


def policy(seconds):
    from tools.next_run_bindings import execution_policy
    return execution_policy(seconds, 900, 1)


def selection(given):
    value = given.get(MEMBER)
    if value is None:
        return None
    supported = [digest(policy(seconds)) for seconds in (3600, 7200)]
    if (type(value) is not dict or set(value) != {'admission', 'supported'}
            or value['admission'] != supported[1] or value['supported'] != supported
            or given['policy_digest'] not in supported):
        raise ContractRefusal('policy', 'denied', 'unsupported execution policy selection')
    return value


def for_policy(given, wanted):
    """Resolve only an explicitly authorized policy; never alter the source manifest."""
    if wanted == given['policy_digest']:
        return given
    allowed = selection(given)
    if allowed is None or wanted not in allowed['supported']:
        raise ContractRefusal('policy', 'denied', 'Job execution policy is not authorized for this worker')
    manifest = dict(given['input_manifest'], policy_digest=wanted)
    manifest.pop('manifest_digest')
    manifest['manifest_digest'] = digest(manifest)
    return dict(given, policy_digest=wanted, input_manifest=manifest)


def admission(given):
    allowed = selection(given)
    return given if allowed is None else for_policy(given, allowed['admission'])


def prepare(document, inputs):
    """Preserve every installed identity and manifest; add an explicit policy capability."""
    from tools import stage_execution, worker_image_upgrade
    after, new_inputs = deepcopy(document), deepcopy(inputs)
    supported = [digest(policy(seconds)) for seconds in (3600, 7200)]
    for worker in after['workers']:
        # 084L3 (owner Round 12): every worker that takes template stages, a stage worker (no role) too.
        if not scheduler.template_role(worker['role']):
            continue
        given = worker['deployment']
        matching = [one for one in new_inputs['workers'] if one['worker_id'] == worker['worker_id']]
        if not matching:
            # add-worker publishes deployment capacity without rewriting the
            # original install inputs. Retain that already configured identity.
            from tools import pool
            installed = pool.installed_worker(worker)
            new_inputs['workers'].append(installed)
        else:
            installed = worker_image_upgrade.worker_in(new_inputs, worker['worker_id'])
        if installed['participant'] != given['participant'] or installed['role'] != worker['role']:
            raise ContractRefusal('policy', 'denied', 'installed worker identity disagrees')
        for key, value in installed['deployment'].items():
            if key not in ('authority_store', 'authority_uuid', 'participant', 'principal', 'launch_role') and given.get(key) != value:
                raise ContractRefusal('policy', 'denied', 'install inputs and deployment disagree: ' + key)
        given[MEMBER] = dict(admission=supported[1], supported=supported)
        selection(given)
        installed['deployment'][MEMBER] = deepcopy(given[MEMBER])
    stage_execution.held_configuration(after)
    return new_inputs, after


INTENT = 'pool-policy-transition.json'


def arguments(verbs):
    parser = verbs.add_parser('transition-policy', help='authorize two-hour admissions and preserve historical one-hour Jobs')
    parser.add_argument('--instance', required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    parser.add_argument('--expected-configuration', required=True, help='canonical JSON SHA256 of deployment.json (pool policy-identity)')
    identity = verbs.add_parser('policy-identity', help='read the canonical configuration identity without changing it')
    identity.add_argument('--deployment', required=True)


@contextmanager
def _exclusive(selector):
    from baton_v12.worker_manager import ControlStore, workspaces
    from tools import pool, stage_execution
    document = pool.read_configuration(selector['deployment'])
    roots = {worker['deployment']['workspace_storage'] for worker in document['workers']}
    if len(roots) != 1:
        raise pool.PoolRefusal('policy transition requires one instance workspace root')
    with ControlStore.open_readonly(selector['control_store'], incarnation='pool-policy', clock=stage_execution._now) as control:
        with workspaces.hold_manager_instance(control, roots.pop()):
            yield


def transition(args):
    from pathlib import Path
    from tools import instance, job_status, pool, runtime_upgrade, stack, worker_image_upgrade
    from tools.fresh_attempt_ports import DeploymentBinding
    from tools.manual_job import _owner_actor

    from baton_v12.worker_manager import boundaries
    boundaries.identity(args.operation, "policy transition operation")
    identity = worker_image_upgrade.file_identity
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    root = Path(selector['destination'])
    selected = dict(operation=args.operation, expected_configuration=args.expected_configuration, actor=actor)
    receipt = root / ('pool-policy-' + digest(args.operation)[7:] + '.json')
    pending = root / INTENT
    places = (root / 'install-inputs.json', Path(selector['deployment']))
    with stack.admission(Path(selector['state'])), DeploymentBinding(root)._publishing(policy_transition=True), _exclusive(selector):
        runtime_upgrade._stopped(Path(selector['state']))
        if any(path.is_symlink() for path in (*places, pending, receipt)):
            raise pool.PoolRefusal('policy transition files must be local regular files')
        if receipt.exists():
            result = pool.read_configuration(receipt)
            if result['selection'] != selected:
                raise pool.PoolRefusal('policy operation already names different operands')
            if pending.exists():
                retained = pool.read_configuration(pending)
                if (retained['selection'] != selected or result['after'] != [identity(one) for one in retained['after']]
                        or result['after'] != [identity(pool.read_configuration(path)) for path in places]):
                    raise pool.PoolRefusal('committed policy transition conflicts with pending publication')
                pending.unlink()
            return result
        if (root / runtime_upgrade.INTENT).exists() or (root / worker_image_upgrade.INTENT).exists():
            raise pool.PoolRefusal('finish the pending runtime/image upgrade first')
        runtime_upgrade._quiet(selector, job_status.read)
        inputs, document = [pool.read_configuration(path) for path in places]
        if document['authority_uuid'] != selector['authority_uuid'] or pool.job_store_of(document) != selector['job_store']:
            raise pool.PoolRefusal('policy transition identifies different stores')
        if pending.exists():
            intent = pool.read_configuration(pending)
            if intent['selection'] != selected or intent['digest'] != identity({k: v for k, v in intent.items() if k != 'digest'}):
                raise pool.PoolRefusal('retry the exact pending policy transition; intent mismatch')
        else:
            if worker_image_upgrade.file_identity(document) != args.expected_configuration:
                raise pool.PoolRefusal('configuration changed since selection')
            after = prepare(document, inputs)
            intent = dict(selection=selected, before=[identity(inputs), identity(document)], after=after)
            intent['digest'] = identity(intent)
            instance.publish(pending, intent)
        for path, current, original, new in zip(places, (inputs, document), intent['before'], intent['after'], strict=True):
            if current != new and identity(current) != original:
                raise pool.PoolRefusal('configuration drift during pending policy transition: ' + str(path))
        for path, current, new in zip(places, (inputs, document), intent['after'], strict=True):
            if current != new:
                instance.publish(path, new)
        result = dict(selection=selected, before=intent['before'], after=[identity(one) for one in intent['after']])
        instance.create(receipt, result)
        pending.unlink()
        return result


def run(args, stream):
    import json
    from tools import instance, pool, runtime_upgrade, stack
    from tools.fresh_attempt_ports import BindingRefusal
    try:
        print(json.dumps(transition(args), sort_keys=True), file=stream)
        return 0
    except (ContractRefusal, pool.PoolRefusal, instance.InstanceRefusal, runtime_upgrade.UpgradeRefusal,
            stack.StackRefusal, BindingRefusal, OSError, ValueError) as error:
        command_errors.diagnostic('refused: ' + str(error), file=stream)
        return 2
