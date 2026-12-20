# Finish and archive a change

After review accepts a candidate, integrate it into the target repository and record the published commit against that candidate:

```sh
baton-v12-stack job record-integration J --instance I --candidate <accepted head commit> \
  --commit <target commit> --repository <target repository>
```

`--candidate` is the accepted candidate's head commit, `--commit` the commit you published and `--repository` the repository it is in; add `--reference refs/heads/<branch>` when the target advanced past the candidate's base. A reviewer accepting the change and the target repository containing it are two separate facts.

If an owner completes a Job through manual recovery, record a successful owner disposition, giving the reason and the evidence that establishes success (`--request-id K` is a fresh UUID):

```sh
baton-v12-stack job mark-done J --instance I --request-id K --reason 'Fixed by hand in commit <commit>; tests/verify.sh passes.'
```

To take the completed Job, with all of its Runs, out of the default view (Runs are never archived on their own; `--request-id K2` is another fresh UUID, never the one an earlier command used):

```sh
baton-v12-stack job archive J --instance I --request-id K2
```

The archive receipt records that visibility change and preserves the outcome and attempt history.
