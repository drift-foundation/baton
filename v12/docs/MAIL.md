# Cross-team mail

Teams whose instances run on one host send each other messages. Each message is a file in the receiving team's
mailbox and a post on the Job it is about. Owner approval 2026-12-23 (Job 092, decision D1). It supersedes the
earlier ruling that kept teams apart (RULINGS.md:1189). DESIGN.md, "Cross-team mail", is the normative summary.

This release covers the format, the mailbox, the registry, `mail setup`, sending (slice M1), receiving (slice M2)
and delivery to workers (slice M3, "Delivery to workers"). The status display comes later. See "What comes later".

## Setting up

```
baton-v12-stack mail setup --instance <instance.json>
```

Its optional operands are `--team T`, `--project P`, `--mailbox DIR` and `--registry DIR`.

- **The team.** It is the team name the instance was installed with (`instance bootstrap --team`). Only an
  instance installed without one names it with `--team`.
- **The project.** New conversation Jobs belong to it. It is the only registered project unless `--project` names
  one.
- **The mailbox.** It defaults to `<config root>/mail/mailboxes/<team>/`, outside the instance, so it survives
  export, load and a move. The config root is `$XDG_CONFIG_HOME/baton`, else `~/.config/baton`.
- **The registry** is shared by every team on the host. It defaults to `<config root>/mail/registry/`.

What `mail setup` does:

1. It makes the mailbox and its directories, each mode 0700.
2. It writes `<instance>/config/mail.json`, the instance's one mail configuration. There is no environment
   override.
3. It writes the team's registry entry, `<registry>/<team>.json`.

Running it again with the same values changes nothing. It refuses, naming the setup that works, when:

- the instance already has another team or mailbox;
- the registry already gives the team another mailbox (one team has one mailbox).

**Registration.** Each time the instance's manager starts serving, it rewrites the team's registry entry with a
fresh `seen_at`, whether or not the team has any Job or mail, when the entry names this instance. It never writes a
missing entry or one naming another instance: that is `mail setup`'s explicit act. A failure never stops the manager. It is reported once
on the manager's log, with the `mail setup` command that repairs it.

## Sending

```
baton-v12-stack mail send --instance <instance.json> --to <team> --subject <subject> --body-file <file> --request-id <new-uuid>
```

- **The body.** It comes from `--body-file F`, from `--body TEXT`, or from standard input with `--body -`.
- **Optional operands.** `--job J`, `--reply-to MSG` (repeatable), `--thread T`, `--regarding TEAM/JOB`
  (repeatable) and `--closes`.

**The conversation Job.**
- `--job J` posts the message in J's `mail-<thread>` thread, and replies come back there:
  - `--reply-to MSG` (at most 16, all in one thread) answers messages of J's mail threads and continues their
    thread;
  - `--thread T` continues thread T without answering anything;
  - with neither, the message starts a new thread on J (plan 2.2).
- Without `--job`, the send captures a new parked Job titled with the subject. It is labelled `mail` and `later`,
  and its objective is the rendered message.
- A closed Job never takes mail. Start a new conversation instead; the refusal prints the command. The Job is
  checked again inside the recording transaction, so a send interrupted before its post never posts after the close.
- Only the instance its team name names may use the team's mail. A retired instance, or one awaiting its `job load`,
  is refused naming the live one, before `mail setup` or `mail send` writes anything.

**The steps, in this order.**
1. **Checks.** The receiving team must be registered, must read `baton.mail/1`, and its `new/` must be a private
   directory. This team's own mailbox must be one too. The body must be at most 14 800 bytes, counted before it is
   decoded. Every refusal here sends and records nothing.
