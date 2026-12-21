# Queue work while the pool is busy

Suppose you want a search feature while the pool is already working on three other changes. Capture the objective as a parked Job. Use its Job ID for discussion, labels, and prerequisites. Parking gives you a place to refine the request before choosing a source revision.

```sh
baton-v12-stack job create --instance I --request-id K --title 'Search filter' \
  --objective 'Next and previous match visit only the rows a filter leaves visible.'
```

`--title` is the name lists and the TUI show, `--objective` what the Job must achieve, and `--request-id K` a fresh UUID: the same command with the same K replays its receipt, which names the Job ID J.

When you want it queued, schedule the Job's first Run:

```sh
baton-v12-stack job schedule J --instance I --template implementation-review/4 --task 'Search filter' \
  --source-commit C --job-scope src/search --test-scope tests/search \
  --acceptance 'After filtering to one project, next and previous match visit only visible rows.' \
  --request-file search-request.json
```

- `--source-commit C` is the full Git commit, available in the project's registered source, the Run starts from.
- `--job-scope PATH` names a repository-relative path the change covers and `--test-scope PATH` one where it may change tests; both repeat.
- `--acceptance` is one observable criterion a reviewer judges against; repeat it for more. `--template` names the job template the pool's workers serve.
- `--request-file` keeps the original operands. If the manager replies `pending`, run the same command with the same file to collect the receipt.

You can schedule while workers are occupied. Baton can assign the eligible phase when capacity becomes available. `baton-v12-stack job schedule --help` lists the remaining operands (verification command, labels, profiles).

Put the detailed brief in the objective (up to 32 KiB) and keep each criterion to one line; a longer brief goes into a committed repository file the objective names. See [write a Job](write-a-job.md).
