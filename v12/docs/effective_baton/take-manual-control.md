# Take over after an agent stops

Open the Job detail and identify the phase, attempt, and runtime:

```sh
baton-v12-stack job status J --instance I
```

An observed container exit tells you that attempt stopped executing. Check separately whether Baton retained a candidate, recorded verification, and released the writer grant. A commit may be recoverable even if the worker exited before it delivered a valid response.

To pause automatic advancement, take manual control with the Job ID and a fresh UUID as `--request-id K` (the same K replays the receipt):

```sh
baton-v12-stack job take-manual-control J --instance I --request-id K
```

It pins the Job's current Run; add `--run R` to act on another Run of the Job (required when the Job has more than one candidate Run). Read the receipt for the control mode and in-flight attempts. Takeover can succeed while writer cleanup is outstanding. Keep the checkout and custody bundle until the exact grant is settled and the retained candidate has been verified. If the manager refuses a recovery action, use its recorded reason to decide what to repair.
