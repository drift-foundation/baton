# Take over after an agent stops

Open the Job detail and identify the phase, attempt, and runtime. An observed container exit tells you that attempt stopped executing. Check separately whether Baton retained a candidate, recorded verification, and released the writer grant. A commit may be recoverable even if the worker exited before it delivered a valid response.

To pause automatic advancement, use `manager take-manual-control` with the Job UUID and a stable operation ID. Read the receipt for the control mode and in-flight attempts. Takeover can succeed while writer cleanup is outstanding. Keep the checkout and custody bundle until the exact grant is settled and the retained candidate has been verified. If the manager refuses a recovery action, use its recorded reason to decide what to repair. [Owner operations](../../python/DEPLOYMENT.md)