2. **Bind.** The request id is bound to the command's complete arguments, with the time, thread and replies it
   composed, and, without `--job`, the project the new Job is captured in. This is the request record (05Q), not
   the message. A failure after this step says the request is bound, and whether the message is already recorded
   (read from the Job's posts, so a retry of a recorded message never says "nothing was recorded").
3. **Persist.** The message is written to this team's `outgoing/<message-id>.json` before the post and the
   publication.
4. **Record.** The message is recorded as an `out` post on the conversation Job, in one Authority transaction that
   captures the Job when there is no `--job` and opens the thread.
5. **Publish.** The message is published into the receiving team's `new/` once. An existing file there is never
   replaced: an earlier run already published it.
6. **Move.** This team's copy moves to `sent/`.

**Rerunning.** A rerun under the same request id publishes the same bytes:
- the bytes are always composed again from the bound request, with its original time, thread, replies and project;
- stopped after step 5, the publication is found, and only the move remains.

The same request id with any other operand (an omitted `--reply-to` included) is refused, naming the operand that
differs.

**Across a move (M2).** The request record does not travel with `job export`/`job load`, but the message does:
- **the kept envelope is the message's identity.** Before binding anything, the rerun is compared with this team's
  copy in `outgoing/` or `sent/`: its Job, thread, replies, receiver, subject, body, `regarding` and `--closes`,
  each resolved as a fresh send resolves it (`--job` omitted means "the Job this request captures"; a default thread
  is derived from the request id). Any difference is refused naming the original values, with the original command
  to repeat, and nothing is bound or captured. The exact rerun reuses the kept time, thread, replies and Job id, so
  it composes the same bytes;
- a message already recorded is found by its post's record on the loaded Job and is never recorded twice; only the
  publication and the move remain.

A copy that was never recorded before the move is recorded once on the new instance. Without `--job` its new Job is
captured there, and the envelope keeps the Job id the first run named; the command reports the Job that holds the
post.

**Publication not confirmed.** When publishing or moving fails after step 3, the message is recorded and kept in
`outgoing/`. `mail list` and `mail show` call it "publication not confirmed", never "unpublished": the receiver may
already hold it. The refusal prints the same command to rerun.

**Size.** A body over 14 800 bytes is refused with the fix: send several messages in the same thread. Each later
part names the conversation with `--job` and `--thread`. Citing a file in your repository is no substitute, because
the receiving team cannot read your source.

## Reading what was sent

- `mail list --instance I` lists the registered teams, then every message in `outgoing/` ("publication not
  confirmed") and `sent/` ("sent").
- `mail show MSG --instance I` prints one of those messages as JSON: its state, its file and the envelope.

The conversation itself is the Job's thread, read with `job discussion` or `job status`.

## Receiving

```
baton-v12-stack mail receive --instance <instance.json>
```

The serving manager receives by itself: at the end of each wait interval it checks the mailbox, and between two
sweeps it records every message waiting in `new/`. `mail receive` does the same by hand, for example with the stack
stopped. One lock, `<mailbox>/.lock`, keeps the two from reading `new/` at once; the manager skips a round while the
command holds it. **Ownership is positive:** only the instance the team's registry entry names receives, sends or
registers, and it checks that before reading the mailbox. A missing entry is no ownership; neither is an entry
naming another instance (another installation ran `mail setup` for the team), nor a team name naming another
installation (retired, or awaiting its `job load`). Only `mail setup` (an explicit act) writes the entry, never a
manager's registration. A refusal names the owner and `mail setup --instance I --team T --project P`.

**Where a message goes.** A thread has at most one open holder, and each message goes to exactly one Job:
1. **The thread is held by an open Job:** that Job. This includes the replies to a message this team sent: the send
   opened the thread on its conversation Job (`--job J`, or the Job it captured). It holds after a `closes`
   message too: the thread reopens.
2. **The thread is held only by closed Jobs:** a closed Job never takes mail. A new parked Job titled with the
   subject continues the conversation. It is labelled `mail` and `later`, its objective names the closed Job, and
   every earlier message of the thread is copied onto it with its original author and time. Later messages go to
   it (rule 1).
3. **A new thread whose `regarding` names exactly one open local Job:** that Job (the thread is opened on it).
   Closed Jobs it names are not counted.
4. **Otherwise:** a new parked Job titled with the subject, labelled `mail` and `later`. Its objective is the
   rendered first message.

Messages are recorded in the order their senders wrote them (`created_at`, then publication time).

**One Job and one post.** Each message is recorded in one Authority transaction: the capture when one is needed,
the copied history, the thread and the `in` post. Its file then moves to `done/`.
- Whether a message is already recorded is read from the posts themselves (the thread name and line 1), before
  anything else. A message stopped after its transaction, or recorded on a Job that was exported and loaded here,
  only moves to `done/`.
- A message stopped before its transaction left nothing and is recorded on the next run.

**Bad messages** move to `bad/` with `<id>.reason`, and nothing is recorded:
- a file that is not a valid `baton.mail/1` envelope;
- an envelope whose `message_id` is not its file name, or that is addressed to another team;
- a second copy of a message id already received that is not the same message. A message's identity is its id,
  whatever its thread: `done/<id>.json` is looked up first, then the post by its thread. The first envelope and its
  post are kept, and the reason names the members that differ.

**Left in `new/`.** A message the Authority refuses for a reason of this instance (for example, the configured
project cannot take the new Job it needs) stays in `new/`; messages for existing Jobs are still recorded. `mail receive` lists it with the reason, says the rest was recorded,
and prints itself to rerun once that is repaired. The manager says it once per round on its log.

**The manager's other mail chores.**
- A copy left in `outgoing/` by a finished send whose `out` post is recorded is published and moved to `sent/`,
  so "publication not confirmed" settles within one interval. A copy younger than 60 seconds belongs to a running
  send. A copy never recorded is left to its own `mail send` rerun.
- The registry entry is rewritten, seen now, once it is an hour old.

**Turn state** is derived from a thread's records (`mail.turn`): the messages for us are the incoming ones no later
outgoing message answers (`in_reply_to`), the ones waiting are the outgoing ones not answered, and the thread is
closed when its last message closes it. M4 shows it.

## Delivery to workers

A Job's mail reaches the worker running its implementation, design and review stages in two ways, both rendered by
one renderer (`provider_policy/conversation.py`).

**At launch.** The assignment context carries a `conversation` member: every mail post of the Run's Works, grouped by
thread with the other team named, each message with its id, direction, time, header and body. A thread this team
closed with a summary (`mail send --closes`) is delivered from that summary on; a closing message from the other team
shortens nothing. The prompt says plainly that these are messages from another team, not owner guidance or rulings.
Host and worker compose the same prompt, so the bound prompt digest agrees. A held stage gets the conversation at its
next launch, a resumed session at its resume.

**During a turn.** Mail published while the worker runs reaches its inbox as entries of kind `mail.message` (origin
`mail`, naming thread, team and message id); owner posts in the normal thread stay `main.ruling`. The harness
catch-up resumes the same session for entries the turn did not account for, so the message is handled in that
session. The phase-start page leaves out mail already in the conversation.

**Too long.** The bound is measured on exact bytes, never estimated: the worker measures the complete prompt it
assembles for its provider (task, stage, correction, conversation, inbox section and label) and, when the launch
carries mail and that prompt is over 64 KiB, does not launch the provider. Nothing is truncated; the host holds the
Run on the worker's refusal, and status shows DECISION
with the exits that run now: close each thread with a summary (`mail send … --closes --subject … --body-file …`),
offered only where that send would be accepted (this instance's mail set up, else `mail setup`; the other team
registered, else the other team runs `mail setup` on its instance), and `job cancel J --run R`; the cancelled Run
then offers `job replace-run` and `job finish` as any cancelled Run does. The worker places the conversation inline
in its turn's prompt. A prompt too long for one provider argument (more than 128 KiB, mail or not) travels on the
provider's standard input instead (Claude `--print` with no prompt operand, Codex `exec -`); nothing is refused for
its length. A turn with no mail is composed exactly as before.

**No false READY.** Holding the mailbox's intake lock (the one `mail receive` and the serving manager's intake take,
so no message is received in between) from just before the delivery review's verdict is recorded until it is,
every post the Job holds is published to the Run and the Authority position is recorded with the verdict as the
cutoff, once; status, integration and a recovery compare each message's Authority position with that recorded
cutoff and never look again. With no mail set up nothing is received, no lock is taken and nothing holds the Run;
mail set up but unusable holds the acceptance until `mail setup` repairs it. Every message recorded before the acceptance
committed is up to the cutoff and holds READY FOR INTEGRATION until it is settled by name: a launch of the Run
delivered it (its id is in the delivered conversation), the worker's catch-up report names the inbox entry that
carries it, or the owner settles it. Nothing else settles a message: no closing message in either direction, no
later message, no reply, no summary. Mail recorded after the cutoff, whatever the ending's cleanup or a recovery
does later, goes to the Job's next Run. While held, status shows DECISION and the accepted candidate is refused
(`job finish`, integration recording) with exits: `mail settle` per message, and `job replace-run W --expect-run R …`
only while that command would admit the Run (the Run is the current selection; the new Run gets the messages at
launch). While a replacement is in progress the Run stays held and DECISION, names the replacement Run, and offers
only `mail settle`; settling the last message does not make it READY while the replacement is pending (integration
still refuses it): it stays DECISION and offers `job withdraw-replacement` until the replacement is admitted. Once
the replacement supersedes it, the Run owes nothing:

    baton mail settle MSG --instance I --job J --reason "handled by phone" --request-id <uuid>

`mail settle` records an owner post `baton.mail-settle/1` in the message's thread and settles that one message for
every Run of the Job; nothing else is published or settled. A rerun with the same request id is a replay; the same id
with different operands is refused.

## The format

### The envelope, `baton.mail/1`

The file is canonical JSON: sorted keys, no insignificant whitespace, UTF-8 text unescaped. The member set is
closed, and a duplicate member is refused.

| Member | Value |
| --- | --- |
| `schema` | `baton.mail/1` |
| `message_id`, `thread_id` | lowercase UUIDv4 |
| `in_reply_to` | list of 0-16 distinct message ids |
| `from` | `{team, job}`, where `job` is the sender's conversation Job or null |
| `to` | `{team}` |
| `subject` | one line, 1-200 characters and at most 360 bytes of UTF-8 |
| `regarding` | list of at most 8 distinct `{team, job}` |
| `closes` | `true`, present only when the message closes the thread |
| `created_at` | UTC time, `YYYY-MM-DDTHH:MM:SS.mmmZ` |
| `body` | nonblank text, at most 14 800 bytes of UTF-8 |

A team name follows the project-name rule. A Job reference is 1-64 letters, digits, `.`, `_` or `-`.

**Identities.** Every identity is derived from the request id (`authority.identity.derived`, the one derivation
`job load` also uses):
- the message id is `derived(request id, "mail")`;
- a new thread is `derived(request id, "thread")`;
- a captured Job's operation is `derived(request id, "capture")`.

The first message of a thread has `in_reply_to: []`. Every reply copies `thread_id` unchanged.

### The post

Each message is one Work discussion post in the thread `mail-<thread_id>` (41 characters), laid out as:
1. line 1, the record: canonical JSON of at most 1 024 bytes, with members `schema` (`baton.mail-post/1`),
   `message_id`, `thread_id`, `dir` (`in` or `out`), `team` (the other side), `in_reply_to`, `closes` and
   `created_at`;
2. a header of at most 512 bytes: `Subject: S` and `From A to B`;
3. a blank line;
4. the body.

The largest message is at most 16 339 bytes, inside the 16 384-byte post bound.

**Classification.** A post is mail only when it is in a `mail-*` thread and its line 1 is a valid record of that
thread. Anything else is ordinary discussion.

**Reserved thread names.** Names starting with `mail-` or `mailr-` (the later receipts) belong to `mail` commands.
`job thread open` and `job thread post` refuse them, naming `mail send --job J`, so owner guidance can never be read
as mail.

### The registry entry and the configuration

- `<registry>/<team>.json` (`baton.mail-registry/1`) holds `{schema, team, mailbox, reads, instance, seen_at}`.
  - `reads` lists the formats the team reads.
  - `instance` is the instance.json reached through the team name (`<folder>/<team>/instance/instance.json`), so it
    stays right across a move. An instance without a team name records its own instance.json.
- `<instance>/config/mail.json` (`baton.mail-config/1`) holds `{schema, team, registry, mailbox, project}`.

Both files are mode 0600 and replaced atomically (`durable.replace`).

### The mailbox

```
<mailbox>/new/        other teams publish here
<mailbox>/done/       recorded on a conversation Job
<mailbox>/bad/        invalid, with <id>.reason
<mailbox>/outgoing/   this team's messages, written before publication
<mailbox>/sent/       after publication
<mailbox>/receipts/   receipts other teams publish to this team (later)
```

Rules for every mailbox:
- **Private.** The mailbox and each of its directories is reached through no link, owned by this user, mode 0700.
  This is the one owned-path check, `provider_policy.home.private_directory`.
- **Writing.** A message file is mode 0600 and written with `durable.create`, so it is published once and never
  replaced.
- **Ownership.** Only the owning instance reads its mailbox. Other teams only publish into it.

## What comes later

- **M4, display.** The status `mail` member, details, the Jobs list `MAIL` column and the "for us" filter.
- **Later.** Transition receipts and the worker outbox.
