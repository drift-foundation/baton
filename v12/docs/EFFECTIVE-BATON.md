# Using Baton v12 effectively

This guide is for the people who steer a Baton v12 deployment: the owner, and
the host agent or copilot that works beside them. Workers never need it. A
native worker receives its own instructions with every Run, and those tell it
what applies to it.

The guide works through common situations and the reasoning behind them. It
suggests ways of working; it does not prescribe an organization. Exact
operands live in each command's `--help`; installing and operating an instance
are in [INSTALL.md](../INSTALL.md) and the [operator README](../README.md).

Step-by-step pages for common operator tasks live beside this guide in
[effective_baton](effective_baton/README.md):

- [Write a Job: the brief in the objective, or in the repository](effective_baton/write-a-job.md)
- [Queue work while the pool is busy](effective_baton/queue-work.md)
- [Let the pool choose among qualified workers](effective_baton/choose-pool-capacity.md)
- [Take over after an agent stops](effective_baton/take-manual-control.md)
- [Finish and archive a change](effective_baton/finish-and-archive.md)
- [Redo work in a new Job](effective_baton/redo-work.md)

## The words

- A **Job** is one durable backlog item. It has an objective, acceptance,
  project, prerequisites and a stable display ID such as `0AB`.
- A **Run** is one bounded execution of a Job. It has its own UUID, a frozen
  input, a workspace, phases and a result. A Job may have several Runs over
  its lifetime, but only one acts at a time.
- A **phase** is one step of a Run, such as design, implementation or review.
  An implementer phase is normally paired with an independent reviewer phase.
- An **attempt** is one admitted execution of a phase. Retrying an attempt
  happens inside a Run. Replacing a Run is a different, explicit act.
- The **instance** is the deployment: its stores, scheduler and workers.

Lists show each Job once. Runs and attempts appear in detail views, where
they are evidence about how the Job got to where it is.

## The straight-through path

A team reports that an export loses escaped values. The owner creates one Job
whose objective names the observed problem and whose acceptance says what a
fix must demonstrate. Scheduling it selects its first Run.

The implementer phase produces a candidate and its evidence, and the reviewer
phase judges those exact bytes against the acceptance. If the reviewer
requests changes, the implementer continues inside the same Run. Nobody has
to invent a new lifecycle for an ordinary correction.

When review accepts, the owner decides what happens to the candidate: approve
and integrate it, or decline integration with a reason. Closing the Job
records one outcome (DONE, SATISFIED, CANCELLED, REJECTED or UNSATISFIED). A
later discovery that contradicts that outcome becomes a new Job that links
the old one, so the original decision and its evidence stay intact.

## A handoff carries context as well as ownership

A message saying only "ready" makes the next reader hunt for the candidate,
the verification and the remaining doubt. A retelling of every investigation
buries the decision instead. A useful handoff reads like this:

> The export now preserves the escaped value. The focused regression covers
> the reported input and the adjacent empty case; the log and ledger are
> attached. Review the parser change. Streaming performance is out of scope.

The handoff names the outcome, the evidence and what the recipient must
decide. The detailed account lives in one durable place and the handoff
points to it. When the recipient is the owner, the message names the decision
being asked for, the recommendation and its limits.

## Saying why a Job is not moving

A Job can be still for very different reasons, and each has its own honest
representation:

- It **waits on another Job**, so a prerequisite edge says so, and it
  becomes ready when that Job is done.
- It **waits on an owner decision**, so the decision is pending on its Run
  and `job decisions` names the act that is due.
- It is **parked** by choice, with zero Runs and a reason.
- It is **ready and queued**, so the question is capacity, not a decision.
- The **scheduler is draining**, so new Runs wait for an explicit resume.

```sh
baton-v12-stack job status J --instance I
baton-v12-stack job prerequisite add J --instance I --request-id K --requires J2
```

Discussion alone does not move anything. Posting "please look at this" in a
thread is not a prerequisite, a decision or a resume.

