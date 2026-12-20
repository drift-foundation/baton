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
