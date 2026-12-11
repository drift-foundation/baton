"""Read-only qualification of an administrator-selected writer-trust manifest."""
from tools import command_errors
import argparse
import json
import subprocess
from types import SimpleNamespace

from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import oci, writer_trust


def run(argv, *, seconds=5):
    try:
        answer = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=seconds, check=False)
    except (OSError, subprocess.SubprocessError):
        writer_trust.unknown()
    if len(answer.stdout) > 4 * 1024 * 1024:
        writer_trust.unknown()
    return dict(status=answer.returncode, stdout=answer.stdout, stderr='')


def main(argv=None):
    parser = command_errors.ArgumentParser(description=__doc__)
    parser.add_argument('--configuration', required=True)
    args = parser.parse_args(argv)
    try:
        config = writer_trust.load(args.configuration)
        adapter = SimpleNamespace(engine='docker', run=run)
        adapter._local_option_regions = lambda name, options: oci.OciAdapter._local_option_regions(adapter, name, options)
        result = {}
        for instance, roots in config['managed_roots'].items():
            adapter.writer_instance = instance
            result[instance] = writer_trust.Proof(adapter, config).observe(roots)
    except ContractRefusal as failure:
        if command_errors.active():
            command_errors.diagnostic('refused: ' + failure.message)
            return 1
        print(json.dumps(dict(outcome='unknown', reason=failure.message)))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