## Owner rulings live in the thread

Suppose the owner settles a question mid-Run: malformed input must be
rejected, not repaired. If that ruling lives only in a chat, the next phase
and the next reviewer will not see it.

Post it as a standing ruling instead. Workers read the standing rulings at
phase start and again before they hand off, and a reviewer later sees the
same ruling the implementer applied.

```sh
baton-v12-stack run thread ruling R --instance I --request-id K --body 'Reject malformed input; never repair it.'
```

Supersede a ruling with a new one rather than editing history, so the old
rule stays readable as what applied earlier. A note in the thread informs;
it does not change scope. A change to the Job's objective or acceptance is a
change to the Job itself, and the owner should make it deliberately.

## A rulings log for decisions that span Jobs

A thread ruling binds one Run. Many owner decisions reach further: "workers
can serve any role", "integrated Jobs must close", "this belongs in the next
release". Those need one place that outlives any Run, chat or copilot session.

Keep one append-only rulings log per team, a plain `RULINGS.md` in the
team's records folder, and add an entry at the moment the owner decides, before
any work acts on it:

```markdown
- 2026-12-22 owner (Job 096): approved option A -- the own-Work check moves to where
  the instance's records are known; three manifest-rule test expectations change.
- 2026-12-22 owner (supersedes 2026-12-21 (1) in part): no allow-list; any model@level
  a team maps passes through as stated.
```

- **Date, who decided, and the Job.** Quote the owner's own words when they
  are short. The copilot who heard the decision writes the entry.
- **Append, never edit.** A changed mind is a new dated entry that names what
  it supersedes, so the earlier rule stays readable as what applied before.
- **Briefs cite the log.** A fix or review brief points to the entries it
  depends on, rather than restating them, and a reviewer checks the work
  against the same entries.
- **Read it first after a restart.** A new session or copilot recovers
  decisions from the log, not from memory or a chat transcript.
- **Promote what lasts.** A ruling that changes the product's specification
  goes into the design document with the Job that implements it. The log
  entry remains as the record of when and why.

Use the thread for one Run's rules and the log for everything wider. When a
thread ruling turns out to apply more widely, add a log entry that cites it.

## Review rounds and convergence

Reviewers own convergence as well as correctness. Count the rounds per Job,
including across Runs.

- **Second bounce on the same class of problem:** change tactics rather than
  answering case by case. State the general rule so the implementer can
  classify further cases, sharpen the feedback with a minimal reproduction
  and the exact required change, or propose splitting the Job.
- **Fourth round and after:** every further bounce goes to the owner, with
  the blocking decision and the options.

A new ruling or a change of tactics does not reset the count. The goal is
not to win the argument. The goal is that the next round is the last one.

## Splitting a Job that stopped converging

A small correction keeps growing: a library capability, a data migration and
an integration proof have each turned up. The Job has become a queue
disguised as one assignment.

Identify the outcomes that can be implemented and accepted independently.
Create each as its own Job, with prerequisite edges only where one really
needs another's result. Keep one Job as the joined consumer that proves the
whole. Completed evidence stays with the result it proves.

Not every growth needs a split. A correction across two tightly coupled files
may have one meaningful acceptance. Keep it whole when the reviewer can say
what remains, why it belongs together and what the next round will show.

## Retrying, replacing, or starting over

When something fails, first decide at which level it failed:

- **An attempt failed** but the Run's input and plan are still right. Settle
  the ended attempt, then start the phase again. History and review rounds
  stay with the Run.
- **The Run is no longer the right execution**, perhaps because of a wrong
  base, a dead workspace or a lost reviewer. The objective and acceptance
  are unchanged, so request a replacement Run. The Job keeps its display ID,
  name and history, and the earlier Run stays visible in detail.
- **The success criteria changed.** That is a new Job, and the owner decides
  what happens to Jobs that depended on the old one.

