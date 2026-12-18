"""Deterministic external boundaries for the real installed controller process.

Never invokes Docker, Git, a provider, sudo, or account management. Unexpected
external requests fail, rather than delegating them to the host.
"""
import json
import os
from pathlib import Path
import sys
import shutil
import threading
import subprocess
import hashlib
import signal
import atexit
import time


def main():
    code, tests_root, trace, *args = sys.argv[1:]
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(Path(code) / 'src'), code, tests_root]
    from tools import authoring_enforcement as enforcement, authoring_baseline as baseline, single_worker, stage_execution
    from tests.tools.test_single_worker import Engine
    engine = Engine()
    original = engine.__call__
    def record(kind, value):
        with open(trace, 'a') as out:
            out.write(json.dumps({'kind': kind, 'value': value}) + '\n')
    def external(argv, *, seconds=None):
        record('engine', list(argv))
        if argv[1] == 'stop': engine.running = False
        if argv[1] == 'rm': engine.runtime_id = None
        if argv[1] == 'inspect' and engine.runtime_id is None:
            return engine.answer(status=1, stderr='Error response from daemon: No such container: ' + argv[-1])
        return original(argv, seconds=seconds)
    origins = {}
    heads = {}
    blobs = {}
    fetched = {}
    pins = {}
    def git(argv, **kwargs):
        from tests.host_git_support import words  # 07C: a host_git Command's words, simulated here
        argv = list(words(argv))
        record('simulated-git', list(argv))
        if 'clone' in argv:
            # W339626: THE PRE-RUNTIME SOURCE-LINE REFUSAL, injected at the
            # boundary and answered by the REAL product profile code. The live
            # run w339626-live-345599 died here with a permission denial on the
            # null device the Git launcher opens, so the denial is reproduced
            # as the backend's own answer rather than by stubbing the refusal.
            if deny_line:
                record('simulated-git-line-denied', argv[-2:])
                return dict(returncode=128, stdout='',
                            stderr="fatal: could not open '/dev/null' for "
                                   'reading and writing: Permission denied')
            source, destination = argv[-2:]
            shutil.copytree(source, destination)
            (Path(destination) / '.git/info').mkdir(parents=True)
            origins[destination] = source
            heads[destination] = 'a'*40
            blobs[destination] = (Path(destination) / 'subject.py').read_bytes()
            return dict(returncode=0, stdout='', stderr='')
        repository = argv[argv.index('-C')+1]
        args = argv[argv.index('-C')+2:]
        settings = {}
        while args and args[0] == '-c':
            name, value = args[1].split('=', 1)
            settings[name] = value
            args = args[2:]
        command = args[0]
        # 06O: Baton fills a line workspace from its own line repository
        # (init, fetch, checkout --detach). Simulated as a copy of that
        # repository's files and simulated head.
        if command == 'init':
            (Path(repository) / '.git/info').mkdir(parents=True, exist_ok=True)
            return dict(returncode=0, stdout='', stderr='')
        if command == 'fetch' and '--no-write-fetch-head' in args:
            fetched[repository] = args[-2]
            return dict(returncode=0, stdout='', stderr='')
        if command == 'checkout' and repository in fetched:
            source = fetched.pop(repository)
            for entry in Path(source).iterdir():
                if entry.name != '.git':
                    (shutil.copytree if entry.is_dir() else shutil.copy2)(entry, Path(repository) / entry.name)
            heads[repository] = heads.get(source, 'a'*40)
            blobs[repository] = (Path(repository) / 'subject.py').read_bytes()
            return dict(returncode=0, stdout='', stderr='')
        current = (Path(repository) / 'subject.py').read_bytes()
        head = heads.get(repository, 'a'*40)
        output = ''
        if command == 'rev-parse' and args[-1].startswith('refs/baton/turns/'):
            # 06O rule C: a turn's pinned head, kept by `update-ref` below.
            pinned = pins.get((repository, args[-1].split('^')[0]))
            return dict(returncode=0 if pinned else 1, stdout=(pinned + '\n') if pinned else '', stderr='')
        if command == 'update-ref' and args[1].startswith('refs/baton/turns/'):
            pins[(repository, args[1])] = args[2]
            return dict(returncode=0, stdout='', stderr='')
        if command == 'rev-parse':
            expression = args[-1]
            output = ('c'*40 if expression.endswith('^{tree}') else 'a'*40 if expression == 'HEAD^' else head) + '\n'
        elif command == 'remote' and args[1:] == ['get-url', 'origin']:
            output = origins[repository] + '\n'
        elif command == 'status':
            output = '' if current == blobs.get(repository, current) else ' M subject.py\0'
        elif command == 'ls-files':
            output = '' if '--' in args else 'subject.py\0'
        elif command == 'commit':
            heads[repository] = hashlib.sha1(current).hexdigest()
            blobs[repository] = current
            identity = settings['user.name'] + ' <' + settings['user.email'] + '>'
            (Path(repository)/'.git/fixture-commit.json').write_text(json.dumps(dict(head=heads[repository], parent=head, identity=identity)))
        elif command in ('checkout', 'add', 'merge-base', 'update-ref'): pass
        elif command == 'diff':
            if '--quiet' in args:
                changed = current != blobs.get(repository, current) or ('a' * 40 in args and head != 'a' * 40)
                return dict(returncode=int(changed), stdout='', stderr='')
            output = ('M\0subject.py\0' if '--name-status' in args else 'subject.py\0' if '--name-only' in args else 'simulated patch for subject.py\n') if head != 'a'*40 or current != blobs.get(repository, current) else ''
        elif command == 'check-attr': output = 'subject.py\0filter\0unspecified\0'
        elif command == 'ls-tree': output = '100644 blob ' + hashlib.sha1(current).hexdigest() + '\tsubject.py\0'
        elif command == 'cat-file':
            output = hashlib.sha1(current).hexdigest().encode() + b' blob ' + str(len(current)).encode() + b'\0' + current + b'\0'
        elif command == 'bundle':
            Path(args[-2]).write_bytes(b'simulated object transport; not a Git bundle')
        else: raise RuntimeError('unmodelled Git boundary: ' + repr(args))
        return dict(returncode=0, stdout=output, stderr='')
    fail_start = '--fixture-fail-start' in args
    if fail_start: args.remove('--fixture-fail-start')
    # W339626: THE FLAG HAS TO REACH THE PROCESS THAT ACTUALLY MATERIALIZES.
    # `main` strips it before calling the controller, and the source line is
    # composed in the WATCHDOG'S CHILD rather than here -- so without the
    # explicit propagation in `Process` below the child parses no flag,
    # `deny_line` is False there, and the clone succeeds. Measured before the
    # correction: the production clone argv appeared in the trace while
    # `simulated-git-line-denied` never did, and the run failed as "froze no
    # result at all" instead of as a pre-runtime source refusal.
    deny_line = '--fixture-deny-line' in args
    if deny_line: args.remove('--fixture-deny-line')
    # W384870 second full run: the controller SIGTERMs its manager's process
    # group on observing the manager's own final publication, while that
    # manager may still be exiting. The delay holds the WATCHDOG'S CHILD in
    # its exit (after `child_main` returned, inside interpreter finalization)
    # so the controller's late stop request lands every time, not only under
    # parallel load; the trace records the disposition SIGTERM meets there.
    exit_delay = next((a for a in args if a.startswith('--fixture-exit-delay=')), None)
    if exit_delay is not None:
        args.remove(exit_delay)
        exit_delay = float(exit_delay.partition('=')[2])
        if '--child-of' in args:
            def linger():
                # Model signal-module teardown after child_main has returned:
                # callable Python handlers become default dispositions, while
                # SIG_IGN remains an OS disposition. The real controller then
                # sends its late stop during this bounded exit delay.
                handler = signal.getsignal(signal.SIGTERM)
                if callable(handler):
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)
                handler = signal.getsignal(signal.SIGTERM)
                named = 'SIG_DFL' if handler is signal.SIG_DFL else 'SIG_IGN' if handler is signal.SIG_IGN else repr(handler)
                record('manager-exit-delay', dict(seconds=exit_delay, monotonic=time.monotonic(), sigterm=named))
                # Rendezvous with the real controller signal, rather than hoping
                # both processes are scheduled within a fixed 1.5-second race.
                until = time.monotonic() + 30
                while not Path(trace + '.term').exists():
                    if time.monotonic() >= until:
                        raise RuntimeError('controller never sent the selected late stop')
                    time.sleep(0.01)
                time.sleep(exit_delay)
            atexit.register(linger)
    worker_threads = []
    def run_worker():
        try:
            worker_root = Path(tests_root).parent / 'worker'
            sys.path[:0] = [str(worker_root), str(Path(code) / 'src/baton_v12')]
            import baton_worker, claude_agent
            mounts = {m['Destination']: m['Source'] for m in engine.mounts}
            record('worker-mounts', mounts)
            # Model all attempt-local mounts, including the response and inbox;
            # a fixture must never consume its native test runner's own Job.
            import worker_inbox
            worker_inbox.COMMAND_ROOT = mounts['/run/baton/exchange/command']
            worker_inbox.EVENT_ROOT = mounts['/run/baton/exchange/events']
            claude_agent.worker_response.ROOT = mounts['/baton/out']
            claude_agent.worker_response.PATH = str(Path(mounts['/baton/out']) / 'response.json')
            baton_worker.INPUT_ROOT = claude_agent.INPUT_ROOT = mounts['/input']
            baton_worker.OUTPUT_ROOT = claude_agent.OUTPUT_ROOT = mounts['/output']
            # 05J: the attempt's /scratch and verifier mounts, as composed.
            from tests.manager import worker_temp
            worker_temp.emulate_mounts(mounts)
            credential = Path(os.environ['HOME']) / 'worker-credential'
            credential.mkdir(exist_ok=True)
            (credential/'claude').write_text('fixture-only')
            claude_agent.CREDENTIAL_ROOT = str(credential)
            # 03Q: this simulated deployment states no verifier-layout
            # selection of its own; it must never read the CONTAINING live
            # deployment's /run/baton or /opt/baton documents, which confined
            # verification correctly denies.
            claude_agent.ClaudeAgent.LAYOUT_DOCUMENT = str(credential.parent / 'no-layout-selection')
            claude_agent.ClaudeAgent.LAYOUT_MARKER = str(credential.parent / 'no-layout-marker')
            def provider(argv, **options):
                if argv[0] == 'git':
                    result = git(argv, **options)
                    out = result['stdout']
                    if options.get('text', False) and isinstance(out, bytes): out = out.decode()
                    if not options.get('text', False) and isinstance(out, str): out = out.encode()
                    return subprocess.CompletedProcess(argv, result['returncode'], out, '' if options.get('text', False) else b'')
                if argv[0] == 'claude':
                    prompt = ' '.join(argv)
                    selected = next((name for name in ('first', 'second', 'recovered') if 'Change subject.py: ' + name in prompt), None)
                    if selected is None: raise RuntimeError('task instruction did not reach provider')
                    record('substantive-work', dict(monotonic=time.monotonic(), cwd=options['cwd'], task=selected))
                    (Path(options['cwd'])/'subject.py').write_text('print(' + repr('implemented ' + selected) + ')\n')
                    Path(claude_agent.worker_response.PATH).write_text(json.dumps(dict(schema=claude_agent.worker_response.SCHEMA, outcome='proposal', body={}, attachments=[])))
                    return subprocess.CompletedProcess(argv, 0, None, None)
                if argv != ['python3', 'subject.py']: raise RuntimeError('unexpected verification command')
                return subprocess.run(argv, **options)
            home = Path(os.environ['HOME']) / 'worker-home'; home.mkdir(exist_ok=True)
            # W384870 B3: the manager delivers a WIRE launch (baton.worker-launch/5:
            # schema, wire_profile, payload); read and unwrap it the way the real
            # worker entry does, rather than re-deriving the document shape here.
            place = mounts['/run/baton/launch.json']
            launch = baton_worker.launched(baton_worker.read_launch(place), place)
            record('worker-launch', {'schema': launch.get('schema'), 'members': sorted(launch)})
            agent = claude_agent.ClaudeAgent(run=provider, home=str(home))
            work = agent.work
            def observed_work(*args, **kwargs):
                try:
                    return work(*args, **kwargs)
                except BaseException:
                    import traceback
                    record('adapter-error', traceback.format_exc())
                    raise
            agent.work = observed_work
            answer = baton_worker.serve_exchange(agent, launch, launch['session'], mounts['/run/baton/exchange/command'], mounts['/run/baton/exchange/events'])
            record('worker-exit', answer)
            result = Path(claude_agent.OUTPUT_ROOT) / 'proposal/result.json'
            if result.is_file(): record('worker-result', json.loads(result.read_text()))
        except BaseException as error:
            import traceback
            record('worker-error', traceback.format_exc())
        finally:
            engine.running = False
    prior_external = external
    def external(argv, *, seconds=None):
        result = prior_external(argv, seconds=seconds)
        if argv[1] == 'start':
            thread = threading.Thread(target=run_worker, daemon=True)
            worker_threads.append(thread)
            thread.start()
        return result
    # The admission source probe uses the same simulated Git boundary as the
    # legacy line fixture. All validation of its returned facts remains real.
    real_run = subprocess.run
    def admission_git(argv, **kwargs):
        if argv[:1] == ['git'] and '--show-prefix' in argv:
            record('admission-source-root', argv)
            return subprocess.CompletedProcess(argv, 0, '', '')
        if argv[:1] == ['git'] and '--batch-check=%(objectname) %(objecttype)' in argv:
            record('admission-source-commit', argv)
            commit = kwargs['input'].strip()
            return subprocess.CompletedProcess(argv, 0, commit + (' commit\n' if commit == 'a' * 40 else ' missing\n'), '')
        if argv[:1] == ['git'] and argv[-2:] == ['--verify', 'HEAD^{commit}'] and '-C' in argv:
            # 06O rule D: `failure_analysis.baton_candidate` reads the head of
            # Baton's line repository; answered from the same simulated heads.
            repository = argv[argv.index('-C') + 1]
            record('simulated-git', list(argv))
            return subprocess.CompletedProcess(argv, 0, heads.get(repository, 'a' * 40) + '\n', '')
        return real_run(argv, **kwargs)
    subprocess.run = admission_git
    single_worker._engine_run = external
    stage_execution._git_run = git
    def git_read(repository, *args, **kwargs):
        record('simulated-git-read', list(args))
        commit = json.loads((Path(repository)/'.git/fixture-commit.json').read_text())
        if args[:2] == ('merge-base', '--is-ancestor'):
            if args[2:] != (commit['parent'], commit['head']): raise RuntimeError('unknown simulated ancestry')
            return ''
        if args[:2] != ('cat-file', 'commit'): raise RuntimeError('unmodelled Git read')
        if args[2] != commit['head']: raise RuntimeError('unknown simulated commit')
        return 'tree ' + 'c'*40 + '\nparent ' + commit['parent'] + '\nauthor ' + commit['identity'] + ' 0 +0000\ncommitter ' + commit['identity'] + ' 0 +0000\n\nfixture commit\n'
    baseline._git_read = git_read
    baseline._engine_inspect = lambda reference: {'Id': 'sha256:' + 'a'*64}
    original_process = enforcement.Process
    class Process(original_process):
        def __init__(self, argv, **kwargs):
            if fail_start: raise OSError('simulated controller child launch failure')
            # The fixture flag is RE-COMPOSED for the child, because `main`
            # consumed it out of this process's argv and the child is where the
            # product's own source line runs. It precedes `argv[3:]` so the
            # child still sees the controller's operands in the same order.
            carried = (['--fixture-deny-line'] if deny_line else []) + ([f'--fixture-exit-delay={exit_delay}'] if exit_delay is not None else [])
            super().__init__([argv[0], '-I', '-B', __file__, code, tests_root, trace, *carried, *argv[3:]], **kwargs)
        def terminate(self):
            if exit_delay is not None:
                # Select the post-finalization interleaving. Production still
                # owns the shutdown deadline and sends the actual OS signal.
                until = time.monotonic() + 10
                while not any(json.loads(line)['kind'] == 'manager-exit-delay' for line in Path(trace).read_text().splitlines()):
                    if time.monotonic() >= until:
                        raise RuntimeError('manager never entered its delayed exit')
                    time.sleep(0.01)
            record('controller-term', dict(monotonic=time.monotonic()))
            super().terminate()
            Path(trace + '.term').touch()

        def kill(self):
            record('controller-kill', dict(monotonic=time.monotonic()))
            super().kill()
    enforcement.Process = Process
    if args[0] == '--fixture-recover':
        from tools import next_run_recovery
        engine.runtime_id = None
        print(json.dumps(next_run_recovery.inspect(args[1])))
        return 0
    return enforcement.main(args)


if __name__ == '__main__':
    raise SystemExit(main())
