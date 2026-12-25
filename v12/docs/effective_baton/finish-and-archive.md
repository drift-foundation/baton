# Finish and archive a change

After review accepts a candidate, integrate it into the target repository and record the published commit against that candidate; recording it closes the Job and archives it:

```sh
baton-v12-stack job record-integration J --instance I --candidate <accepted head commit> \
  --commit <target commit> --repository <target repository>
```

`--candidate` is the accepted candidate's head commit, `--commit` the commit you published and `--repository` the repository it is in; add `--reference refs/heads/<branch>` when the target advanced past the candidate's base. A reviewer accepting the change and the target repository containing it are two separate facts.

Once the integration is recorded, the same command closes the Job `satisfying` on it (the recorded receipt is its acceptance) and archives it, exactly as `job finish J` does. Its standard output is the integration receipt alone, one JSON line that a rerun prints byte for byte again; the closure is reported on standard error (for example `0AB: finished: integrated at 1a2b3c4d (accepted candidate), archived`), and a rerun reports the closed Job there without archiving it again. If the Job cannot be closed yet -- another of its Runs is not terminal, say -- the integration still stays recorded and standard error names the commands that make the other Runs terminal, then the exact next step, `job finish J`.

## Worked sequence: two Jobs from one base

The order is always: write the candidate's diff, commit it (one commit per Job), record that commit with `job record-integration`, which closes and archives the Job. `job decisions J` names the same steps for a Job whose Run is at INTEGRATE. Below, Jobs `0AB` and `0AC` were both created on the same base commit, the project checkout is `/srv/project` on `main`, and `I` is the instance's `instance.json`.

First Job. Write its diff; the command prints the candidate's `head` and `tree`:

```sh
baton-v12-stack job candidate 0AB --instance I --diff /tmp/0AB.diff
```

Apply it on `main` (still at the base) and compare the staged tree with the printed `tree` before committing; they are equal, since nothing else changed:

```sh
git -C /srv/project apply --index /tmp/0AB.diff
git -C /srv/project write-tree
git -C /srv/project commit -m 'First change (0AB)'
baton-v12-stack job record-integration 0AB --instance I --candidate <0AB head> \
  --commit <the new main commit> --repository /srv/project
```

Second Job. Its candidate was made on the same base, so `main` has moved past that base: its commit's tree is not the candidate's tree, and `record-integration` proves the candidate's change on the branch instead, with `--reference refs/heads/main`:

```sh
baton-v12-stack job candidate 0AC --instance I --diff /tmp/0AC.diff
git -C /srv/project apply --index /tmp/0AC.diff
git -C /srv/project commit -m 'Second change (0AC)'
baton-v12-stack job record-integration 0AC --instance I --candidate <0AC head> \
  --commit <the new main commit> --repository /srv/project --reference refs/heads/main
```

Each `job record-integration` above closed its Job `satisfying` and archived it; `job finish J` on it answers "already finished and archived". A Job an earlier release left open after its integration was recorded (or that an earlier finish archived while leaving it open) is closed the same way by `job finish J`, with no other operand.

Keep each Job's candidate in its own commit, exactly as written. An edit of your own (a fix-up, a rename, a merge resolution) is a separate commit after it, so each recorded commit still carries its Job's candidate.

Then bring the new commits into the instance, so the next Jobs start from them:

```sh
baton-v12-stack instance repository update --instance I
```

`job integrated` and `job mark-done` are low-level: the first records an approval-flow integration, the second a manual-recovery success (below). An accepted candidate takes the sequence above.

## Manual recovery and archive

If an owner completes a Job through manual recovery, record a successful owner disposition, giving the reason and the evidence that establishes success (`--request-id K` is a fresh UUID):

```sh
baton-v12-stack job mark-done J --instance I --request-id K --reason 'Fixed by hand in commit <commit>; tests/verify.sh passes.'
```

To take the completed Job, with all of its Runs, out of the default view (Runs are never archived on their own; `--request-id K2` is another fresh UUID, never the one an earlier command used):

```sh
baton-v12-stack job archive J --instance I --request-id K2
```

The archive receipt records that visibility change and preserves the outcome and attempt history.