```sh
baton-v12-stack run settle-attempt R --instance I --phase review --attempt A --request-id K
baton-v12-stack run start-phase R --instance I --phase review --request-id K2
baton-v12-stack job replace-run J --instance I --expect-run R --request-id K3 --reason 'base was wrong'
```

`--expect-run` matters: if someone else already replaced that Run, yours
refuses with no effect instead of creating a second successor.

## Work done outside Baton

Some work happens on the host: an urgent fix by a person, a migration run by
hand, an integration the owner performs. If that work is invisible, the board
claims the Job is idle and the history has a hole.

A host Run makes it visible. It belongs to the Job, it shows HOST in the list,
and its host phases carry notes, findings, an outcome and evidence locators.
It dispatches no worker. A Job cannot close while one of its host phases is
still open.

```sh
baton-v12-stack job open-host-run J --instance I --request-id K --statement 'Hand migration of the export table'
baton-v12-stack run note-host-phase --help
```

Opening the Run is only the start. Baton knows nothing about host work except
what its phases and notes say, so a board left alone shows every host Job in
its first phase until it closes. Keep it current as the work moves:

- **Post a note at every step that changes what a reader should expect:** a
  round started, a review came back, a blocker appeared. The latest note shows
  in `status` and in the TUI's state column, with its author and time; earlier
  notes stay in the history. Lead with the state (`RUNNING:`, `BLOCKED:`,
  `ACCEPTED:`) so the list says it at a glance.
- **Finish a phase when that work is done, and start the next.** When a fix is
  accepted but waits for something else, such as the next release, finish
  `fix` as a success with the evidence (the accepted diff, its digest, the
  review) and start a phase named for the wait, such as `join`. The list then
  tells waiting work apart from running work.
- **The Run id is in `status`,** printed beside each host phase as
  `fix (host) — <run>/fix`.

```sh
baton-v12-stack run note-host-phase R --instance I --request-id K --phase fix --body 'RUNNING: round 3, fixing the review item 2'
baton-v12-stack run finish-host-phase R --instance I --request-id K --phase fix --outcome success --evidence path/to/accepted.diff --evidence <sha256> --note 'ACCEPTED by independent review round 3; waiting for the release'
baton-v12-stack run start-host-phase R --instance I --request-id K --phase join --statement 'Accepted; waiting for the release join'
```

A script that drives host work posts these notes itself, so the board never
depends on someone remembering.

## Verification answers a question

A focused regression answers whether the correction addresses the reported
failure. A broader relevant run answers whether it broke anything nearby.
Running the whole suite after every edit delays the first answer, and never
running the broad check leaves the second unasked.

Before a costly run, state the question it answers. Existing evidence can
answer it when it still applies to the exact candidate and environment. A
repeat is informative when the bytes changed, the earlier result is
incomplete, or an independent environment is itself part of the acceptance.
A reviewer adds a targeted counterexample or checks a missed boundary; it
does not rerun the implementer's entire run only because the work changed
hands.

## Honest evidence and test accounting

A count without its context proves little. Useful test evidence names the
exact candidate, the command, the collected and executed counts, failures,
skips, and the retained log and ledger. Collected must equal executed, or the
gap must be explained.

Partial output, missing tests, an unknown status and a failed check are not
success, and they should never be reported as if they were. Simulated
providers and fixtures are labelled as simulations. Live coverage is not
claimed from a fixture, and owner receipts are never fabricated.

Changing a test changes an evidence claim. Agents may change tests and
expectations within the authorized scope, recording why. Review then asks
whether the new expectation describes the intended behavior, or merely makes
a failing implementation look successful.

## Evidence lives in the repository

A team agrees on a behavior in a discussion. Three handoffs later, a new
participant sees only the old description and implements the earlier
behavior. The decision existed, but not where the next executor could find
it.

Baton holds the live coordination state: Jobs, Runs, threads and receipts.
The repository holds the reasoning. A project may keep an optional record
per Job:

