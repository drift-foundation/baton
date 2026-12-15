"""Joined owner proof; engine/provider/Git/privileged host are explicit fakes.

No successful Job, attempt, result, cleanup, or enforcement receipt is fabricated.
The provider writes real task-dependent source; the real adapter verifies it.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from tools import next_run_managed as managed
from . import test_next_run_managed as fixture_module


class JoinedFlow(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ManagedAllocation()
        original = fixture_module.FixtureHost.account
        install = managed.install
        def account(host, name):
            result = original(host, name)
            result['gid'] = os.getgid()  # Simulate setgid without host group changes.
            return result
        def capacity(inputs, **kw):
            return install(dict(inputs, capacity=4), **kw)
        from tests.manager import disk_roots
        disk = disk_roots.disk_backed_root()
        temporary = fixture_module.fixture_module.tempfile.TemporaryDirectory
        with patch.object(fixture_module.fixture_module.tempfile, 'TemporaryDirectory', lambda **kw: temporary(dir=disk, **kw)), patch.object(fixture_module.FixtureHost, 'account', account), patch.object(managed, 'install', capacity):
            self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.host = self.fixture.host
        self.broker = self.fixture.broker
        self.trace = self.fixture.root / 'flow-trace.jsonl'
        self.results = []
        self.host.dispatch = self.dispatch
        self.host.recovery_evidence = self.recovery
        self.fail_start = False
        self.deny_line = False
        self.exit_delay = None

    def request(self, **data):
        return managed.execute_request(self.broker, managed.read_request(io.BytesIO(json.dumps(data).encode())))

    def invoke(self, record, packet, root, args):
        helper = Path(__file__).with_name('next_run_flow_fixture.py')
        environment = managed.dispatch_environment(record, packet, root)
        # This unprivileged host simulation remains inside the containing
        # verifier's mount namespace. Carry its narrow kernel-table locator;
        # the production privileged dispatch environment stays closed.
        if 'BATON_VERIFICATION_MOUNTINFO' in os.environ:
            environment['BATON_VERIFICATION_MOUNTINFO'] = os.environ['BATON_VERIFICATION_MOUNTINFO']
        # 03Q: likewise carry the narrow process accounting reader, so launch
        # accounting inside this confined simulation stays answerable where
        # /proc is denied. Runs that can read /proc read it directly.
        if 'BATON_PROCESS_ACCOUNTING' in os.environ:
            environment['BATON_PROCESS_ACCOUNTING'] = os.environ['BATON_PROCESS_ACCOUNTING']
        result = subprocess.run([sys.executable, '-I', '-B', str(helper), str(root / 'code'), str(Path(__file__).resolve().parents[2]), str(self.trace), *args], env=environment, cwd=root / 'code', capture_output=True, text=True, timeout=180, umask=0o077)
        # Model uid attribution for files created by this simulated dropped-uid
        # child. Modes remain the real modes created under the production umask.
        for path in Path(record['storage']).rglob('*'):
            self.host.owners.setdefault(str(path), record['uid'])
        return result

    def recovery(self, record, packet, root):
        result = self.invoke(record, packet, root, ['--fixture-recover', str(root / 'runs' / record['run_id'] / 'PACKET.json')])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.recovery_receipt = json.loads(result.stdout)
        return self.recovery_receipt

    def dispatch(self, record, packet, root):
        args = ['--packet', str(root / 'runs' / record['run_id'] / 'PACKET.json')]
        if self.fail_start: args.append('--fixture-fail-start')
        if self.deny_line: args.append('--fixture-deny-line')
        if self.exit_delay is not None: args.append(f'--fixture-exit-delay={self.exit_delay}')
        result = self.invoke(record, packet, root, args)
        logs = {p.name: p.read_text() for p in (Path(record['storage']) / 'packet').glob('*') if p.is_file()}
        from baton_v12.worker_manager import ControlStore, attempts
        outcome = json.loads(logs.get('outcome.json', '{}'))
        inventory = None  # No owner store yet is not a fabricated empty receipt.
        preparation_failures = {}
        if Path(packet['deployment']['control_store']).exists():
            with ControlStore.open_readonly(packet['deployment']['control_store'], incarnation='flow-evidence', clock=managed.enforcement.utc) as control:
                inventory = attempts.runtime_recovery_inventory(control)
                preparation_failures = {item['attempt_id']: dict(preparation=attempts.attempt_preparation_failure_of(control, item['attempt_id']), start=attempts.attempt_start_failure_of(control, item['attempt_id'])) for item in inventory}
        sources = {c['attempt_id']: (Path(c['attribution']['line_path'])/'subject.py').read_text() for c in outcome.get('workload', {}).get('candidates', []) if c.get('attribution')}
        self.results.append(dict(run_id=record['run_id'], returncode=result.returncode, stdout=result.stdout, stderr=result.stderr, logs=logs, trace=self.trace.read_text() if self.trace.exists() else '', packet=packet, inventory=inventory, outcome=outcome, sources=sources, preparation_failures=preparation_failures))
        return result.returncode

    def task(self, name):
        task = self.fixture.fixture.task(name)
        # These are ceilings, not sleeps. Leave room for descheduling during
        # real store/adapter work; normal completion still exits immediately.
        task['limits'] = dict(provider=30, verification=10, total=120, cleanup=12)
        return task

    def only(self, collection, what):
        """The one member of a collection, proved to have exactly one.

        W339626 R1: a walk over a collection that turned out to be empty is
        the shape that let an earlier revision of the refusal case pass while
        asserting nothing. This fails on an absent, empty or longer collection
        instead, and returns the member so the caller correlates against it.
        """
        self.assertIsNotNone(collection, what)
        self.assertEqual(len(collection), 1, f'{what}: {collection!r}')
        return collection[0] if isinstance(collection, list) else \
            sorted(collection)[0]

    def start(self, name):
        with patch.object(managed.baseline, 'verify_worker_image'):
            return self.request(action='start', run=name)

    def completed(self, name, received, task_name=None):
        task_name = name if task_name is None else task_name
        self.assertEqual(self.start(name), 0, json.dumps(self.results, indent=2))
        result = self.results[-1]
        outcome = result['outcome']
        from baton_v12.job_manager import JobStore, request_acceptance
        from baton_v12.authority import Authority
        packet = result['packet']
        admission = packet['submission']['admission']
        self.assertTrue(os.access(Path(admission['root']) / 'distro/baton-v12-stack', os.X_OK))
        with JobStore.open_readonly(packet['deployment']['job_store'], authority_uuid=packet['deployment']['authority_uuid'], incarnation='admission-evidence', clock=managed.enforcement.utc) as store:
            bound = request_acceptance.document_binding(store, name + '-submission')
            self.assertEqual(bound['request_id'], admission['request_id'])
            self.assertEqual(bound['acceptance']['project_uuid'], admission['project_uuid'])
            self.assertEqual(bound['acceptance']['source_commit'], admission['source_commit'])
        with Authority.open_readonly(packet['deployment']['authority_store']) as authority:
            self.assertEqual(authority.work_project(bound['binding']['work_id']), bound['binding'])
        self.assertEqual(outcome['state'], 'settled')
        self.assertEqual(outcome['stage_states'], {'implementation': 'completed'})
        self.assertEqual(outcome['held_because'], [])
        self.assertEqual(outcome['outstanding_cleanup'], [])
        outer = json.loads(result['stdout'])
        self.assertEqual(outer['state'], 'completed')
        self.assertEqual(outer['child_status'], 0)
        self.assertEqual(len(outcome['admitted_attempts']), 1)
        self.assertEqual(len(outcome['workload']['candidates']), 1)
        candidate = outcome['workload']['candidates'][0]
        self.assertEqual(candidate['state'], 'valid')
        self.assertEqual(candidate['verification'], 'passed')
        self.assertEqual(candidate['acceptance'], 'unobserved')  # Independent review remains separate.
        self.assertEqual(result['sources'][candidate['attempt_id']], 'print(' + repr('implemented ' + task_name) + ')\n')
        for item in result['inventory']:
            self.assertTrue(item['token']['returned'])
            self.assertEqual(item['runtime']['execution_runtime'], 'destroyed')
        starts = [json.loads(line)['value'] for line in result['trace'].splitlines() if json.loads(line)['kind'] == 'substantive-work' and json.loads(line)['value']['task'] == task_name]
        self.assertEqual(len(starts), 1)
        elapsed = starts[0]['monotonic'] - received
        self.assertGreater(elapsed, 0)
        self.assertLessEqual(elapsed, 60)
        result['input_receipt_monotonic'] = received
        result['receipt_including_assembly_to_work_seconds'] = elapsed

    def test_two_tasks_and_failed_start_recovery_after_one_installation(self):
        installation = (self.fixture.install / 'installation.json').read_bytes()
        code = {str(p.relative_to(self.fixture.install)): p.read_bytes() for p in (self.fixture.install/'code').rglob('*') if p.is_file()}
        receipts = []
        for name in ('first', 'second'):
            received = time.monotonic()  # Before task input assembly and preparation.
            receipt = self.request(action='prepare', task=self.task(name))
            receipts.append(receipt)
            self.completed(name, received)
        received = time.monotonic()  # Includes failed attempt plus recovery assembly.
        failed = self.request(action='prepare', task=self.task('failed'))
        self.fail_start = True
        self.assertNotEqual(self.start('failed'), 0)
        self.fail_start = False
        self.assertEqual(self.results[-1]['inventory'], [])  # Installed store, no runtime admission.
        state = self.fixture.install/'state'
        preserved = {p.name: p.read_bytes() for p in state.glob('failed.*')}
        with self.assertRaises(managed.nr.Refusal): self.start('failed')
        recovery_task = self.task('recovered')
        recovered = self.request(action='recover', run='failed', task=recovery_task)
        self.assertEqual(self.request(action='recover', run='failed', task=recovery_task), recovered)
        self.assertEqual(self.recovery_receipt['state'], 'ceased')
        self.assertEqual(self.recovery_receipt['attempts'], [])
        for name, data in preserved.items(): self.assertEqual((state/name).read_bytes(), data)
        self.assertEqual(recovered['recovery_from'], 'failed')
        self.completed('recovered', received)
        receipts.extend([failed, recovered])
        self.assertEqual(len({r['uid'] for r in receipts}), 4)
        self.assertEqual(len({r['authority_uuid'] for r in receipts}), 4)
        self.assertEqual(len(self.host.accounts), 4)
        self.assertEqual(len(self.host.admissions), 1)
        self.assertEqual((self.fixture.install/'installation.json').read_bytes(), installation)
        for path, data in code.items(): self.assertEqual((self.fixture.install/path).read_bytes(), data)
        target = os.environ.get('BATON_NEXT_RUN_FLOW_EVIDENCE')
        if target:
            with open(target, 'x') as out:
                json.dump(dict(kind='deterministic joined owner proof', simulated=['host privileges and process uid exclusion', 'engine', 'provider', 'Git command backend'], installed_once=True, receipts=receipts, recovery=self.recovery_receipt, runs=self.results), out, indent=2)
                out.write('\n')

    def exit_delayed_start(self, seconds):
        """One prepared task whose controller child lingers `seconds` in its exit.

        The product's own ordering, from the second owner full run of W384870
        (evidence/final-suite-20261118-r2/failed-scenario.json): the manager
        publishes its final enforcement snapshot, the controller's next poll
        sees `stopping`/`finished`, requests shutdown and SIGTERMs the manager's
        process group; the manager is still exiting. The delay and simulated callable-handler teardown make that
        interleaving certain instead of load-dependent. Returns the run's
        result row, the controller's parsed report, the stop request the
        controller wrote (`.shutdown.json`, absent when no stop was requested)
        and the trace record the manager wrote on entering its delayed exit.
        """
        received = time.monotonic()
        self.request(action='prepare', task=self.task('first'))
        self.exit_delay = seconds
        code = self.start('first')
        result = self.results[-1]
        outer = json.loads(result['stdout'])
        requests = [json.loads(v) for k, v in result['logs'].items() if k.endswith('.shutdown.json')]
        lingers = [json.loads(line)['value'] for line in result['trace'].splitlines() if json.loads(line)['kind'] == 'manager-exit-delay']
        return received, code, result, outer, requests, lingers

    def test_a_late_controller_stop_during_the_managers_exit_keeps_its_completed_status(self):
        """The exact second-full-run failure, made deterministic.

        The controller's SIGTERM must land AFTER the manager entered its
        exit (both events use the same host monotonic clock), and the manager must
        still meet it with an ignored OS disposition, never SIG_DFL. Before
        the correction the manager died -15 there and the completed run was
        held; its inner outcome was already settled.
        """
        received, code, result, outer, requests, lingers = self.exit_delayed_start(1.5)
        request = self.only(requests, 'the controller requested shutdown of the exiting manager')
        linger = self.only(lingers, 'the manager entered its delayed exit')
        self.assertEqual(request['run_id'], 'first')
        signals = [json.loads(line)['value'] for line in result['trace'].splitlines() if json.loads(line)['kind'] == 'controller-term']
        sent = self.only(signals, 'one real controller SIGTERM')
        self.assertLessEqual(linger['monotonic'], sent['monotonic'], (linger, sent))
        self.assertLess(sent['monotonic'], request['deadline'], (sent, request))
        self.assertEqual(linger['sigterm'], 'SIG_IGN', linger)  # survives interpreter signal-module teardown
        self.assertEqual(outer['operator_signals'], [])
        self.assertEqual((code, outer['child_status'], outer['state']), (0, 0, 'completed'), json.dumps(dict(linger=linger, request=request, outer=outer), indent=2))
        self.assertEqual(result['outcome']['state'], 'settled')
        self.assertEqual(result['outcome']['stage_states'], {'implementation': 'completed'})
        self.assertGreaterEqual(outer['elapsed_seconds'], 1.5)

    def test_a_manager_that_never_leaves_after_its_final_publication_is_killed_at_the_deadline_and_held(self):
        """The kept disposition cannot make a manager immortal.

        A manager that lingers past the controller's shortened deadline is
        SIGKILLed there (-9, never the absorbed -15), reported exited and held
        within the packet's total bound, and its settled inner outcome does not
        make the controller's report a success.
        """
        received, code, result, outer, requests, lingers = self.exit_delayed_start(60)
        request = self.only(requests, 'the controller requested shutdown of the lingering manager')
        self.only(lingers, 'the manager entered its delayed exit')
        self.assertNotEqual(code, 0)
        self.assertEqual(outer['state'], 'held')
        self.assertTrue(outer['child_exited'])
        self.assertEqual(outer['child_status'], -9, json.dumps(outer, indent=2))
        self.assertEqual(outer['operator_signals'], [])
        kills = [json.loads(line)['value'] for line in result['trace'].splitlines() if json.loads(line)['kind'] == 'controller-kill']
        killed = self.only(kills, 'one real controller SIGKILL')
        # The requested shutdown deadline is the kill boundary; the remaining
        # cleanup tail is reserved for reap/accounting, not another work turn.
        self.assertGreaterEqual(killed['monotonic'], request['deadline'])
        self.assertLess(killed['monotonic'], outer['shutdown_deadline'])
        self.assertLessEqual(outer['elapsed_seconds'], result['packet']['bounds']['total_seconds'])
        self.assertEqual(result['outcome']['state'], 'settled')
        self.assertEqual(result['outcome']['stage_states'], {'implementation': 'completed'})

    def test_a_pre_runtime_source_refusal_is_accounted_and_not_cleaned(self):
        """W339626: the live C failure's own shape, through real accounting.

        Run w339626-live-345599 refused BEFORE any runtime with
        `ProfileRefusal: Git line materialization failed: fatal: could not open
        '/dev/null' for reading and writing: Permission denied` -- 125
        characters, recorded in operator-error-347682/diagnostic.json. The
        denial is injected at the Git boundary and answered by the REAL product
        profile code and the REAL owner accounting; neither the refusal nor the
        accounting is stubbed.

        The assertions are the states that run actually recorded, read from
        operator-diagnostics-347468/reports.json: runtime `not-started`,
        cancellation requested with `state` None, `cleanup` None with the
        attempt still in `outstanding_cleanup`, `retry` False, and a held
        outcome carrying the actionable cause. Cleanup must NOT read as
        complete and cessation must NOT be claimed.

        W339626 R1, review-2026-10-21T16-30-13Z.md: an earlier revision of this
        case asserted `workload.candidates == []`, and THAT WAS WRONG about the
        product and about the production record. `authoring_baseline` emits ONE
        entry per implementation attempt even when the turn froze nothing, so
        the real report carries an attempt-correlated entry with `state`
        "absent" and every result field null. The assertion below is that
        entry, not its absence -- a no-result accounting is what this path must
        produce, and an empty list would mean the attempt went unaccounted.
        The collections are also asserted NONEMPTY first, because the loops
        underneath them would otherwise pass on nothing at all.
        """
        self.request(action='prepare', task=self.task('denied'))
        self.deny_line = True
        try:
            self.assertNotEqual(self.start('denied'), 0)
        finally:
            self.deny_line = False
        result = self.results[-1]
        outcome = result['outcome']

        # 1. THE ORIGINAL ACTIONABLE CAUSE SURVIVES, in the owner's own report.
        failure = outcome.get('serving_failure') or ''
        self.assertIn('Permission denied', failure)
        self.assertIn('could not open', failure)
        self.assertNotEqual(outcome.get('state'), 'settled')
        self.assertNotEqual(outcome.get('stage_states'),
                            {'implementation': 'completed'})
        self.assertTrue(outcome.get('held_because'))

        # 1a. THE REFUSAL IS THE PRODUCTION FIELD, not merely a denial.
        #     operator-error-347682/diagnostic.json recorded
        #     original_characters 125 for this exact composed sentence.
        self.assertEqual(
            failure,
            "ProfileRefusal: Git line materialization failed: fatal: could "
            "not open '/dev/null' for reading and writing: Permission denied")
        self.assertEqual(len(failure), 125)

        # 1b. R1: THE ATTEMPT IS ACCOUNTED FOR WITH NO RESULT, not omitted.
        attempt = self.only(outcome.get('admitted_attempts'),
                            'exactly one attempt was admitted')
        candidates = outcome.get('workload', {}).get('candidates')
        entry = self.only(candidates, 'one candidate entry per attempt')
        self.assertEqual(entry.get('attempt_id'), attempt)
        self.assertEqual(entry.get('state'), 'absent')
        for empty in ('base', 'head', 'content_digest', 'locator',
                      'disposition', 'transport', 'bytes', 'generation',
                      'assignment', 'attribution'):
            self.assertIsNone(entry.get(empty),
                              f'a turn that froze nothing has no {empty}')
        self.assertNotEqual(entry.get('verification'), 'passed')

        # 2. CLEANUP IS NOT REPORTED COMPLETE and cessation is not claimed.
        #    R1: each collection is proved NONEMPTY and attempt-correlated
        #    before it is walked, so no loop below can pass vacuously.
        self.assertEqual(outcome.get('outstanding_cleanup'), [attempt],
                         'a pre-runtime refusal must leave cleanup outstanding')
        cleanup = outcome.get('cleanup') or {}
        self.assertEqual(sorted(cleanup), [attempt])
        for held in cleanup.values():
            self.assertIsNone(held.get('cleanup'),
                              'no committed cleanup may be claimed')
        cancellation = outcome.get('cancellation') or {}
        self.assertEqual(sorted(cancellation), [attempt])
        for held in cancellation.values():
            self.assertIs(held.get('requested'), True)
            self.assertEqual(held.get('execution_runtime'), 'not-started')
            self.assertIsNone(held.get('state'),
                              'an unobserved runtime state is not absence')

        # 3. CONSUMPTION AND NO-RETRY ARE PRESERVED.
        self.assertIs(outcome.get('retry'), False)
        with self.assertRaises(managed.nr.Refusal):
            self.start('denied')

        # 4. No fabricated runtime receipt for a runtime that never started.
        for item in result['inventory'] or []:
            self.assertIsNone(item['runtime'].get('runtime_id'))

        # 5. THE LANE STILL WORKS AFTERWARDS, through a REAL completed run. A
        #    consumed failure must not poison the installation; that is what
        #    makes this a bounded failure path rather than a dead one.
        #
        #    The follow-on uses the task name `first` deliberately. The
        #    fixture's simulated provider recognises only the instructions it
        #    models and RAISES on anything else -- which is a real guard that
        #    the instruction reached the provider, not an accident. An earlier
        #    revision of this step named the task `after`, so the worker raised
        #    `task instruction did not reach provider`, the turn froze no
        #    result, and the follow-on could never have passed. Measured, then
        #    corrected by using a modelled instruction rather than by weakening
        #    the guard.
        received = time.monotonic()
        self.request(action='prepare', task=self.task('first'))
        self.completed('first', received)

    def test_initial_partial_preparation_continues_to_real_work(self):
        received = time.monotonic()
        task = self.task('first')
        original = managed.bindings._write
        def interrupted(*args, **kw):
            original(*args, **kw)
            raise OSError('simulated packet publication interruption')
        with patch.object(managed.bindings, '_write', interrupted):
            with self.assertRaises(OSError): self.request(action='prepare', task=task)
        receipt = self.request(action='prepare', task=task)
        self.assertEqual(receipt['continuation_of'], 'first')
        self.assertIsNone(receipt['recovery_from'])
        self.assertNotEqual(receipt['run_id'], 'first')
        self.assertEqual(self.request(action='prepare', task=task), receipt)
        self.completed(receipt['run_id'], received, task_name='first')
        with self.assertRaises(managed.nr.Refusal): self.start('first')
        self.assertEqual(len(self.host.admissions), 1)
        target = os.environ.get('BATON_NEXT_RUN_FLOW_EVIDENCE')
        if target:
            with open(target + '.initial.json', 'x') as out:
                json.dump(dict(receipt=receipt, runs=self.results), out, indent=2)
                out.write('\n')
