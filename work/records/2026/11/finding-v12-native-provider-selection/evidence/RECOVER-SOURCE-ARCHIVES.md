# Recover the six provider qualification source archives

From a full clone of the pushed repository, copy the Python recipe below into a temporary file. Run `python3 recover.py REPOSITORY REVISION MODE OUTPUT` for the selected row and compare the output SHA-256. OUTPUT must be a new file. For replay of an old packet, restore the file at the listed path relative to this evidence directory in a disposable checkout before checking the packet manifest. This reconstructs source delivery, not a provider result.

| Packet path | Revision | Mode | SHA-256 |
| --- | --- | --- | --- |
| `q1-correction-prompt/source.tar` | `54fa5319090e2f0b555c1d2cba3035ee00b861d4` | `archive` | `967f07999c9fc4368dce57266a495311026c174efc57f7333610db2d55561ce2` |
| `q1-preparation-386185/source.tar` | `54fa5319090e2f0b555c1d2cba3035ee00b861d4` | `archive` | `967f07999c9fc4368dce57266a495311026c174efc57f7333610db2d55561ce2` |
| `q2-correction-386221/source.tar` | `b5abf7983fb07eb3a8268f2d4559a04de9c0f1bd` | `pax` | `62d16e54faeab1678e1ceed5a78ec760c04e8e76c9940e435de435717a5059f7` |
| `q2-preparation-386199/source.tar` | `54fa5319090e2f0b555c1d2cba3035ee00b861d4` | `archive` | `967f07999c9fc4368dce57266a495311026c174efc57f7333610db2d55561ce2` |
| `readiness-final-386214/q1/source.tar` | `b5abf7983fb07eb3a8268f2d4559a04de9c0f1bd` | `normalized` | `b9b4eb07760e34bc5094a9d711162d55fc04eefcef04ac6d4aaa29522778a495` |
| `readiness-final-386214/q2/source.tar` | `b5abf7983fb07eb3a8268f2d4559a04de9c0f1bd` | `pax` | `62d16e54faeab1678e1ceed5a78ec760c04e8e76c9940e435de435717a5059f7` |

```python
import io
import subprocess
import sys
import tarfile

repo, revision, modes, output = sys.argv[1:]
vector = 'work/records/2026/08/finding-v12-isolated-agent-workers/findings/finding-v12-worker-contract/findings/finding-worker-control-api-manifests/evidence/vectors.json'
raw = subprocess.check_output(['git', '-C', repo, '-c', 'tar.umask=0002', 'archive', '--format=tar', revision, 'v12', vector])
with tarfile.open(fileobj=io.BytesIO(raw)) as source, tarfile.open(output, 'x', format=(tarfile.PAX_FORMAT if modes == 'pax' else tarfile.USTAR_FORMAT)) as target:
    for member in sorted(source.getmembers(), key=lambda m: m.name):
        if member.isdir():
            continue
        assert member.isfile()
        entry = tarfile.TarInfo(member.name)
        entry.size = member.size
        entry.mode = member.mode if modes == 'archive' else (0o755 if member.mode & 0o111 else 0o644)
        target.addfile(entry, source.extractfile(member))
```
