"""Deterministic comparable workloads; real owners, synthetic engine/providers."""
import json
import os
import unittest
import uuid

from baton_v12.contracts import digest
from baton_v12.job_manager import creation, design_approval, scheduler, status, sweep, role_contract, review_verdicts
from baton_v12.worker_manager import model_attribution, provider_home, attempts, review_cycles
from tests.tools import test_design_approval as fixtures

ACCEPTED = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Deterministic independent review.'))}
EDITS = {'DESIGN.md': 'Deterministic design.\n', 'harness.py': "print('design')\n"}
CODE = {'harness.py': "print('verified code')\n"}


class Comparison(unittest.TestCase):
    def workload(self, size, template, count):
        case = fixtures.NineWorkerCase()
        case.pool_size = size
        case.template = template
        case.design_role = 'design' if template == role_contract.DESIGN_TEMPLATE_2 else 'implementation'
        environment = case.environment
        case.environment = lambda: dict(environment(), GIT_AUTHOR_DATE='2026-12-03T00:00:00Z', GIT_COMMITTER_DATE='2026-12-03T00:00:00Z')
        case.setUp()
        self.addCleanup(case.doCleanups)
        def subscription(worker):
            return 'codex-default' if worker == 'implementation-worker' else worker.split('-', 1)[1]
        trace = []
        tick = 0
        original = case.provider
        def provider(**operands):
            invoke = original(**operands)
            def run(argv, **options):
                actual = argv[0] in ('claude', 'codex') and '--version' not in argv
                if actual:
                    allocation = scheduler.allocation_of(case.held.job, case.current_attempt)
                    event = dict(tick=tick, attempt=case.current_attempt, job=case.job_id,
                                 worker=allocation['worker_id'], principal=allocation['canonical_principal'], provider=argv[0],
                                 stage=case.current_stage, subscription=subscription(allocation['worker_id']))
                    selected = model_attribution.selection_of(held.control, case.current_attempt)
                    event['checkout'] = str(options['cwd'])
                    event['context'] = str(provider_home.location(selected['home_root'], selected['delivery']['home_identity']).resolve())
                    trace.append(dict(event, event='provider-start'))
                result = invoke(argv, **options)
                if actual:
                    trace.append(dict(event, event='provider-progress'))
                return result
            return run
        case.provider = provider
        held = case.started_design()
        case.held = held
        ids = [case.job_id]
        for number in range(1, count):
            job_id = str(uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, 'nine-worker-workload/' + str(number)).bytes, version=4))
            case.create_second(held, job_id, template)
            ids.append(job_id)
        case.a = case.authority()
        case.actor = dict(authority_uuid=case.a.authority_uuid, participant=fixtures.fixture.OWNER,
                          principal=case.a.principal_of(fixtures.fixture.OWNER), uid=os.getuid())
        case.assignment = dict(statement='Implement the reviewed design.', scope={'work': ['harness.py'], 'tests': []}, verification=['python3', 'harness.py'])
        completed = set()
        calls = set()
        snapshots = []
        waits = {}
        previous = {}
        for tick in range(80):
            sweep(held.job, held.composed, now=fixtures.fixture.fixtures.NOW)
            observed = status(held.job, held.composed, observed_at=fixtures.fixture.fixtures.NOW)
            active = []
            ready = []
            for job in observed['jobs']:
                for stage in job['stages']:
                    self.assertNotEqual(stage['state'], 'exceptional', json.dumps(stage))
                    allocation = stage.get('allocation')
                    if allocation and allocation['allocation_state'] == 'reserved' and stage['state'] in ('waiting', 'running', 'reviewing', 'answering'):
                        active.append(dict(job=job['job_id'], stage=stage['kind'], attempt=stage['attempt_id'], worker=allocation['worker_id']))
                    if stage['state'] == 'waiting' and stage['attempt_id'] not in calls:
                        ready.append((job, stage))
                    for deferred in stage.get('deferral') or []:
                        reason = deferred.get('message', 'unknown')
                        waits[reason] = waits.get(reason, 0) + 1
                case.job_id = job['job_id']
                if design_approval.selected(held.job, case.job_id):
                    design_kind = 'design-review' if template == role_contract.DESIGN_TEMPLATE_2 else 'review'
                    design_stage = next(s for s in job['stages'] if s['kind'] == design_kind)
                    if design_stage['state'] == 'completed' and design_approval.continuation(held.job, case.job_id) is None:
                        case.approve()
                approval = design_approval.continuation(held.job, case.job_id)
                if all(s['state'] == 'completed' for s in job['stages']) and (not design_approval.selected(held.job, case.job_id) or approval and approval['launched']):
                    completed.add(case.job_id)
            current = {a['attempt']: a for a in active}
            for attempt in current.keys() - previous.keys():
                trace.append(dict(current[attempt], tick=tick, event='launch-observed'))
            for attempt in previous.keys() - current.keys():
                trace.append(dict(previous[attempt], tick=tick, event='settlement-observed'))
            previous = current
            snapshots.append(dict(tick=tick, active=active, completed=len(completed)))
            print('WORKLOAD_TICK', size, template, tick, [(j['job_id'][:4], [(s['kind'], s['state']) for s in j['stages']]) for j in observed['jobs']], flush=True)
            # A batch of provider observations occurs while every ready attempt
            # remains launched and unsettled. Settlement is the NEXT sweep.
            for job, stage in ready:
                case.current_stage = stage['kind']
                case.job_id = job['job_id']
                case.work = creation.created_job_of(held.job, case.job_id)['work_id']
                role = 'review' if stage['kind'] == 'design-review' else stage['kind']
                attempt = stage['attempt_id']
                roots = held.roots if attempt == held.attempt_id else case.mounted(held.composed, role, attempt)
                designing = stage['kind'] == 'design' or template == role_contract.DESIGN_TEMPLATE and stage['kind'] == 'implementation' and stage['episode'] == 1
                edits = ACCEPTED if role == 'review' else EDITS if designing else CODE
                self.assertEqual(case.turn(held.control, role, attempt, roots, edits=edits), 0)
                calls.add(attempt)
            if len(completed) == count:
                break
        self.assertEqual(len(completed), count, snapshots[-1])
        self.assertEqual(len(case.published_commands), len(calls))
        verdicts = {}
        for job in observed['jobs']:
            final = next(s for s in job['stages'] if s['kind'] == 'review')
            attempt = final['attempt_id']
            generation = attempts.assignment_of(held.control, attempt)['generation']
            code = review_verdicts.matching(held.control, attempt_id=attempt, generation=generation)
            self.assertIsNotNone(code)
            self.assertEqual(code['disposition'], 'accepted')
            verdicts[job['job_id']] = dict(code=code)
            approved = design_approval.continuation(held.job, job['job_id'])
            if approved:
                design = review_cycles.verdict_of(held.control, approved['receipt']['design']['verdict_id'])
                self.assertEqual(design['disposition'], 'accepted')
                self.assertNotEqual(design['verdict_id'], code['verdict_id'])
                verdicts[job['job_id']]['design'] = design
        for attempt in calls:
            self.assertEqual(model_attribution.assessment_of(held.control, attempt)['outcome'], 'matched')
        progress = [e for e in trace if e['event'] == 'provider-progress']
        workers = {event['worker'] for event in progress}
        # Progress is observed within the same barrier interval, while the real
        # manager retains both launches until the following settlement sweep.
        progressing = []
        same_subscription = set()
        for snapshot in snapshots:
            active = {a['attempt'] for a in snapshot['active']}
            events = [e for e in progress if e['tick'] == snapshot['tick'] and e['attempt'] in active]
            progressing.append(len(events))
            for name in ('codex-default', 'codex-pushcoin', 'claude'):
                if len({e['worker'] for e in events if e['subscription'] == name}) >= 2:
                    same_subscription.add(name)
        self.assertGreaterEqual(max(progressing), 2)
        contexts = {e['context'] for e in progress}
        identities = {(e['job'], e['worker']) for e in progress}
        self.assertEqual(len(contexts), len(identities))
        configuration = scheduler.active_pool_document(held.job)
        result = dict(simulated=True, pool_size=size, template=template, jobs=count, completed=len(completed),
                      source_head=case.base, inputs_digest=digest(dict(design=EDITS, code=CODE, review=ACCEPTED, jobs=ids, approval_delay=0, ticks=80)),
                      verdicts=verdicts, configuration=configuration, configuration_digest=digest(configuration),
                      max_progress=max(progressing), same_subscription_progress=sorted(same_subscription),
                      max_overlap=max(len(s['active']) for s in snapshots), workers=sorted(workers), ticks=snapshots, events=trace, waits=waits)
        print('NINE_WORKER_WORKLOAD ' + json.dumps(result, sort_keys=True))
        case.doCleanups()
        return result

    def test_comparable_ordinary_workload(self):
        ordinary = [self.workload(size, role_contract.HANDOFF_TEMPLATE, 6) for size in (3, 9)]
        self.assertEqual(ordinary[0]['source_head'], ordinary[1]['source_head'])
        self.assertEqual(ordinary[0]['inputs_digest'], ordinary[1]['inputs_digest'])
        self.assertGreaterEqual(ordinary[1]['max_overlap'], ordinary[0]['max_overlap'])

    def test_dedicated_design_pipeline(self):
        design = self.workload(9, role_contract.DESIGN_TEMPLATE_2, 9)
        # 084L (owner Round 12): a Run's design and implementation share one producer binding, which any producer-lane
        # worker holds whatever its configured role; all nine workers serve.
        self.assertEqual(design['completed'], 9)
        self.assertEqual(len(design['workers']), 9)
        self.assertEqual(design['same_subscription_progress'], ['claude', 'codex-default', 'codex-pushcoin'])

    def test_legacy_design_baseline(self):
        legacy = self.workload(3, role_contract.DESIGN_TEMPLATE, 9)
        self.assertEqual(legacy['completed'], 9)

    def test_three_worker_pool_serves_new_design_template(self):
        # 084L (owner Round 12, superseding the refusal for want of a design worker): the implementation workers
        # hold the design's producer binding.
        from baton_v12.job_manager import scheduler
        case = fixtures.NineWorkerCase()
        case.pool_size = 3
        case.setUp()
        self.addCleanup(case.doCleanups)
        held = case.started_design()
        case.drive(held.job, held.composed, 'design', 'waiting', ticks=16)
        self.assertTrue(scheduler.role_assignment(held.job, case.job_id, 'design')['worker_id'].startswith('implementation-'))


