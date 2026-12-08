#!/bin/sh
# Static design audit only; no production carry operation or behavioral tests.
set -eu
design_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 -B - "$design_root" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys
import time

started = time.monotonic()
root = Path(sys.argv[1])
paths = [root / 'docs/WORK-CARRY.md', root / 'docs/DESIGN.md',
         root / 'python/TESTING.md', root / 'python/verify-work-carry-design.sh']
checks = []
sources = {}


def check(name, condition):
    checks.append({'id': name, 'outcome': 'passed' if condition else 'failed'})


try:
    for path in paths:
        sources[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    document = paths[0].read_text(encoding='utf-8')
    normative = paths[1].read_text(encoding='utf-8')
    check('proposal-not-implementation', 'Status: design proposal for independent review' in document
          and 'Implementation is\nnot selected' in document)
    check('nine-requirement-rows', all(len(re.findall(r'^\| CARRY-' + str(i) + r' \|', document, re.M)) == 1 for i in range(1, 10)))
    check('owner-amendment-present', 'CARRY-3 extension and CARRY-8 disposition (owner ruling 2026-12-06)' in normative)
    check('proposals-not-normative-rewrite', 'no separate normative paragraphs for CARRY-5' in document
          and 'proposals for those design slots' in document)
    # 2026-12-08 correction ruling: the barrier, dismissal mechanics, child and
    # dependent semantics and the ancestry correction must be stated.
    check('admission-takeover-barrier', 'Takeover must be provable at successor admission '
          'while the Scheduler is stopped and no worker is assigned.' in document)
    check('takeover-proof-without-runtime', 'verified by the\npreparation/custody owner without a runtime' in document
          and 'the intended worker\n  account' in document)
    check('dismissed-non-satisfying', '**non-satisfying**: it produces no DONE receipt' in document)
    check('authority-schema-step', 'one Authority\nschema step, 9 to 10' in document
          and '`work_carry`' in document)
    check('carry-fence-excludes-closure', 'refuses\n  every competing terminalization of the predecessor' in document
          and 'fence identity and takeover digest' in document)
    check('exact-assignment-check', "exact-assignment rule" in document
          and 'exact fenced identity' in document)
    check('dispatch-not-gated-on-dismissal', '### Dispatch is not gated on dismissal' in document
          and 'Carry adds no post-reservation control' in document
          and 'Dismissal follows takeover independently and safely replays' in document)
    check('owner-recovery-specified', '`dismissal-held`' in document
          and 'carry-reconciliation receipt' in document)
    check('no-current-child-precondition', 'v12 Authority records no parent/child Work relation.' in document
          and 'never block\ndismissal' in document)
    check('ancestry-claim-corrected', 'can neither prove nor refute ancestry' in document)
    headings = re.findall(r'^## (\d+)\. ', document, re.M)
    check('complete-section-sequence', headings == [str(i) for i in range(1, 12)])
    links = re.findall(r'\]\(([^)]+)\)', document)
    check('local-document-links', bool(links) and all((paths[0].parent / link).is_file() for link in links))
    check('verification-honesty', 'proposed behavioral regressions' in document
          and 'affected logical test\ngroups in this design delivery: none' in document
          and 'independent substantive design review remains required' in document)
    blocks = re.findall(r'```json carry-design-examples\n(.*?)\n```', document, re.S)
    check('one-example-block', len(blocks) == 1)
    examples = json.loads(blocks[0]) if len(blocks) == 1 else []
    required = {'checkpoint-clean', '00T-unsealed-clean', '00T-unsealed-conflict',
                'upstream-already-present', 'unsettled-attempt', 'delivery-failure',
                'prerequisite-blocked', 'interrupted-dismissal',
                '00W-drain-interrupted-dismissal', 'dismissal-held-pre-fence-terminal',
                'completed-replay'}
    ids = [example['id'] for example in examples]
    check('example-coverage', set(ids) == required and len(ids) == len(set(ids)))
    order = ['selected', 'retained', 'reserved', 'admitted', 'available', 'takeover', 'dismissed', 'complete']
    events = {'held', 'drain-open', 'drain-resumed', 'dispatched'}
    for example in examples:
        trace = example['trace']
        check(example['id'] + ':shape', set(example) <= {'id', 'kind', 'port', 'review', 'trace', 'next'}
              and example['kind'] in {'checkpoint', 'settled-unsealed', 'unsettled'}
              and example['port'] in {'clean', 'conflicted', 'already-present', 'unknown'}
              and all(state in events or state in order for state in trace))
        check(example['id'] + ':unreviewed', example['review'] == 'unreviewed')
        stages = [state for state in trace if state in order]
        if stages == order + ['complete']:
            stages = order  # Committed replay has no new transition/effect.
        check(example['id'] + ':ordering', bool(stages) and stages == order[:len(stages)])
        check(example['id'] + ':hold-action', trace[-1] != 'held' or bool(example.get('next')))
        check(example['id'] + ':dismissal-barrier', 'dismissed' not in trace or all(
            state in trace[:trace.index('dismissed')] for state in ('admitted', 'available', 'takeover')))
        check(example['id'] + ':settlement-barrier', example['kind'] != 'unsettled' or trace == ['selected', 'held'])
        # Dispatch is the single first reservation, only after durable takeover,
        # and an open 00W drain epoch holds it.
        check(example['id'] + ':single-dispatch', trace.count('dispatched') <= 1)
        check(example['id'] + ':dispatch-after-takeover', 'dispatched' not in trace
              or 'takeover' in trace[:trace.index('dispatched')])
        check(example['id'] + ':drain-holds-dispatch', all(
            'drain-open' not in trace[:at] or 'drain-resumed' in trace[trace[:at].index('drain-open'):at]
            for at, state in enumerate(trace) if state == 'dispatched'))
    by_id = {example['id']: example for example in examples}
    check('conflict-can-transfer', by_id['00T-unsealed-conflict']['port'] == 'conflicted'
          and by_id['00T-unsealed-conflict']['trace'][-1] == 'complete')
    check('failed-delivery-stays-open', 'dismissed' not in by_id['delivery-failure']['trace'])
    check('prerequisite-precedes-admission', 'admitted' not in by_id['prerequisite-blocked']['trace'])
    # The owner-required trace: drain, admission, takeover, interrupted
    # dismissal, drain resume, one dispatch before the eventual dismissal.
    ruled = by_id['00W-drain-interrupted-dismissal']['trace']
    check('ruled-trace-dispatch-precedes-dismissal', 'dispatched' in ruled and 'dismissed' in ruled
          and ruled.index('dispatched') < ruled.index('dismissed'))
    check('ruled-trace-interruption-resumes', 'held' in ruled and 'takeover' in ruled
          and ruled.index('takeover') < ruled.index('held') < ruled.index('dismissed')
          and ruled[-1] == 'complete')
    check('ruled-trace-under-drain', ruled[:ruled.index('admitted')].count('drain-open') == 1
          and 'drain-resumed' in ruled)
    held_terminal = by_id['dismissal-held-pre-fence-terminal']['trace']
    check('held-dismissal-keeps-dispatch', 'dispatched' in held_terminal
          and 'dismissed' not in held_terminal and held_terminal[-1] == 'held')
except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
    checks.append({'id': 'audit-input', 'outcome': 'failed', 'detail': str(error)})

failed = sum(item['outcome'] == 'failed' for item in checks)
print(json.dumps({'schema': 'baton.work-carry-design-audit/1', 'kind': 'static-design-audit',
                  'production_behavior_tested': False, 'interpreter': sys.version,
                  'sources_sha256': sources, 'collected': len(checks), 'executed': len(checks),
                  'passed': len(checks) - failed, 'failed': failed, 'skipped': 0, 'unrun': 0,
                  'duration_seconds': time.monotonic() - started, 'checks': checks}, indent=2))
sys.exit(1 if failed else 0)
PY