```text
records/YYYY/MM/finding-<name>/
  FINDING.md    observations, decisions and reasoning, dated, append-only
  PLAN.md       accepted facts, current state, the one next milestone
  PROGRESS.md   the implementation account, one entry per author
  review-<UTC timestamp>.md   one file per review, never edited later
```

- At most one record belongs to a Job, and the Job's objective links it.
- The copilot or the owner maintains it. Workers read it as input only.
- Superseded decisions get a dated note and a reason; history is never
  silently rewritten.
- Not every Job needs a record. Keep the amount of detail proportional to how
  long the decision must survive.
- A plan describes the intended outcome and sequence. It does not copy the
  board, because a copy of live state goes stale as soon as Baton moves.

## The owner keeps protected Git

The protected repository's index, commits, branches, tags and publication
belong to its owner. Agents may read history and edit files they are
authorized to edit. They prepare the change as a diff and the Git steps as a
script, verify the result and hand it over. The owner commits.

Inside a worker's private execution repository, Git is free, because that
repository is disposable and its result is a proposal for review. A container
or a mount does not turn protected storage into private storage.

## Every refusal names a fix

A refusal that only says "no" leaves the operator guessing, or worse,
reaching around the system. Baton's own refusals name the exact command or
decision that would let the act proceed. Hold project tooling and reviews to
the same rule: a fence without an owner exit is a defect, even when the
fence itself is right.

## Retrying without inventing an outcome

A request is sent, and the connection drops before the answer arrives. Either
it committed or it did not. Guessing can duplicate an effect or abandon work
that already happened.

Mutating commands take a stable request ID (`--request-id`). Retrying with
the same ID and the same operands returns the original receipt. The same ID
with different operands is refused as a conflict, not treated as another
spelling of the retry. Keep the IDs you used in the handoff, so whoever
resumes can retry instead of guessing.

The stores sit behind their commands. If a needed question cannot be answered
without opening a database, record that as a missing capability rather than
reading or patching the tables.

## Maintenance: drain, then resume

An operator wants to upgrade a busy instance. Every finished Run is followed
by another, so waiting for a quiet moment never yields a clean boundary.

Draining creates one. Runs already dispatched continue to their safe
boundaries, while new Runs wait. Admission resumes only on an explicit act,
after the operator has checked the instance.

```sh
baton-v12-stack scheduler drain --instance I --request-id K --reason 'upgrade'
baton-v12-stack scheduler drain-status --instance I
baton-v12-stack scheduler resume --instance I --epoch E --request-id K2  # E: the epoch drain-status reports
```

A Run that cannot reach a boundary stays visible as a blocker. Treating it as
finished because a worker looks unhealthy hides the recovery decision someone
still has to make.

## Closing and archiving

Closing a Job records its outcome. Archiving only hides a closed Job, and all
of its ended Runs, from the default lists. Archive never closes, cancels or
deletes anything, and restoring brings the Job back exactly as it was.

```sh
baton-v12-stack job finish J
baton-v12-stack job archive J
baton-v12-stack job restore J
```

Archive when a closed Job no longer helps anyone reading the list. Keep it
visible while its outcome is still being acted on. The
[finish-and-archive](effective_baton/finish-and-archive.md) page walks
through recording integration before closing.

## Adding this to your project

Paste a section like the following into your project's existing `AGENTS.md`
(or equivalent), and fill in the bracketed parts:

```markdown
## Working with Baton

This project coordinates work through Baton v12. Host agents and the owner
follow the working conventions in Baton's guide `docs/EFFECTIVE-BATON.md`
(shipped in each release's top-level `docs/`, beside `INSTALL.md`). Baton
workers follow only the instructions delivered with their Run.

Project rules:
- Git owner: only [name or role] commits, branches, tags and pushes the
  protected repository. Agents prepare diffs and scripts.
- Rulings: a decision for one Run is a thread ruling; owner decisions that
  span Jobs are appended, dated, to [path to RULINGS.md].
- Tests: run [focused test command] while iterating, and
  [broad check command] before handoff. Report collected and executed counts.
- Records: Job records, if used, live under [path].
```