class InFlight(unittest.TestCase):
    """Real dispatched turns in separate processes; only provider/engine are fake."""

    def exercise(self, subscription, serial):
        import multiprocessing
        from pathlib import Path
        from baton_v12.job_manager import submission

        case = fixtures.NineWorkerCase()
        case.selection_args = ['--design-profile', 'producer-' + subscription]  # 084L: the shared producer
        case.setUp()
        self.addCleanup(case.doCleanups)
        held = case.started_design()
        first_job = case.job_id
        case.create_second(held, template=role_contract.HANDOFF_TEMPLATE,
                           selection_args=['--implementation-profile', 'implementation-' + subscription])
        second_job = case.job_id
        case.drive(held.job, held.composed, 'implementation', 'waiting', ticks=16)
        turns = []
        for job, role in ((first_job, 'design'), (second_job, 'implementation')):
            case.job_id = job
            stage = next(s for s in submission.stages_of(held.job, job) if s['kind'] == role)
            allocation = scheduler.role_assignment(held.job, job, role)
            attempt = next(a['assignment_id'] for a in scheduler.allocation_rows(held.job, stage['stage_id']) if a['allocation_state'] == 'reserved')
            selected = model_attribution.selection_of(held.control, attempt)
            turns.append(dict(job=job, role=role, attempt=attempt, worker=allocation['worker_id'],
                              principal=allocation['canonical_principal'], roots=held.roots if attempt == held.attempt_id else case.mounted(held.composed, role, attempt),
                              home=str(provider_home.location(selected['home_root'], selected['delivery']['home_identity']).resolve())))
        for field in ('worker', 'principal', 'home'):
            self.assertNotEqual(turns[0][field], turns[1][field])
        self.assertNotEqual(turns[0]['roots']['workspace'], turns[1]['roots']['workspace'])
        deployments = {w['worker_id']: w['deployment'] for w in case.created_configuration['workers']}
        self.assertEqual(deployments[turns[0]['worker']]['credential_profile'], deployments[turns[1]['worker']]['credential_profile'])
        self.assertEqual({c['attempt_id'] for c in case.published_commands}, {t['attempt'] for t in turns})
        self.assertEqual(len(case.published_commands), 2)

        # Fork isolates the worker fixture's container-root module constants.
        # The manager is quiescent throughout; children consume already-dispatched
        # commands and publish exchange files, never run concurrent manager sweeps.
        context = multiprocessing.get_context('fork')
        processes, connections, trace = [], [], []
        original = case.provider

        def child(turn, channel):
            try:
                case.job_id = turn['job']
                case.work = creation.created_job_of(held.job, case.job_id)['work_id']
                def provider(**operands):
                    invoke = original(**operands)
                    def run(argv, **options):
                        if argv[0] not in ('codex', 'claude') or '--version' in argv:
                            return invoke(argv, **options)
                        channel.send(dict(event='entered', attempt=turn['attempt'], provider=argv[0]))
                        if not channel.poll(30) or channel.recv() != 'progress':
                            raise AssertionError('provider progress gate not released')
                        Path(options['cwd'], 'in-flight-progress.txt').write_text(turn['attempt'] + '\n')
                        channel.send(dict(event='progress', attempt=turn['attempt']))
                        if not channel.poll(30) or channel.recv() != 'release':
                            raise AssertionError('provider return gate not released')
                        result = invoke(argv, **options)
                        channel.send(dict(event='returned', attempt=turn['attempt']))
                        return result
                    return run
                case.provider = provider
                code = case.turn(held.control, turn['role'], turn['attempt'], turn['roots'], edits=EDITS)
                channel.send(dict(event='finished', attempt=turn['attempt'], code=code))
            except BaseException:
                import traceback
                channel.send(dict(event='error', detail=traceback.format_exc()))
                raise
            finally:
                channel.close()

        def start(turn):
            parent, worker = context.Pipe()
            process = context.Process(target=child, args=(turn, worker))
            process.start()
            worker.close()
            connections.append(parent)
            processes.append(process)
            return parent, process

        def receive(channel, event, turn):
            self.assertTrue(channel.poll(30), 'bounded wait for ' + event)
            message = channel.recv()
            trace.append(message)
            self.assertEqual(message['event'], event, message)
            self.assertEqual(message['attempt'], turn['attempt'])
            return message

        def progress(channel, turn):
            channel.send('progress')
            receive(channel, 'progress', turn)
            self.assertEqual(Path(turn['roots']['workspace'], 'in-flight-progress.txt').read_text(), turn['attempt'] + '\n')

        def finish(channel, process, turn):
            channel.send('release')
            receive(channel, 'returned', turn)
            self.assertEqual(receive(channel, 'finished', turn)['code'], 0)
            process.join(10)
            self.assertEqual(process.exitcode, 0)

        try:
            first, first_process = start(turns[0])
            receive(first, 'entered', turns[0])
            if serial:
                progress(first, turns[0])
                finish(first, first_process, turns[0])
            second, second_process = start(turns[1])
            receive(second, 'entered', turns[1])
            if not serial:
                progress(first, turns[0])
            progress(second, turns[1])
            if not serial:
                finish(first, first_process, turns[0])
            finish(second, second_process, turns[1])
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                process.join(5)
                if process.is_alive():
                    process.kill()
                    process.join(5)
                self.assertFalse(process.is_alive(), 'worker cleanup did not finish')
            for channel in connections:
                channel.close()

        active, overlapping_progress = set(), set()
        for event in trace:
            if event['event'] == 'entered':
                active.add(event['attempt'])
            elif event['event'] == 'returned':
                active.remove(event['attempt'])
            elif event['event'] == 'progress' and len(active) == 2:
                overlapping_progress.add(event['attempt'])
        self.assertEqual(overlapping_progress, set() if serial else {t['attempt'] for t in turns})
        self.assertFalse(active)
        print('NINE_WORKER_IN_FLIGHT ' + json.dumps(dict(simulated=True, subscription=subscription, serial=serial,
              turns=[dict(t, roots=dict(t['roots'])) for t in turns], events=trace, overlapping_progress=sorted(overlapping_progress)), sort_keys=True))

    def test_default_concurrent(self):
        self.exercise('codex-default', False)

    def test_pushcoin_concurrent(self):
        self.exercise('codex-pushcoin', False)

    def test_claude_concurrent(self):
        self.exercise('claude', False)

    def test_default_serial_control(self):
        self.exercise('codex-default', True)

    def test_pushcoin_serial_control(self):
        self.exercise('codex-pushcoin', True)

    def test_claude_serial_control(self):
        self.exercise('claude', True)
