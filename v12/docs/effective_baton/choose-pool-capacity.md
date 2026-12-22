# Let the pool choose among qualified workers

Give each slot its role, identity, and provider configuration. Leave worker selection to the pool when any eligible worker can do the phase. If the Job requires an independent reviewer or provider diversity, express that requirement at admission: `job schedule J` takes `--provider-diversity required` (or `preferred`), and `--implementation-worker W` binds the Job to one installed implementation worker. In particular, two subscriptions with the same provider still count as one provider for diversity.

When adding capacity, check which phase is waiting. Adding implementers helps an implementation queue. A queue waiting for independent review needs eligible reviewers. Nine workers was one tested configuration. For a different pool size, verify the role mix and actual assignments before drawing conclusions about throughput. The role mix and readiness:

```sh
baton-v12-stack pool check --instance I
```

Add a reviewer with the instance stopped (a serving instance refuses, naming the stop command), naming its role, account, model, reasoning level, reported identity and the job template it serves; `--request-id K` is a fresh UUID:

```sh
baton-v12-stack pool add-worker codex-team-review-2 --instance I --request-id K \
  --role review --account codex-team --model gpt-6.3-astra --reasoning-level medium \
  --reported-identity gpt-6.3-astra --template implementation-review/4
```

The TUI (`baton-v12-stack tui --instance I`) shows the actual assignments.

## Workers are cheap; running attempts are not

Think of workers as threads in a pool, not as machines. A configured worker that is idle costs almost nothing: a pool entry and a small launch folder. Several workers may share one account, and each runs one attempt at a time. So add workers freely, and let three things set the real ceilings:

- **The subscription.** Workers on one account share its rate and usage limits. More workers on one account finish a burst sooner; they do not raise how much the account can do in a day.
- **The host while attempts run.** Each running attempt is its own container, with its own copy of the repository and its own scratch space. The verification gate is usually the heaviest part: a gate that runs a parallel test suite for ten minutes loads the machine for ten minutes, once per attempt that runs it. Watch disk as well as CPU, because gate caches in scratch can reach gigabytes.
- **How many Runs you start at once.** If the host is loaded, schedule fewer Runs together or move work to another machine. Removing configured workers does not help.

Extra workers matter most for context reuse. A Job's later rounds stay with the worker that holds its context, and a Job waits for that worker rather than starting cold elsewhere. With only one implementer per account, one long Job makes every other Job on that account queue behind it. A few implementers per account (three or four is a reasonable start) let each Job keep its own worker, while the subscription stays the limit. When a Job is waiting for a busy bound worker, add a worker rather than unpinning the Job.
