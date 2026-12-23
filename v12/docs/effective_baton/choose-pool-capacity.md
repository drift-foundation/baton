# Let the pool choose among qualified workers

Give each worker its account and provider configuration. A configured role restricts nothing (owner ruling 2026-12-22): any worker may serve any phase, and the pool never lets a worker review what it, or another worker of its principal, produced. Leave worker selection to the pool. A review on another vendor is preferred; to require it, `job schedule J` takes `--provider-diversity required` (or `preferred`), and `--implementation-worker W` binds the Job's implementation to one installed worker. Two subscriptions with the same provider still count as one provider for diversity.

When adding capacity, add workers per account. A Job keeps the worker that holds its context (sticky context) and waits for it while that worker is busy with another Job, so several workers per subscription keep those waits short; the subscription's limits and the host set the ceiling. Nine workers was one tested configuration. For a different pool size, verify the actual assignments before drawing conclusions about throughput. Readiness:

```sh
baton-v12-stack pool check --instance I
```

Add a worker with the instance stopped (a serving instance refuses, naming the stop command), naming its account, model, reasoning level, reported identity and the job template it serves (its `--role` is recorded and restricts nothing); `--request-id K` is a fresh UUID:

```sh
baton-v12-stack pool add-worker codex-team-review-2 --instance I --request-id K \
  --role review --account codex-team --model gpt-6.3-astra --reasoning-level medium \
  --reported-identity gpt-6.3-astra --template implementation-review/4
```

Each worker's CPU and memory caps are its own: 2 CPUs and 4 GiB unless `pool add-worker` names `--cpus N --memory SIZE`, and `pool set-resources W --cpus N --memory SIZE --instance I` changes them on a stopped instance. Size them against the host, and remember that memory is usually the tighter limit: the caps of the workers that may run at once should fit in the host's RAM with room left for the host. A worker's caps are a ceiling: a phase uses more than 2 CPUs and 4 GiB only when its template stage asks for it (`resource_limits`), and in this release no template a Job can be created from does, so raised caps do not yet speed up a Run. `pool check` prints each worker's caps:

```sh
baton-v12-stack pool set-resources claude-team-impl --cpus 8 --memory 16G --instance I
```

To choose the `model@level` each tier runs, list Baton's recommended choices with their rough strength and cost and the `pool set-tier` that maps each (read-only; any model may be mapped, listed or not):

```sh
baton-v12-stack pool models --instance I
```

The TUI (`baton-v12-stack tui --instance I`) shows the actual assignments.

## Workers are cheap; running attempts are not

Think of workers as threads in a pool, not as machines. A configured worker that is idle costs almost nothing: a pool entry and a small launch folder. Several workers may share one account, and each runs one attempt at a time. So add workers freely, and let three things set the real ceilings:

- **The subscription.** Workers on one account share its rate and usage limits. More workers on one account finish a burst sooner; they do not raise how much the account can do in a day.
- **The host while attempts run.** Each running attempt is its own container, with its own copy of the repository and its own scratch space. The verification gate is usually the heaviest part: a gate that runs a parallel test suite for ten minutes loads the machine for ten minutes, once per attempt that runs it. Watch disk as well as CPU, because gate caches in scratch can reach gigabytes.
- **How many Runs you start at once.** If the host is loaded, schedule fewer Runs together or move work to another machine. Removing configured workers does not help.

Extra workers matter most for context reuse. A Job's later rounds stay with the worker that holds its context, and a Job waits for that worker rather than starting cold elsewhere. With only one implementer per account, one long Job makes every other Job on that account queue behind it. A few implementers per account (three or four is a reasonable start) let each Job keep its own worker, while the subscription stays the limit. When a Job is waiting for a busy bound worker, add a worker rather than unpinning the Job.
