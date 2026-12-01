import os, sys, json, subprocess, time, re, unittest, platform, importlib.metadata
from pathlib import Path
root=Path(__file__).resolve().parents[4]
modules=['tests.tools.test_parked_work_dependencies','tests.tools.test_parked_work_nomination','tests.authority.test_project_catalog','tests.job_manager.test_scheduling','tests.job_manager.test_job_integration','tests.job_manager.test_job_control','tests.tools.test_owner_phase_start','tests.tools.test_manual_takeover','tests.tools.test_terminal_job_archive','tests.tools.test_job_observation','tests.tools.test_parallel_runner','tests.tools.test_job_tui','tests.tools.test_project_job_binding']
os.chdir(root/'v12/python')
sys.path[:0]=[str(root/'v12/python'),str(root/'v12/python/src')]
from tools import source_identity, parallel_test
before=source_identity.identity(str(root),['v12'],parallel_test.consumed_inputs())
Path('/scratch/dependency-final.source.json').write_text(json.dumps(before,indent=2))
def ids(suite):
    for entry in suite:
        if isinstance(entry,unittest.TestSuite): yield from ids(entry)
        else: yield entry.id()
collected=list(ids(unittest.defaultTestLoader.loadTestsFromNames(modules)))
assert len(collected)==len(set(collected))
header=dict(command=['just','test-one',*modules],cwd='v12',python=sys.version,validator=importlib.metadata.version('jsonschema'),groups=['authority','job_manager','tools-pure'],simulation=True,live_provider=False,docker=False)
start=time.monotonic()
with open('/scratch/dependency-final.log','w') as log:
    log.write(json.dumps(header)+'\n');log.flush()
    result=subprocess.run(header['command'],cwd=root/'v12',stdout=log,stderr=subprocess.STDOUT)
elapsed=time.monotonic()-start
log=Path('/scratch/dependency-final.log').read_text()
executed=re.findall(r'^\w+ \((tests\.[^)]+)\)',log,re.M)
failed=re.findall(r'^(?:FAIL|ERROR): \w+ \((tests\.[^)]+)\)',log,re.M)
skipped=re.findall(r'^\w+ \((tests\.[^)]+)\).*\.\.\. skipped',log,re.M)
after=source_identity.identity(str(root),['v12'],parallel_test.consumed_inputs())
Path('/scratch/dependency-final.source-after.json').write_text(json.dumps(after,indent=2))
summary=dict(header=header,collected=collected,executed=executed,failed=failed,skipped=skipped,unrun=sorted(set(collected)-set(executed)),duplicates=len(executed)-len(set(executed)),returncode=result.returncode,elapsed_seconds=elapsed,source_drift=before!=after)
summary['passed']=sorted(set(executed)-set(failed)-set(skipped))
summary['ok']=result.returncode==0 and len(collected)==len(executed) and set(collected)==set(executed) and not failed and not skipped and before==after
Path('/scratch/dependency-final.summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(dict(collected=len(collected),executed=len(executed),passed=len(summary['passed']),failed=len(failed),skipped=len(skipped),unrun=len(summary['unrun']),source_drift=summary['source_drift'],seconds=elapsed,ok=summary['ok'])))
print(log[-3500:])
sys.exit(0 if summary['ok'] else 1)
