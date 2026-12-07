# Let the pool choose among qualified workers

Give each slot its role, identity, and provider configuration. Leave worker selection to the pool when any eligible worker can do the phase. If the Job requires an independent reviewer or provider diversity, express that requirement at admission. In particular, two subscriptions with the same provider still count as one provider for diversity.

When adding capacity, check which phase is waiting. Adding implementers helps an implementation queue. A queue waiting for independent review needs eligible reviewers. Nine workers was one tested configuration. For a different pool size, verify the role mix and actual assignments before drawing conclusions about throughput. [Deployment reference](../../python/DEPLOYMENT.md) · [Reproduce the nine-worker qualification](../../python/tests/scenarios/nine-worker/README.md)
