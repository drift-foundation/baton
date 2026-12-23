"""04S S3/S4 (owner approval 2026-12-15): grow, shrink and check an INSTALLED pool.

`pool add-worker W --instance I --request-id O` performs, in one command, the
"Add or remove a subscription" runbook of STACK.md that an operator used to
type by hand: compose the worker with this build (S3 defaults, below), append
it to a copy of the instance's `install-inputs.json` with `pool_generation`
raised by one, hold the copy to `pool check`'s faults, and apply it with the
existing one-operand `instance bootstrap` repeat (route handlers, sources,
prerequisite roots and the kept install document). `pool remove-worker` is
the same path with one worker dropped. No role is required of a pool (owner
2026-12-15): each worker is installed on its own, and `pool check --instance`
reports a role no worker serves as readiness. Nothing here is a second owner:

  composition       `pool.composed` (every rule of `compose-worker`);
  the pool change   `bootstrap.held` / `credential_preflight` / `pool_change_faults`;
  applying it       `bootstrap.main` (the one-operand repeat), in process;
  image facts       `worker_image_install.read` of the INSTALLATION's record
                    (`pool install-images --state DIR`), held to the release
                    copy beside the instance runtime when there is one;
  accounts          `account_command.Context` (the registry `account add` wrote).

THE S3 DEFAULTS, each overridable by its explicit operand:

  --participant       worker.<W>;
  --credential        <provider>=operator-file:<ACCOUNT>, provider from ACCOUNT;
  --credential-sources the instance registry `account add` writes;
  image, CLI build,   the provider's entry of `<DIR>/worker-images.json`, DIR
  verifier layout     from `--images DIR` (remembered in config/pool.json);
  --network,          required for the first worker, remembered afterwards;
  --workspace-group
  the task document   `<instance>/config/task.json`, written once from the
                      packaged template and the first worker's --verification
                      (`pool set-verification` names another, config/task-<digest>.json,
                      in config/pool.json);
  the record          `<instance>/config/pool-record/{FINDING,PLAN}.md`, written
                      once, bound as root `baton-instance` (`--record` keeps the
                      repository binding for a development instance).

An instance whose manager or publisher may be running refuses, naming
`instance stop`: the repeat reconfigures what a running manager serves.
`--request-id` (035): a successful request keeps a receipt under
`<instance>/config/pool-requests/`; the same id with the same arguments
replays it and changes nothing, with other arguments it refuses.
"""
import contextlib
import grp
import json
import os
from pathlib import Path
import shlex

from tools import bootstrap
from tools import command_errors
from tools import next_run_bindings

PoolRefusal = bootstrap.BootstrapRefusal

RECEIPTS = "pool-requests"
SETTINGS = "pool.json"
SETTINGS_SCHEMA = "baton.v12.pool-settings/1"
TASK = "task.json"
TASK_ID = "instance-task"
RECORD_DIRECTORY = "config/pool-record"
RECORD_ROOT = "baton-instance"
APPLIED_ROLES = ("implementation", "review")
TASK_INSTRUCTIONS = ("Each Job replaces these instructions with its own statement, acceptance criteria and scope; "
                     "this is the instance's installed task document (written by `pool add-worker`).")


def _line(*words):
    """07Z: a command named in prose -- the EXACT words, built by `pool.template` (the one builder of a printed pool
    command, whose fill labels a template) and rendered by `command_errors.named`. No caller quotes a word."""
    from tools import pool
    return command_errors.named(*pool.template(words))


def _fresh():
    """07Z: a printed retry's request id -- fresh, so it runs as shown (`command_line.fresh_request_id`)."""
    from baton_v12 import command_line
    return command_line.fresh_request_id()


class Instance:
    """One installed instance, read through its selector."""

    def __init__(self, selector):
        from tools import instance

        self.selector = os.path.abspath(selector)
        held = self.held = instance.read(self.selector)
        self.destination = Path(held["destination"])
        self.places = instance.layout(self.destination)
        self.state = held["state"]
        self.config = self.destination / "config"

    def inputs(self):
        from tools import pool, stage_execution

        return pool._read(self.places["install_inputs"], stage_execution.MAX_CONFIG_BYTES,
                          "the instance's install-inputs document")

    def deployment(self):
        from tools import pool

        return pool.read_configuration(self.places["deployment"])

    def stopped(self, verb):
        from tools import instance, stack
        from baton_v12.worker_manager.integration_retirement import _exit

        for name in stack.PROCESSES:
            held = stack.ownership(stack.read_record(self.state, name))
            if held in (stack.LIVE, stack.UNKNOWN):
                # 07Z: the instance's own lifecycle commands (`instance.lifecycle_argv`, by its channel), naming it as
                # the operator did.
                refusal = PoolRefusal(
                    "the " + name + " of this instance is " + held + ", and `pool " + verb + "` reconfigures what it "
                    "serves: stop it, rerun this command, then start it again. Nothing was changed.")
                lifecycle = lambda step: instance.lifecycle_argv(  # noqa: E731
                    self.places, step, instance.channel(self.held), self.held.get("identity"), self.selector)
                refusal.exits = [_exit("stop", lifecycle("stop"), "stop the instance"),
                                 _exit("then", lifecycle("start"), "start it again after this command")]
                raise refusal

    def settings(self):
        return settings_of(self.destination)

    def keep_settings(self, settings):
        from tools import account_command

        self.config.mkdir(mode=0o700, parents=True, exist_ok=True)
        account_command._publish_private(self.config / SETTINGS, dict(settings, schema=SETTINGS_SCHEMA))


def settings_of(destination):
    """The pool settings (`config/pool.json`) of the instance at `destination`; {} when it has none. 07V: the one
    reader, `Instance.settings` and a Job's creation (`candidate_cap_of`) alike."""
    place = Path(destination) / "config" / SETTINGS
    try:
        held = json.loads(place.read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as failure:
        raise PoolRefusal(str(place) + " is not readable as this instance's pool settings ("
                          + type(failure).__name__ + "); move it aside and name --images, --network and "
                          "--workspace-group again. Nothing was changed.")
    if type(held) is not dict or held.get("schema") != SETTINGS_SCHEMA:
        raise PoolRefusal(str(place) + " is not a " + SETTINGS_SCHEMA + " document; move it aside and name "
                          "--images, --network and --workspace-group again. Nothing was changed.")
    return held


# -- S3: the defaults ---------------------------------------------------------


def _images(instance, directory, provider):
    """(reference, digest, cli_build, marker) of `provider` from the installation's image record."""
    from tools import worker_image_install as images

    place = Path(directory) / images.RECORD
    try:
        record = images.read(place)
    except images.InstallRefusal as refusal:
        raise PoolRefusal(str(refusal) + "; rebuild the record with "
                          + _line("pool", "install-images", "--request-id", _fresh(), "--state", str(directory))
                          + ". Nothing was changed.")
    if record is None:
        raise PoolRefusal(
            "there is no worker-image record at " + str(place) + "; build this machine's images from the unpacked "
            "release with " + _line("pool", "install-images", "--request-id", _fresh(), "--state", str(directory))
            + " and rerun. Nothing was changed.")
    entry = record["providers"].get(provider)
    if entry is None or entry["digest"] is None:
        raise PoolRefusal(
            str(place) + " records no built " + provider + " image; rerun "
            + _line("pool", "install-images", "--request-id", _fresh(), "--state", str(directory))
            + " from the unpacked release. Nothing was changed.")
    # THE RELEASE COPY beside this instance's runtime names the context the runtime was released with; an
    # installation record of another release would pair this manager with another release's workers.
    try:
        shipped = images.read(Path(instance.places["distro"]) / images.RECORD)
    except images.InstallRefusal:
        shipped = None
    if shipped is not None:
        same = shipped["context_sha256"] == record["context_sha256"]
        theirs = shipped["providers"].get(provider) or {}
        if not same or any(theirs.get(name) != entry[name] for name in ("cli_build", "marker")):
            raise PoolRefusal(
                str(place) + " records the images of worker-context " + record["context_sha256"][:16]
                + ", and this instance's runtime was released with " + shipped["context_sha256"][:16] + " ("
                + instance.places["distro"] + "/" + images.RECORD + "); install the images of THIS release with "
                + _line("pool", "install-images", "--request-id", _fresh(), "--state", "<new state directory>")
                + " from its unpacked tarball, and name that directory with --images. Nothing was changed.")
    return entry["reference"], entry["digest"], entry["cli_build"], entry["marker"]


def _group(value):
    """A positive workspace group id, from an id or a name; never gid 0 or the caller's primary group."""
    recipe = ("create a dedicated group, e.g. `sudo groupadd baton-workspace && sudo usermod -aG baton-workspace "
              "$USER` (then log in again), and name it with --workspace-group baton-workspace")
    if type(value) is int or str(value).isdigit():
        gid = int(value)
    else:
        try:
            gid = grp.getgrnam(str(value)).gr_gid
        except KeyError:
            raise PoolRefusal("there is no group named " + repr(value) + " on this host; " + recipe
                              + ". Nothing was changed.")
    if gid == 0 or gid == os.getgid():
        raise PoolRefusal("workspace group " + str(gid) + " is " + ("root's" if gid == 0 else "your primary group")
                          + "; workspaces are shared with the worker containers through a dedicated group, so "
                          + recipe + ". Nothing was changed.")
    return gid


def _inherited(document, member):
    """The value every provider worker already configured agrees on, or None."""
    found = {json.dumps(one["deployment"].get(member)) for one in bootstrap.workers_of(document)
             if type(one) is dict and type(one.get("deployment")) is dict
             and one.get("role") != bootstrap.PUBLICATION_ROLE and one["deployment"].get(member) is not None}
    return json.loads(found.pop()) if len(found) == 1 else None


def _target_head(instance, document, runner):
    target = os.path.join(instance.places["repository"], "target.git")
    if os.path.isdir(target):
        try:
            said = bootstrap._ran(runner, [bootstrap.REPOSITORY_COMMAND, "-C", target, "rev-parse", "--verify",
                                           "--quiet", "HEAD^{commit}"], "reading the target's head")
        except PoolRefusal:
            said = ""
        if len(said) == 40 and all(one in "0123456789abcdef" for one in said):
            return said
    base = document.get("line_declared_base")
    if type(base) is str and base:
        return base
    from tools import instance_name
    raise PoolRefusal(
        "this instance has no target repository to take the task document's declared base from (it was installed "
        "with --no-repositories); install one with `" + instance_name.form(instance_name.INSTALLER_COMMAND)[1] + "`. Nothing was changed.")


def _task(instance, document, verification, runner):
    """The instance's installed task document: written once, by the first worker that names --verification."""
    from tools import single_worker

    place, raw, held, settled = _default_task(instance)
    if raw is not None:
        if not settled:
            raise _unsettled(instance, held)
        if verification is not None:
            if held.get("verification") != shlex.split(verification):
                raise _refusal(
                    "this instance's default verification is " + shlex.join(held.get("verification") or [])
                    + " (" + str(place) + "); every worker shares it, so omit --verification here (each Job may "
                    "select its own with `job create --verification`), or change the default first.",
                    ("fix", _set_words(instance, verification), "change the instance's default verification"))
        return str(place), None
    if not verification:
        raise PoolRefusal(
            "this is the instance's first worker, and it writes the instance's task document " + str(place)
            + " from --verification: the command each Job's candidate is verified with by default, e.g. "
            "--verification 'sh tests/verify.sh'. Nothing was changed.")
    words = shlex.split(verification)
    if not words:
        raise PoolRefusal("--verification names a command; this is " + repr(verification) + ". Nothing was changed.")
    task = {"schema": "baton.dogfood-task/2", "task_id": TASK_ID, "instructions": TASK_INSTRUCTIONS,
            "source_root": single_worker.SOURCE_DESTINATION, "source_profile": "git-line",
            "declared_base": _target_head(instance, document, runner), "verification": words}
    return str(place), (json.dumps(task, sort_keys=True) + "\n").encode("utf-8")


def _record(instance):
    """The instance-owned record a release instance's workers are bound to: written once, never rewritten."""
    directory = instance.destination / RECORD_DIRECTORY
    wanted = {"FINDING.md": "# Pool record\n\nThe durable record this instance's workers are bound to; "
                            "written once by `pool add-worker` (Job 04S). Do not edit.\n",
              "PLAN.md": "# Plan\n\nJobs of this instance carry their own statement, acceptance and scope.\n"}
    return directory, {name: text for name, text in wanted.items() if not (directory / name).exists()}


def _routed(document, amended):
    """07U: a handoff-capable template's Run is prepared only on an instance naming its native handoff routing (who
    an implementer's question goes to, and who decides what that reviewer cannot). A pool change keeps it pointed at
    a configured review worker: an instance naming none, or naming a reviewer no longer configured, is given the first
    configured reviewer, decisions going to the one it named or else to `owner_participant`. Answers the routing
    recorded into `amended`, or None (unchanged)."""
    name = bootstrap.ROUTING[0]
    reviewers = [one["participant"] for one in bootstrap.workers_of(amended)
                 if type(one) is dict and one.get("role") == "review" and one.get("participant")]
    held = document.get(name) if type(document.get(name)) is dict else {}
    owner = held.get("decision_recipient") or document.get("owner_participant")
    if not reviewers or not owner or held.get("reviewer") in reviewers:
        return None
    amended[name] = {"reviewer": reviewers[0], "decision_recipient": owner}
    return amended[name]


def _routing_line(routing):
    return ("routing   questions to " + routing["reviewer"] + ", decisions to " + routing["decision_recipient"]
            + " (recorded as this instance's native handoff routing)")


def composition(instance, worker_id, args, document, settings, runner):
    """The worker `pool add-worker` would add, and the instance files its defaults would write first."""
    from tools import account_command, pool
    from baton_v12 import provider_policy

    role = args.role
    if role is None:
        raise PoolRefusal("name the worker's role: --role implementation or --role review (or add a precomposed "
                          "document with --worker DOC). Nothing was changed.")
    if role not in APPLIED_ROLES:
        raise PoolRefusal(
            "`pool add-worker` composes " + " and ".join(APPLIED_ROLES) + " workers; a " + str(role) + " worker is "
            "composed into a document first (no complete compose command can be printed: its image, credentials, task "
            "document and record are the owner's choice, and " + _line("pool", "compose-worker", "--help") + " lists "
            "them), then added with " + _line(*pool.add_worker_words(None, instance.selector, worker_id=worker_id))
            + ", <document> being the file compose-worker wrote (--into). Nothing "
            "was changed.")
    next_run_bindings.provider_choice(role, {"provider": args.account, "reported_identity": args.reported_identity,
                                             "requested_model": args.model, "reasoning_level": args.reasoning_level},
                                      PoolRefusal)
    accounts = account_command.Context(instance.selector)
    if args.account not in accounts.registered():
        raise PoolRefusal(
            args.account + " is not registered with this instance; register it (it logs in only if needed) with "
            + _line("account", "add", args.account, "--instance", instance.selector, "--request-id", _fresh())
            + " and rerun. Nothing was changed.")
    provider = args.account.split("-", 1)[0]
    # 05C (SCH-3b/SCH-3c): every worker names its model, which the model
    # catalog must know; its identity and tier come from the catalog.
    level = args.reasoning_level
    _catalogued(args.model, instance, provider, level, again=_rerun(worker_id, instance, args, level))
    explicit = [args.image_reference, args.image_digest, args.cli_build]
    images = args.images or settings.get("images")
    if any(explicit):
        if not all(explicit) or not (args.verifier_layout or args.legacy_verifier_layout):
            raise PoolRefusal("an explicit image is named whole: --image-reference, --image-digest, --cli-build and "
                              "one of --verifier-layout MARKER or --legacy-verifier-layout. Nothing was changed.")
        reference, digest, cli_build = explicit
        marker = None if args.legacy_verifier_layout else pool._read(
            args.verifier_layout, pool._MAX_MARKER_BYTES, "the selected image's verifier-layout marker")
    elif images:
        reference, digest, cli_build, marker = _images(instance, os.path.abspath(images), provider)
    else:
        raise PoolRefusal(
            "this instance has no worker-image record selected. Build this machine's images from the unpacked "
            "release with " + _line("pool", "install-images", "--request-id", _fresh(), "--state", "<dir>")
            + " and name that directory with --images <dir> (remembered for later workers), or name "
            "--image-reference, --image-digest, --cli-build and --verifier-layout explicitly. Nothing was changed.")
    network = args.network or settings.get("network") or _inherited(document, "network")
    group = args.workspace_group or settings.get("workspace_group") or _inherited(document, "workspace_group")
    if not network or group is None:
        raise PoolRefusal(
            "the first worker names the host's worker network and workspace group: --network <docker network> "
            "and --workspace-group <group name or id> (INSTALL.md, Prerequisites); later workers inherit "
            "them. Nothing was changed.")
    group = _group(group)
    participant = args.participant or "worker." + worker_id
    task_place, task_bytes = _task(instance, document, args.verification, runner)
    writes = {}
    if task_bytes is not None:
        writes[task_place] = task_bytes
    if args.record:
        record_path, checkout, record_root = args.record, args.checkout, "baton-repository"
    else:
        directory, missing = _record(instance)
        writes.update({str(directory / name): text.encode("utf-8") for name, text in missing.items()})
        record_path, checkout, record_root = RECORD_DIRECTORY, str(instance.destination), RECORD_ROOT
    selection = {"provider": provider, "requested_model": args.model, "reported_identity": args.reported_identity,
                 "cli_build": cli_build, **({"reasoning_level": level} if level else {})}
    selected = {"role": role, "participant": participant, "account": args.account, "image_reference": reference,
                "image_digest": digest, "cli_build": cli_build, "network": network, "workspace_group": group,
                "task_document": task_place, "record": record_path, "record_root": record_root,
                "layout": "legacy" if marker is None else "trusted"}
    return selected, writes, dict(
        worker_id=worker_id, role=role, participant=participant, image_reference=reference, image_digest=digest,
        cli_build=cli_build, network=network, credential_sources=str(accounts.registry),
        credentials=[provider_policy.credential_slot(provider) + "=operator-file:" + args.account],
        workspace_group=group, task_document=task_place, record_path=record_path, checkout=checkout,
        record_root=record_root, verifier_layout=marker, legacy_layout=marker is None,
        provider_selection=selection, template_version=pool.named_template(args.template),
        resource_bounds=_caps(getattr(args, "cpus", None), getattr(args, "memory", None))), {"images": images and os.path.abspath(images), "network": network,
                                        "workspace_group": group}


@contextlib.contextmanager
def _publication(instance):
    """THE ONE PUBLICATION GUARD of a pool change that rewrites worker configuration (`set-verification`, 099:
    `set-resources`): one writer at a time, refused while a runtime upgrade, policy transition or image upgrade is
    pending (`DeploymentBinding._publishing`), the refusal naming that pending command's retry."""
    from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding
    try:
        with DeploymentBinding(instance.destination)._publishing():
            yield
    except BindingRefusal as refused:
        failure = PoolRefusal(str(refused) + "; then rerun this command. Nothing was changed.")
        failure.exits = getattr(refused, "exits", None)
        raise failure from refused


def _caps(cpus, memory, base=None):
    """099: --cpus / --memory over `base` (`worker_resources.DEFAULT` for a new worker), through the one parser."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import worker_resources
    try:
        return worker_resources.parsed(cpus, memory, base)
    except ContractRefusal as refusal:
        raise PoolRefusal(str(refusal) + ". Nothing was changed.") from refusal


# -- S4: applying a pool change ---------------------------------------------------


def _checked(document):
    """`pool check`'s faults of an amended install document; refuses naming each."""
    try:
        bootstrap.credential_preflight(document)
        held = bootstrap.held(bootstrap.without_installer_members(document))
        faults = bootstrap.pool_change_faults(held)
    except PoolRefusal as refusal:
        raise PoolRefusal("this pool change would be refused: " + str(refusal) + " Nothing was changed.")
    if faults:
        raise PoolRefusal("this pool change would be refused: " + "; ".join(faults) + ". Nothing was changed.")


def _write_new(place, body):
    place = Path(place)
    place.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    temporary = str(place) + ".partial-" + str(os.getpid())
    with open(temporary, "wb") as writing:
        writing.write(body)
        writing.flush()
        os.fsync(writing.fileno())
    os.chmod(temporary, 0o644)
    os.replace(temporary, place)


def _applied(instance, amended, stream, runner):
    """The one-operand `instance bootstrap` repeat over the amended document; its code."""
    pending = instance.config / "pool-inputs.pending.json"
    instance.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_new(pending, (json.dumps(amended, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    try:
        # 07R (P5): the repeat records the workspace group (`bootstrap.record_after_repeat`) under the admission
        # every caller of `_applied` holds (`_admitted`), which `holds_admission=True` claims.
        return bootstrap.main(["--inputs", str(pending)], stream=stream, runner=runner, holds_admission=True)
    finally:
        pending.unlink(missing_ok=True)


def _missing_roles(workers):
    """The implementation/review roles no configured worker serves (readiness only, owner 2026-12-15)."""
    present = {one.get("role") for one in workers if type(one) is dict}
    return [role for role in APPLIED_ROLES if role not in present]


def _add_line(instance, role):
    from tools import pool
    return _line(*pool.add_worker_words(role, instance.selector))


# 05Q: the add-worker operands a rerun repeats, in the parser's order.
_RERUN = (("--role", "role"), ("--account", "account"), ("--images", "images"), ("--network", "network"),
          ("--workspace-group", "workspace_group"), ("--verification", "verification"), ("--model", "model"),
          ("--reported-identity", "reported_identity"), ("--participant", "participant"),
          ("--image-reference", "image_reference"), ("--image-digest", "image_digest"), ("--cli-build", "cli_build"),
          ("--verifier-layout", "verifier_layout"), ("--record", "record"), ("--checkout", "checkout"),
          ("--template", "template"), ("--cpus", "cpus"), ("--memory", "memory"))


def _rerun(worker_id, instance, args, level):
    """05Q: the words of the same `pool add-worker` with a fresh request id and `level` (07Z: carried as an exit, so
    a long one is never cut)."""
    words = ["pool", "add-worker", worker_id, "--instance", instance.selector, "--request-id", _fresh()]
    for flag, name in _RERUN:
        if getattr(args, name, None) is not None:
            words += [flag, str(getattr(args, name))]
    if getattr(args, "legacy_verifier_layout", False):
        words.append("--legacy-verifier-layout")
    return [*words, *(["--reasoning-level", level] if level else [])]


def _catalogued(model, instance, provider, level=None, again=None):
    """05C: refuse a model the instance's model catalog (the release's plus its
    overlay) does not know, naming the overlay entry to add, or whose entry
    names another vendor than the release's for its provider (round 2).
    06D: the level itself is never checked here (the CLI is its authority).
    084T: the catalog places no tier, so nothing is noted about one; None."""
    from baton_v12.job_manager import model_catalog
    try:
        catalog = model_catalog.for_instance(instance.destination)
        if model_catalog.resolve(provider, model, catalog) is None:
            message = ("model " + repr(model) + " is not in the model catalog, so its vendor and family are unknown: " + model_catalog.unknown_model_fix(
                           model, instance.destination,
                           then="run the command below" if again else "rerun this command with a fresh --request-id"))
            if again:
                raise _refusal(message + ".", ("again", again, "add the worker once the catalog knows its model"))
            raise PoolRefusal(message + ". Nothing was changed.")
    except model_catalog.CatalogRefusal as refusal:
        raise PoolRefusal(str(refusal) + ". Nothing was changed.")
    return None


def _no_compose_line(place, level):
    """05Q (review r2): a precomposed worker document does not record the
    `pool compose-worker` operands that wrote it, so no complete command can
    be printed for recomposing it; this says so plainly and names the one
    operand to change (`level`; None: drop it)."""
    return ("recompose " + place + " (no complete command can be printed here: the document does not record the "
            + _line("pool", "compose-worker") + " operands that wrote it, so run your own compose-worker command "
            "line again, " + ("with " + level if level else "leaving out --reasoning-level")
            + " and --into a new file, and name that file as --worker)")


def add_worker(selector, worker_id, args, *, stream, runner=None):
    """07R (P5): under `stack.admission` from the stopped check through the repeat, which records the workspace
    group (`bootstrap.record_after_repeat`), so no start (which takes the same lock) comes between them."""
    return _admitted(selector, _add_worker, worker_id, args, stream=stream, runner=runner)


def _admitted(selector, change, *operands, **named):
    """07R (review r3): EVERY pool change that applies through `_applied` runs under `stack.admission` from its
    stopped check through the repeat -- the lock `_applied`'s `holds_admission=True` claims. A lock not taken in
    time refuses, naming the holder's `status`, with nothing changed."""
    import contextlib
    from tools import stack

    instance = Instance(selector)
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(stack.admission(Path(instance.state)))
        except stack.StackRefusal as refusal:
            raise PoolRefusal(str(refusal) + " Nothing was changed; run this same command again once it is "
                              "released.") from refusal
        return change(instance, *operands, **named)


def _add_worker(instance, worker_id, args, *, stream, runner=None):
    from tools import pool

    from baton_v12.job_manager import templates
    instance.stopped("add-worker")
    _settled(instance)
    bootstrap._safe_name(worker_id)
    document = instance.inputs()
    configured = [one for one in bootstrap.workers_of(document) if type(one) is dict and one.get("worker_id") == worker_id]
    sized = [flag for flag, name in _RERUN if name in ("cpus", "memory") and getattr(args, name, None) is not None]
    if configured and sized:
        # 099: a configured worker's caps change in place, every other selection kept.
        raise _refusal("worker " + repr(worker_id) + " is already configured in this instance; its caps change in "
                       "place with `pool set-resources` (the command below), every other selection kept.",
                       ("fix", _resize_words(instance, worker_id, args.cpus, args.memory), "change its caps"))
    if args.worker and sized:
        from baton_v12 import command_line
        raise _refusal("--cpus and --memory compose a worker, and " + command_line.operand("--worker", args.worker) + " is already composed "
                       "with its own caps. Add it as composed, then change its caps in place (the commands below).",
                       ("add", pool.add_worker_words(None, instance.selector, getattr(args, "template", None)
                                                     or "<template>", worker_id=worker_id, document=args.worker),
                        "add it as composed"),
                       ("then", _resize_words(instance, worker_id, args.cpus, args.memory), "then change its caps"))
    if configured:
        if args.worker or any(getattr(args, name, None) for flag, name in _RERUN if flag not in ("--template", "--checkout")) \
                or getattr(args, "legacy_verifier_layout", False):
            # 07U: the in-place rebuild takes no selection but its template (and a level a worker lacks; 080: the
            # checkout a repository record is read from); the commands are carried as data (`pool.rebuild_exit`).
            refusal = PoolRefusal(
                "worker " + repr(worker_id) + " is already configured in this instance; rebuild it in place for a "
                "template naming no other option but --reasoning-level and, for a repository record, --checkout "
                "(every selection it was composed with is kept), or remove it first (the commands below), or "
                "choose another worker id. Nothing was changed.")
            from baton_v12.worker_manager.integration_retirement import _exit
            remove, fill = pool.template(["pool", "remove-worker", worker_id, "--instance", instance.selector,
                                          "--request-id", _fresh()])
            refusal.exits = [pool.rebuild_exit(configured[0], instance.selector, "<template>"),
                             _exit("Remove " + worker_id, remove, "or remove it first", fill)]
            raise refusal
        return _rebuilt(instance, worker_id, getattr(args, "template", None), document,
                        getattr(args, "reasoning_level", None), getattr(args, "checkout", None), stream=stream,
                        runner=runner)
    settings = instance.settings()
    writes = {}
    if args.worker and getattr(args, "reasoning_level", None) is not None:
        # 05Q: a precomposed worker already names its level (or none).
        raise _refusal("--reasoning-level composes a worker, and --worker " + args.worker + " is already composed "
                       "with its own level (or none). To add it as composed, run the command below. To change its level, "
                       + _no_compose_line(args.worker, "--reasoning-level " + shlex.quote(args.reasoning_level))
                       + ", then run that add-worker command.",
                       ("add", pool.add_worker_words(None, instance.selector, getattr(args, "template", None)
                                                     or "<template>", worker_id=worker_id, document=args.worker),
                        "add it as composed"))
    if args.worker:
        worker = pool.read_worker(args.worker)
        if worker["worker_id"] != worker_id:
            raise PoolRefusal(args.worker + " is worker " + repr(worker["worker_id"]) + ", not " + repr(worker_id)
                              + "; name the same id. Nothing was changed.")
        # 07Y: a precomposed worker whose task is the instance's but for its verification shares the default.
        place, raw, task, _unused = _default_task(instance)
        if raw is not None and _task_of(worker) == {key: value for key, value in task.items() if key != "verification"}:
            worker = _onto(worker, place, raw)
        remembered = None
        try:
            next_run_bindings.provider_choice(worker.get("role"), ((worker.get("deployment") or {})
                                                                   .get("provider_contract") or {}).get("selection"), PoolRefusal)
        except PoolRefusal as refusal:
            # 06D: a sealed document is recomposed, by the one template.
            refusal.exits = [pool.recompose_template(worker, instance.places["deployment"], instance.selector)]
            raise
        # 07U: a precomposed worker is added naming the template it was composed for, like every other.
        composed = pool.composed_for(worker)
        if composed != pool.named_template(getattr(args, "template", None)):
            refusal = PoolRefusal(args.worker + " was composed for " + templates.short_name(composed) + ", not "
                                  + args.template + "; compose it for " + args.template + " with `pool compose-worker "
                                  "--template " + args.template + "`, or add it as composed (the command below). "
                                  "Nothing was changed.")
            from baton_v12.worker_manager.integration_retirement import _exit
            argv, fill = pool.template(pool.add_worker_words(None, instance.selector, composed, worker_id=worker_id,
                                                             document=args.worker))
            refusal.exits = [_exit("Add " + worker_id + " as composed", argv, "add it for the template it was composed for", fill)]
            raise refusal
    else:
        _selected, writes, composing, remembered = composition(instance, worker_id, args, document, settings,
                                                               runner)
        # THE FILES THE DEFAULTS NAME exist before composition reads them; each is written only when absent,
        # and nothing else of the instance changes until the amended document has passed `pool check`.
        for place, body in writes.items():
            _write_new(place, body)
        try:
            worker = pool.composed(instance.deployment(), **composing)["worker"]
        except PoolRefusal:
            for place in writes:
                Path(place).unlink(missing_ok=True)
            raise
    selected = ((worker.get("deployment") or {}).get("provider_contract") or {}).get("selection") or {}
    if selected.get("requested_model"):
        _catalogued(selected["requested_model"], instance, selected.get("provider"), selected.get("reasoning_level"),
                    again=pool.add_worker_words(None, instance.selector, pool.composed_for(worker),
                                                worker_id=worker_id, document=args.worker)
                    if args.worker else None)
    amended = dict(document, workers=list(bootstrap.workers_of(document)) + [worker],
                   pool_generation=int(document.get("pool_generation") or 1) + 1)
    routing = _routed(document, amended)
    code = None
    try:
        _checked(amended)
        code = _applied(instance, amended, stream, runner)
    finally:
        if code != 0:
            for place in writes:
                Path(place).unlink(missing_ok=True)
    if code != 0:
        return code
    if remembered is not None:
        instance.keep_settings(dict(settings, **{name: value for name, value in remembered.items() if value}))
    deployment = worker["deployment"]
    print("added     " + worker_id + " (" + worker["role"] + ", participant " + worker["participant"] + ")",
          file=stream)
    print("image     " + deployment["image_digest"], file=stream)
    print("task      " + deployment["task_document"], file=stream)
    print("template  " + templates.short_name(pool.composed_for(worker)), file=stream)
    if routing:
        print(_routing_line(routing), file=stream)
    print("generation " + str(instance.inputs().get("pool_generation")) + "; check the pool with "
          + _line("pool", "check", "--instance", instance.selector), file=stream)
    return 0


def _rebuilt(instance, worker_id, template, document, level=None, checkout=None, *, stream, runner=None,
             resource_bounds=None, stages=()):
    """07U: `pool add-worker W --template T` on a configured worker W recomposes it IN PLACE for T from the
    selections its own document records (`pool.recorded_composition`: network, image, verifier layout, participant,
    account, model and level, record, task, policy). Its entry keeps its place and participant, so the instance's
    native handoff routing and everything else that names it are unchanged. `level` (--reasoning-level) is the one
    selection a rebuild may name: a worker composed before levels existed records none (05Q). 080 (review r3 G2):
    its record is read again, like a fresh add's -- the instance's own from the instance, a repository record from
    the `checkout` the rebuild names (required: no old digest is copied).
    099: `pool set-resources` is the same recomposition with new `resource_bounds` and the worker's own template: its
    runtime profile changes, so each live stage of `stages` (`worker_image_upgrade.upgrade_stages`) its old profile
    serves is remapped onto the new one (`worker_image_upgrade.remap_stages`) and keeps its admitted caps."""
    from baton_v12.job_manager import templates
    from tools import pool, worker_image_upgrade
    workers = list(bootstrap.workers_of(document))
    at = next(index for index, one in enumerate(workers) if type(one) is dict and one.get("worker_id") == worker_id)
    composing = pool.recorded_composition(workers[at])
    if pool.repository_bound(workers[at]) != (checkout is not None):
        refusal = PoolRefusal(
            "worker " + repr(worker_id) + "'s record " + str(composing["record_path"]) + (
                " is a repository's, read again from the checkout its rebuild names: add --checkout"
                if checkout is None else " is this instance's own, read again from the instance: drop --checkout")
            + " (the command below). Nothing was changed.")
        refusal.exits = (_exits(("fix", _resize_words(instance, worker_id, None, None, workers[at], resource_bounds),
                                 "change its caps naming the checkout" if checkout is None else "change its caps"))
                         if resource_bounds is not None else
                         [pool.rebuild_exit(workers[at], instance.selector, template or "<template>")])
        raise refusal
    composing["checkout"] = checkout or str(instance.destination)
    if level is not None:
        composing["provider_selection"] = dict(composing["provider_selection"] or {}, reasoning_level=level)
    if resource_bounds is not None:
        composing["resource_bounds"] = resource_bounds
    worker = pool.composed(instance.deployment(), **composing, template_version=template)["worker"]
    amended = dict(document, pool_generation=int(document.get("pool_generation") or 1) + 1)
    if stages:
        remapped = worker_image_upgrade.remap_stages(workers, workers[at], stages,
                                                     dict(document.get("stage_image_upgrades") or {}))
        if remapped:
            amended["stage_image_upgrades"] = remapped
    before, workers[at] = workers[at], worker
    amended["workers"] = workers
    # AND WHAT `pool add-worker` ADDS ITSELF: the native handoff routing, given when the instance names none and an
    # explicitly configured one kept (`_routed`).
    routing = _routed(document, amended)
    _checked(amended)
    code = _applied(instance, amended, stream, runner)
    if code != 0:
        return code
    if resource_bounds is None:
        print("rebuilt   " + worker_id + " (" + worker["role"] + ", participant " + worker["participant"] + ") for "
              + templates.short_name(pool.composed_for(worker)) + "; every other selection it was composed with is kept",
              file=stream)
    else:
        from baton_v12.job_manager import worker_resources
        print("resources " + worker_id + " " + worker_resources.text(worker_resources.of_worker(before)) + " -> "
              + worker_resources.text(resource_bounds) + "; every other selection it was composed with is kept; "
              "attempts already admitted keep the caps they were admitted with", file=stream)
    if routing:
        print(_routing_line(routing), file=stream)
    print("generation " + str(instance.inputs().get("pool_generation")) + "; check the pool with "
          + _line("pool", "check", "--instance", instance.selector), file=stream)
    return 0


def _resize_words(instance, worker_id, cpus, memory, worker=None, caps=None):
    """099: THE `pool set-resources` command for one worker: its --cpus / --memory (`caps` spelled exactly, else the
    words typed, else a placeholder), and `--checkout <checkout>` for a worker bound to a repository record."""
    from tools import pool
    if caps is not None:
        cpus, memory = str(caps["cpu_millis"] / 1000).removesuffix(".0"), str(caps["memory_bytes"])
    return ["pool", "set-resources", worker_id, "--cpus", cpus or "<cpus>", "--memory", memory or "<size>",
            "--instance", instance.selector,
            *(["--checkout", "<checkout>"] if worker is not None and pool.repository_bound(worker) else [])]


def set_resources(selector, worker_id, cpus, memory, checkout=None, *, stream, runner=None):
    """099: under `stack.admission`, like every pool change applied through the bootstrap repeat (`_admitted`)."""
    return _admitted(selector, _set_resources, worker_id, cpus, memory, checkout, stream=stream, runner=runner)


def _set_resources(instance, worker_id, cpus, memory, checkout, *, stream, runner=None):
    """099 (Drift 2026-12-22, owner: a team sets its own caps): one configured worker's CPU and memory caps, changed
    in place like `pool add-worker W --template T` rebuilds it (`_rebuilt`: every other selection kept, its template
    its own) on a stopped instance with no attempt of the worker executing. Its runtime profile changes, so a live
    stage its old profile serves is remapped onto the new one; each Job keeps the caps its phases were admitted with
    (a Job's caps are frozen at admission and resolved against the worker's caps at each launch)."""
    from tools import instance as instances, job_status, pool, runtime_upgrade, worker_image_upgrade
    if cpus is None and memory is None:
        raise _refusal("name the caps to change: --cpus N, --memory SIZE or both.",
                       ("fix", _resize_words(instance, worker_id, None, None), "name both"))
    instance.stopped("set-resources")
    _settled(instance)
    document = instance.inputs()
    found = [one for one in bootstrap.workers_of(document) if type(one) is dict and one.get("worker_id") == worker_id]
    if not found:
        raise _refusal("worker " + repr(worker_id) + " is not configured in this instance; list its workers and "
                       "their caps with the command below.", ("list", ["pool", "check", "--instance",
                                                                        instance.selector], "list the workers"))
    from baton_v12.job_manager import worker_resources
    current = worker_resources.of_worker(found[0])
    wanted = _caps(cpus, memory, current)
    if wanted == current:
        print("unchanged worker " + worker_id + " already has " + worker_resources.text(current), file=stream)
        return 0
    held, stages = instances.read(instance.selector), []
    # NOT DURING A PENDING UPGRADE: its retry compares the configuration it recorded (`_publication`).
    with _publication(instance):
        if os.path.isfile(held["job_store"]):
            # THE DURABLE READ `pool upgrade-image` TAKES: nothing of this worker is, or may be, executing, and the
            # Jobs' stages whose pins the new profile must keep.
            try:
                status = runtime_upgrade._quiet(held, job_status.read, worker_id=worker_id)
                stages = worker_image_upgrade.upgrade_stages(held, status)
            except runtime_upgrade.UpgradeRefusal as refusal:
                raise PoolRefusal(str(refusal)) from refusal
        return _rebuilt(instance, worker_id, pool.composed_for(found[0]), document, None, checkout, stream=stream,
                        runner=runner, resource_bounds=wanted, stages=stages)


def remove_worker(selector, worker_id, *, stream, runner=None):
    return _admitted(selector, _remove_worker, worker_id, stream=stream, runner=runner)


def _remove_worker(instance, worker_id, *, stream, runner=None):
    instance.stopped("remove-worker")
    _settled(instance)
    document = instance.inputs()
    workers = list(bootstrap.workers_of(document))
    kept = [one for one in workers if not (type(one) is dict and one.get("worker_id") == worker_id)]
    if len(kept) == len(workers):
        print("worker " + worker_id + " is not configured in this instance; nothing changed", file=stream)
        return 0
    amended = dict(document, workers=kept, pool_generation=int(document.get("pool_generation") or 1) + 1)
    routing = _routed(document, amended)
    _checked(amended)
    code = _applied(instance, amended, stream, runner)
    if code != 0:
        return code
    print("removed   " + worker_id + "; its source repository and retained history are kept", file=stream)
    if routing:
        print(_routing_line(routing), file=stream)
    print("generation " + str(instance.inputs().get("pool_generation")) + "; check the pool with "
          + _line("pool", "check", "--instance", instance.selector), file=stream)
    return 0


# -- 07Y: the instance's default verification ------------------------------------
#
# ONE OWNER: the default is the `verification` of the instance's task document. config/pool.json names it
# (`task_document`; config/task.json, which the first worker writes, until a change names another); it is the seed
# a future first worker shares, and no worker removal changes it. Every worker whose task is that document but for
# its verification SHARES the default; a worker with a task of its own (a publication or separately composed design
# worker) is left alone. A change never edits a task file: it writes the new document under its content's name
# (never edited, never removed), records it as the seed (intent first), then the same bootstrap repeat recomposes
# every sharing worker onto it (`job_task.compose_task` / `job_task.manifest_for`, the one substitution and the one
# resealing) and carries every worker the deployment holds. "Settled" is: the deployment and the install document
# hold the same workers and every sharing worker names the seed. Until then add-worker and remove-worker refuse,
# naming the same command, which converges from any interrupted step; a repeat with nothing to do changes nothing.


def _exits(*steps):
    """Argv exits, (label, words, text) each, built by `pool.template` (the one builder; it quotes every word) for
    the shared renderer (`command_errors.exit_lines`)."""
    from baton_v12.worker_manager.integration_retirement import _exit
    from tools import pool
    held = []
    for label, words, text in steps:
        command, fill = pool.template(words)
        held.append(_exit(label, command, text, fill))
    return held


def _refusal(message, *steps):
    refusal = PoolRefusal(message + " Nothing was changed.")
    refusal.exits = _exits(*steps)
    return refusal


def _said(stream, label, words, text):
    """A command a success names, through the same builder and renderer as a refusal's."""
    from types import SimpleNamespace
    for line in command_errors.exit_lines(SimpleNamespace(exits=_exits((label, words, text)))):
        print(line, file=stream)


def _set_words(instance, verification):
    return ["pool", "set-verification", "--instance", instance.selector, verification]


def _task_of(worker):
    """A worker's task document, as read by `pool._task_artifact`, without its verification."""
    from tools import pool
    held = json.loads(pool._task_artifact(worker["deployment"]["task_document"])[0])
    held.pop("verification", None)
    return held


def _default_task(instance):
    """(place, raw, task, settled): the instance's task document (None when no worker ever wrote one), its bytes and
    document through `pool._task_artifact`, and whether the configuration has settled on it (above)."""
    from tools import pool

    seed = instance.settings().get("task_document")
    place = Path(seed) if seed else instance.config / TASK
    deployed = [one for one in instance.deployment().get("workers") or [] if type(one) is dict]
    installed = [one for one in bootstrap.workers_of(instance.inputs()) if type(one) is dict]
    if not seed and not place.exists():
        # AN INSTANCE COMPOSED BEFORE THE FIRST add-worker: its implementation/review workers' document, if any.
        named = sorted((one for one in deployed if one.get("role") in APPLIED_ROLES),
                       key=lambda one: (one.get("role") != "implementation", str(one.get("worker_id"))))
        if not named:
            return place, None, None, True
        place = Path(named[0]["deployment"]["task_document"])
    raw, _task_id = pool._task_artifact(place)
    task = json.loads(raw)
    own = dict(task)
    own.pop("verification", None)
    settled = {one.get("worker_id") for one in deployed} == {one.get("worker_id") for one in installed} and all(
        one["deployment"].get("task_document") == str(place) for one in deployed + installed if _task_of(one) == own)
    return place, raw, task, settled


def _onto(worker, place, body):
    """`worker` sharing the default, recomposed onto the task document at `place` holding `body`."""
    from tools import job_task
    return dict(worker, deployment=dict(worker["deployment"], task_document=str(place), input_manifest=job_task.manifest_for(
        worker["deployment"]["input_manifest"], body.decode("utf-8"))))


def _first_worker(instance):
    from tools import pool
    return _refusal("this instance has no default verification yet: its first worker writes it from --verification.",
                    ("fix", [*pool.add_worker_words("implementation", instance.selector), "--images", "<dir>",
                             "--network", "<network>", "--workspace-group", "<group>", "--verification",
                             "git diff --check"], "add the first worker, naming its verification"))


def _unsettled(instance, task):
    return _refusal("the instance's workers have not settled on its default verification (an interrupted "
                    "`pool set-verification`, or a worker only the deployment holds): finish it, then rerun this "
                    "command.", ("fix", _set_words(instance, shlex.join(task.get("verification") or [])),
                                 "settle every worker on the default"))


def _settled(instance):
    """Refuses a pool change while the workers have not settled on the default verification."""
    _place, raw, task, settled = _default_task(instance)
    if raw is not None and not settled:
        raise _unsettled(instance, task)


def show_verification(selector, *, stream):
    """`pool set-verification --instance I` with no CMD: the current default, read-only."""
    instance = Instance(selector)
    place, raw, task, settled = _default_task(instance)
    if raw is None:
        raise _first_worker(instance)
    print("verification " + shlex.join(task.get("verification") or []) + " (" + str(place) + ")", file=stream)
    if not settled:
        raise _unsettled(instance, task)
    return 0


def set_verification(selector, verification, *, stream, runner=None):
    return _admitted(selector, _set_verification, verification, stream=stream, runner=runner)


def _set_verification(instance, verification, *, stream, runner=None):
    from baton_v12.contracts import ContractRefusal, digest_of_bytes
    from tools import job_task, pool

    try:
        words = shlex.split(verification)
    except ValueError as failure:
        words, verification = None, verification + " (" + str(failure) + ")"
    if not words or not all(words):
        # 07Z: an empty word too (CMD `''`): a task's verification is non-empty words (`job_task.compose_task`).
        raise _refusal("CMD names a command, as one string split like a shell line, each word non-empty; this is "
                       + repr(verification) + ".", ("fix", _set_words(instance, "git diff --check"), "set a command (this one needs only "
                                                                                 "git)"))
    place, raw, task, settled = _default_task(instance)
    if raw is None:
        raise _first_worker(instance)
    target, body = place, raw
    if task.get("verification") != words:
        try:
            body = job_task.delivered_bytes(job_task.compose_task(
                raw, task_id=task.get("task_id"), instructions=task.get("instructions"), verification=words))
        except ContractRefusal as refused:
            raise PoolRefusal(str(refused) + ". Nothing was changed.") from refused
        target = instance.config / ("task-" + digest_of_bytes(body).split(":")[-1][:12] + ".json")
    if target == place and settled:
        print("verification " + shlex.join(words) + " is already this instance's default; unchanged", file=stream)
        return 0
    instance.stopped("set-verification")
    with _publication(instance):
        if not target.exists():
            _write_new(target, body)
        elif pool._task_artifact(target)[0] != body:
            raise PoolRefusal(str(target) + " holds other content than the name it carries; move it aside and "
                              "rerun this command. Nothing was changed.")
        document = instance.inputs()
        installed = [one for one in bootstrap.workers_of(document) if type(one) is dict]
        known = {one.get("worker_id") for one in installed}
        # EVERY WORKER: one `compose-worker --admit` put only into the deployment is carried, not dropped.
        carried = installed + [pool.installed_worker(one) for one in instance.deployment().get("workers") or []
                               if one.get("worker_id") not in known]
        own = dict(task)
        own.pop("verification", None)
        workers = [_onto(one, target, body) if _task_of(one) == own else one for one in carried]
        repeat = workers != installed
        amended = dict(document, workers=workers, pool_generation=int(document.get("pool_generation") or 1) + 1)
        if repeat:
            _checked(amended)
        # THE INTENT FIRST: the seed names the new document before any worker does.
        instance.keep_settings(dict(instance.settings(), task_document=str(target)))
        code = _applied(instance, amended, stream, runner) if repeat else 0
    if code != 0:
        return code
    print("verification " + shlex.join(words) + " is the default for Jobs created from now on; Jobs created "
          "earlier keep theirs (" + str(target) + ")", file=stream)
    if repeat:
        print("generation " + str(instance.inputs().get("pool_generation")), file=stream)
    else:
        print("workers   unchanged; no pool generation was raised", file=stream)
    _said(stream, "check", ["pool", "check", "--instance", instance.selector], "check the pool")
    return 0


# -- 07V: the instance's candidate cap ---------------------------------------
#
# Owner ruling 2026-12-19: the implementer's candidate (`proposal`) cap is ONE instance setting, `candidate_cap` in
# the pool settings, set by `pool set-candidate-cap`. It is read when a Job's manifest is composed (`job create`,
# a parked Job's first scheduling): the Job declares it where it is larger than its template's own
# (`role_contract.job_candidate_cap`), keeps it, and its replacement Runs inherit it with the rest of its frozen
# inputs. Workers keep declaring their template's exact outputs and serve every Job, whatever cap it carries.
CANDIDATE_CAP = "candidate_cap"


def candidate_cap_of(destination):
    """The instance's candidate-cap setting, or None (each Job takes its template's own)."""
    return settings_of(destination).get(CANDIDATE_CAP)


def _cap_words(instance, size):
    return ["pool", "set-candidate-cap", "--instance", instance.selector, str(size)]


def _cap_range():
    """(smallest, largest) SIZE: the smallest template's own cap, and what manager custody copies at most."""
    from baton_v12.job_manager import role_contract
    from baton_v12.worker_manager import workspaces
    return role_contract.MAX_OUTPUT_BYTES, workspaces.MAX_BYTES


def _cap_said(instance, cap):
    """THE ONE RENDERING of the setting (`show_candidate_cap`, `set_candidate_cap`): which templates' Jobs take it and
    which keep their own (`role_contract.job_candidate_cap`), and when a Job takes it."""
    from baton_v12.job_manager import role_contract, templates
    raised, kept = [], []
    for version in sorted(templates.TEMPLATES):
        (raised if role_contract.job_candidate_cap(cap, version) else kept).append(
            templates.short_name(version) + " " + str(role_contract.template_candidate_cap(version)) + " bytes")
    if cap is None:
        return "candidate-cap not set: each Job takes its template's own (" + ", ".join(kept) + ")"
    return ("candidate-cap " + str(cap) + " bytes for Jobs on " + (", ".join(one.split(" ")[0] for one in raised)
            or "no template") + ("; " + ", ".join(kept) + " keep their own" if kept else "") + ". A Job takes the "
            "cap in force when it is first scheduled (a parked Job when it is scheduled) and keeps it, for each of "
            "its replacement Runs too (" + str(instance.config / SETTINGS) + ")")


def show_candidate_cap(selector, *, stream):
    """`pool set-candidate-cap --instance I` with no SIZE: the current setting, read-only."""
    instance = Instance(selector)
    print(_cap_said(instance, candidate_cap_of(instance.destination)), file=stream)
    return 0


def set_candidate_cap(selector, size, *, stream):
    instance = Instance(selector)
    low, high = _cap_range()
    if not low <= size <= high:
        raise _refusal("SIZE is the candidate cap in bytes, from " + str(low) + " up to " + str(high) + " (what the "
                       "manager copies of one output at most); this is " + str(size) + ".",
                       ("fix", _cap_words(instance, min(max(size, low), high)), "set a cap in range"))
    if candidate_cap_of(instance.destination) == size:
        print("candidate-cap " + str(size) + " bytes is already this instance's; unchanged", file=stream)
        return 0
    instance.stopped("set-candidate-cap")
    instance.keep_settings(dict(instance.settings(), **{CANDIDATE_CAP: size}))
    print(_cap_said(instance, size), file=stream)
    return 0


# -- 084 (O6, O11): the instance's tier map -----------------------------------
#
# Owner rulings 2026-12-21: per provider, each tier maps to one model@level and the identity the provider reports for
# it (`model_catalog.TIER_MAP` in the pool settings), set per entry by `pool set-tier` with the stack stopped. Any
# model@level is passed through as stated: the model catalog gates none of it and is shown only as a hint. 084T: the
# pool generation freezes it (`stage_execution._pool_with`) and each assignment reads its model@level from there, so
# a change re-derives the configured pool generation (`pool.refresh`) and applies from the next start.


def tier_map_of(destination):
    """The instance's tier map ({} when none is set): the one reader of the setting."""
    from baton_v12.job_manager import model_catalog
    return settings_of(destination).get(model_catalog.TIER_MAP) or {}


def _tier_words(instance, provider, tier, pair=None, identity=None):
    """`pool set-tier` for this instance setting an entry (`pair` given) or removing one (`model_catalog.
    set_tier_argv`, the one spelling)."""
    from baton_v12.job_manager import model_catalog
    return model_catalog.set_tier_argv(provider, tier, pair, identity, instance.selector)


def _tier_said(instance, held, catalog):
    """THE ONE RENDERING of the tier map (`show_tier_map`, `set_tier`), one line per entry with its catalog hint;
    `catalog` is `_hint_catalog`'s (catalog, why it could not be read)."""
    from baton_v12.job_manager import model_catalog
    entries = model_catalog.tier_entries(held)
    if not entries:
        return ["tier map not set: no provider has a model@level for any tier (" + str(instance.config / SETTINGS) + ")"]
    catalog, unread = catalog
    lines = ["tier map (" + str(instance.config / SETTINGS) + "):"]
    for provider, tier, entry in entries:
        known = model_catalog.hint(entry["model"], catalog) if catalog is not None else None
        lines.append("  " + provider + " tier " + str(tier) + "  " + model_catalog.spelled(entry)
                     + "  reported " + entry["reported_identity"]
                     + ("  (catalog: " + known + ")" if known else "  (no catalog hint: " + unread + ")" if unread
                        else "  (not in the model catalog; passed through as stated)"))
    return lines


def _hint_catalog(instance):
    """(the instance's model catalog, None), or (None, why it cannot be read): a hint never refuses (2026-12-21)."""
    from baton_v12.job_manager import model_catalog
    try:
        return model_catalog.for_instance(instance.destination), None
    except model_catalog.CatalogRefusal as refusal:
        return None, "the model catalog is not readable: " + str(refusal)


def show_tier_map(selector, *, stream):
    """`pool set-tier --instance I` with no entry: the current map, read-only."""
    instance = Instance(selector)
    for line in _tier_said(instance, tier_map_of(instance.destination), _hint_catalog(instance)):
        print(line, file=stream)
    _said(stream, "set", _tier_words(instance, "<provider>", "<tier>", "<model>@<level>"), "set or replace an entry")
    return 0


MODELS_SCHEMA = "baton.v12.pool-models/1"
MODELS_NOTE = ("Baton's recommended model choices, a recommendation only: any model@level may be mapped, listed or not "
               "(pool set-tier passes it through as stated); strength and cost are rough hints and place nothing at a "
               "tier; replace <tier> in a command with the tier it should run")


def show_models(selector, *, as_json, stream):
    """097 `pool models --instance I [--json]`, read-only: the release catalog's listed choices (`model_catalog.
    choices`) by provider, each with its `pool set-tier` (tier a placeholder) and the tiers the instance's tier map
    already runs it at."""
    from baton_v12.job_manager import model_catalog
    instance = Instance(selector)
    try:
        catalog = model_catalog.load()
        grouped = model_catalog.choices(catalog)
    except model_catalog.CatalogRefusal as refusal:
        raise PoolRefusal(str(refusal)) from refusal
    held = tier_map_of(instance.destination)
    # (provider, [(row, its pool set-tier words)]): the JSON row carries the argv, the text renders the same words.
    listing = [(provider, [_model_row(instance, held, catalog, choice) for choice in listed]) for provider, listed in grouped]
    if as_json:
        print(json.dumps({"schema": MODELS_SCHEMA, "instance": instance.selector, "note": MODELS_NOTE, "providers": [
            {"provider": provider, "choices": [row for row, _ in rows]} for provider, rows in listing]},
            indent=1, sort_keys=True), file=stream)
        return 0
    print("model choices: " + MODELS_NOTE, file=stream)
    for provider, rows in listing:
        print(provider + ":", file=stream)
        for row, words in rows:
            mapped = row["mapped_tiers"]
            _said(stream, row["pair"], words, "reported " + row["reported_identity"] + ", strength " + row["strength"]
                  + ", cost " + row["cost"] + ("; recommended start" if row["recommended_start"] else "")
                  + ("; mapped at tier " + ", ".join(map(str, mapped)) if mapped else ""))
    return 0


def _model_row(instance, held, catalog, choice):
    """One listed choice for `show_models`: (its row -- the choice, `pair`, `recommended_start`, `mapped_tiers`, the `pool set-tier` argv
    with its `fill` -- and that command's words)."""
    from baton_v12.job_manager import model_catalog
    from tools import pool
    pair = model_catalog.spelled(choice)
    words = _tier_words(instance, choice["provider"], "<tier>", pair, choice["reported_identity"])
    command, fill = pool.template(words)
    return dict(choice, pair=pair, recommended_start=model_catalog.recommended_start(catalog, choice),
                mapped_tiers=model_catalog.mapped_tiers(held, choice), command=command,
                fill=fill), words


def set_tier(selector, provider, tier, pair, identity, *, remove, stream):
    """`pool set-tier PROVIDER TIER MODEL@LEVEL --reported-identity ID` sets (or replaces) one entry;
    `pool set-tier PROVIDER TIER --remove` removes one. Every refusal names the command that runs. Under
    `stack.admission` from the stopped check through the write, so two setters never lose an entry."""
    return _admitted(selector, _set_tier, provider, tier, pair, identity, remove=remove, stream=stream)


def _set_tier(instance, provider, tier, pair, identity, *, remove, stream):
    from baton_v12.job_manager import model_catalog
    provider_word = provider if provider is not None else "<provider>"
    try:
        number = int(tier) if tier is not None and tier.isascii() else None
    except ValueError:
        number = None
    tier_word = str(number) if number is not None and number >= 0 else "<tier>"
    kept = None if remove else pair
    if remove and (pair is not None or identity is not None):
        raise _refusal("--remove takes only PROVIDER and TIER; it names no MODEL@LEVEL and no --reported-identity.",
                       ("fix", _tier_words(instance, provider_word, tier_word), "remove the entry"))
    if provider is None or tier is None or (pair is None and not remove):
        raise _refusal("name one entry: PROVIDER TIER MODEL@LEVEL --reported-identity ID sets it, PROVIDER TIER "
                       "--remove removes it, and --instance alone prints the map.",
                       ("set", _tier_words(instance, provider_word, tier_word, pair or "<model>@<level>", identity),
                        "set or replace an entry"),
                       ("remove", _tier_words(instance, provider_word, tier_word), "remove an entry"))
    if not next_run_bindings.LEVEL.fullmatch(provider):
        raise _refusal("PROVIDER is a provider id, lowercase letters and digits in words joined by single hyphens "
                       "(e.g. claude, codex); this is " + repr(provider) + ".",
                       ("fix", _tier_words(instance, "<provider>", tier_word, kept, identity), "name the provider"))
    if number is None or number < 0:
        raise _refusal("TIER is a non-negative integer (tier 0 runs only when asked for); this is " + repr(tier) + ".",
                       ("fix", _tier_words(instance, provider, "<tier>", kept, identity), "name the tier"))
    held = tier_map_of(instance.destination)
    current = model_catalog.tier_entry(held, provider, number)
    if remove:
        if current is None:
            print("the tier map has no " + provider + " tier " + str(number) + "; unchanged", file=stream)
            return 0
        wanted = None
    else:
        model, at, level = pair.rpartition("@")
        if not at:
            model, level = pair, ""
        # 06D: THE ONE CHECK of a selection (`next_run_bindings.choice_problem`), as a worker's is checked.
        missing, misspelt = next_run_bindings.choice_problem(
            {"provider": provider, "reported_identity": identity, "requested_model": model, "reasoning_level": level})
        if missing or misspelt:
            # EVERY CORRECTION AT ONCE (review r2): a misspelt level and a missing identity are both named.
            lacking = [next_run_bindings.CHOICE_WORDS[one] for one in missing] + (["level"] if misspelt else [])
            pair_word = "<model>@<level>" if misspelt or {"model", "level"} & set(missing) else pair
            raise _refusal(" ".join(([misspelt + "."] if misspelt else []) + (
                ["a tier-map entry names MODEL@LEVEL (the model as the provider CLI takes it, @, the reasoning level) "
                 "and --reported-identity (the model name the provider reports, which attribution checks against); "
                 "this one names no " + " and no ".join(next_run_bindings.CHOICE_WORDS[one] for one in missing) + "."]
                if missing else [])),
                           ("fix", _tier_words(instance, provider, number, pair_word,
                                               None if "identity" in missing else identity),
                            "name the " + " and ".join(lacking)))
        wanted = {"model": model, "level": level, "reported_identity": identity}
        if current == wanted:
            print(provider + " tier " + str(number) + " is already " + pair + " (reported " + identity + "); unchanged",
                  file=stream)
            return 0
    instance.stopped("set-tier")
    changed = {name: dict(tiers) for name, tiers in held.items()}
    if wanted is None:
        changed[provider].pop(str(number))
        if not changed[provider]:
            changed.pop(provider)
    else:
        changed.setdefault(provider, {})[str(number)] = wanted
    instance.keep_settings(dict(instance.settings(), **{model_catalog.TIER_MAP: changed}))
    for line in _tier_said(instance, changed, _hint_catalog(instance)):
        print(line, file=stream)
    # 084T: A CHANGE MINTS A NEW POOL GENERATION. The map is frozen in the pool document, so the configured
    # generation is re-derived here (`pool refresh`'s one path); the next start activates it.
    # An instance with no configured pool yet (no deployment or Job store) has nothing to re-derive: the first
    # add-worker derives its generation with the map (`pool.rederive`'s own condition, checked before its guard).
    from tools import pool
    if not os.path.isfile(instance.places["deployment"]) or not os.path.isfile(instance.places["job_store"]):
        return 0
    try:
        pool.refresh(instance.selector, stream=stream)
    except PoolRefusal as refusal:
        # The entry IS kept (no "Nothing was changed"); the one exit re-derives the generation once the cause is fixed.
        # `pool refresh`'s own "nothing was changed" is true of the generation only, never of this entry (review r1).
        kept = PoolRefusal("the tier map entry was kept, but the configured pool generation could not be re-derived "
                           "for it: " + str(refusal).removesuffix("; nothing was changed"))
        from baton_v12 import exits
        raise exits.attach(kept, _exits(("fix", ["pool", "refresh", "--instance", instance.selector],
                                         "re-derive it once that is fixed"))) from refusal
    return 0


def _identity_text(worker, notes, instance, catalog, faults):
    """05C (SCH-3b): `  vendor/family/model` from the instance's model catalog,
    or a note that the worker's model is unknown (ranked as the same as any
    author). 05Q: model@level. 084T: a worker carries no tier (the tier map
    names each tier's model@level), so none is shown."""
    from baton_v12.job_manager import model_catalog
    from tools import pool
    selection = ((worker.get("deployment") or {}).get("provider_contract") or {}).get("selection") or {}
    model = selection.get("requested_model")
    level = selection.get("reasoning_level")
    provider = selection.get("provider")
    try:
        next_run_bindings.provider_choice(worker.get("role"), selection, PoolRefusal)
    except PoolRefusal as refusal:
        # 06D: NOT READY, read-only (nothing is stopped or rewritten), with the one recompose template.
        refusal.exits = [pool.recompose_template(worker, instance.places["deployment"], instance.selector)]
        said = ("worker " + worker["worker_id"] + " names no " + " and no ".join(
            next_run_bindings.CHOICE_WORDS[one] for one in refusal.missing)
                if getattr(refusal, "missing", None) else "worker " + worker["worker_id"] + ": " + str(refusal))
        faults.append("\n".join([said] + command_errors.exit_lines(refusal)))
    try:
        entry = model_catalog.resolve(provider, model, catalog) if model else None
    except model_catalog.CatalogRefusal as refusal:
        faults.append("worker " + worker["worker_id"] + ": " + str(refusal))
        return "  identity refused"
    refresh = "run " + _line("pool", "refresh", "--instance", instance.selector) + " and restart the stack"
    shown = model_catalog.pair(provider, model, level, catalog)
    if entry is None:
        if model:
            notes.append("worker " + worker["worker_id"] + "'s model " + repr(model) + " is not in the model catalog: it "
                         "ranks as the same as any author in review choice; fix: " + model_catalog.unknown_model_fix(model, instance.destination, then=refresh))
        # 06D: the level as configured, whether or not the catalog knows the model.
        return "  identity unknown" + (" (" + shown + ")" if shown else "")
    # 05Q: the worker is its model@level; 06D: one naming no level is model@unknown, NOT READY above.
    return "  " + entry["vendor"] + "/" + entry["family"] + "/" + shown


def _stale_generation(instance):
    """05C review R1: the configured pool generation start would refuse, or None."""
    from tools import pool
    place = instance.places["deployment"]
    if not os.path.isfile(place) or not os.path.isfile(instance.places["job_store"]):
        return None
    try:
        return pool.stale_generation(place)
    except Exception as failure:                             # noqa: BLE001
        return "the configured pool generation cannot be checked (" + str(failure) + ")"


def _lock_lines(instance):
    """02Y: one `LOCKED` line per open worker or account lock, read-only; [] without a Job store."""
    from tools import instance as instances, stage_execution
    from baton_v12.job_manager import JobStore, worker_lock

    place = instance.places["job_store"]
    if not os.path.isfile(place):
        return []
    try:
        opened = JobStore.open_readonly(place, authority_uuid=instances.read(instance.selector)["authority_uuid"],
                                        incarnation="pool-check", clock=stage_execution._now)
    except Exception as failure:                             # noqa: BLE001
        return ["LOCKED    unknown: the Job store could not be read (" + str(failure) + ")"]
    try:
        locks = worker_lock.state(opened)
        holding = worker_lock.applying(opened, locks)
    finally:
        opened.close()
    lines = []
    for scope, held in (("worker", locks["workers"]), ("account", locks["accounts"])):
        for target, record in sorted(held.items()):
            covered = sorted(w for w, records in holding.items() if record in records)
            lines.append("LOCKED    " + scope + " " + target + ": " + str(record["reason"]) + " (by "
                         + str((record.get("actor") or {}).get("participant")) + " at " + str(record["at"]) + ")"
                         + (("; workers " + ", ".join(covered) if covered else "; no worker delivers it yet")
                            if scope == "account" else "")
                         + "; unlock: `" + worker_lock.unlock_line(record, instance.selector) + "`")
    return lines


def check_instance(selector, *, stream):
    """Read-only: `pool check`'s pool-change faults of the installed document, then readiness to schedule."""
    from tools import account_command

    instance = Instance(selector)
    document = instance.inputs()
    _checked(document)
    workers = [one for one in bootstrap.workers_of(document) if type(one) is dict]
    faults = []
    for role in _missing_roles(workers):
        faults.append("no " + role + " worker: Runs cannot complete " + role + "; add one with "
                      + _add_line(instance, role))
    seen = {}
    for worker in workers:
        seen.setdefault(worker.get("participant"), []).append(worker["worker_id"])
    for participant, named in sorted(seen.items()):
        if len(named) > 1:
            faults.append("workers " + ", ".join(named) + " share participant " + str(participant)
                          + "; review is independent only across participants: remove one with "
                          + _line("pool", "remove-worker", named[-1], "--instance", instance.selector,
                                  "--request-id", _fresh()))
    accounts = account_command.Context(instance.selector)
    registered = accounts.registered()
    for worker in workers:
        for slot, mapped in sorted((worker["deployment"].get("credential_profile") or {}).items()):
            name = mapped.get("reference")
            if mapped.get("provider") != "operator-file" or name in registered:
                state, words = accounts.account(name).login_words(selector=instance.selector) if name in registered else (None, "")
                if state:
                    # 06Q: the broker's one login decision and its one runnable fix.
                    faults.append("worker " + worker["worker_id"] + "'s account " + name + ": " + words)
                continue
            faults.append("worker " + worker["worker_id"] + " delivers account " + str(name) + ", which is not "
                          "registered with this instance; fix: " + _line(
                              "account", "add", str(name), "--instance", instance.selector, "--request-id",
                              _fresh()))
    from baton_v12.job_manager import model_catalog
    try:
        catalog = model_catalog.for_instance(instance.destination)
    except model_catalog.CatalogRefusal as refusal:
        faults.append(str(refusal))
        catalog = model_catalog.load()
    stale = _stale_generation(instance)
    if stale:
        faults.append(stale + "; fix: " + _line("pool", "refresh", "--instance", instance.selector))
    from tools import worker_image_upgrade
    faults.extend(worker_image_upgrade.unapplied(instance.selector, instance.destination,
                                                 instance.places["deployment"]))
    notes = []
    from tools import pool
    for worker in workers:
        print(pool.worker_line(worker, _identity_text(worker, notes, instance, catalog, faults)), file=stream)
    for note in notes:
        print("NOTE      " + note, file=stream)
    for line in _lock_lines(instance):
        print(line, file=stream)
    for fault in faults:
        print("NOT READY " + fault, file=stream)
    print("pool check: %d workers; no certification collision and no pinned worker removed or recomposed; %s"
          % (len(workers), "ready to schedule" if not faults else str(len(faults)) + " readiness finding(s)"),
          file=stream)
    return 1 if faults else 0


# -- the request (035) ------------------------------------------------------------


def requested(selector, request_id, selection, perform, stream):
    """Replay a kept receipt, or perform and keep one when the request succeeded."""
    from tools import account_command

    instance = Instance(selector)
    receipts = account_command.Receipts(SimpleContext(instance.destination), request_id,
                                        dict(selection, instance=instance.selector), directory=RECEIPTS,
                                        noun="pool")
    replayed = receipts.replayed(stream)
    if replayed is not None:
        return replayed
    tee = account_command._Tee(stream)
    code = perform(tee)
    if code == 0:
        receipts.keep(code, tee.lines())
    return code


class SimpleContext:
    def __init__(self, destination):
        self.destination = destination


# -- `instance bootstrap --example-inputs` ------------------------------------------


EXAMPLE_INPUTS = {
    "schema": bootstrap.SCHEMA,
    "checkpoint_profile": "git",
    "integration_profile": {"profile_kind": "git", "profile_version": 1,
                            "integrator_participant": "baton.integrator",
                            "instructions_digest": "sha256:" + "0" * 64},
    "retention_policy_digest": "sha256:" + "0" * 64,
    "retention_disposition": "retain",
    "pool_generation": 1,
    "policy_generation": 1,
    "receipt_participants": {"verification": "baton.verifier", "review": "baton.reviewer",
                             "approval": "baton.approver"},
    # The human owner: catalog registration and Job decisions authenticate as this participant.
    "owner_participant": "baton.owner",
}


def example_inputs(stream):
    print(json.dumps(EXAMPLE_INPUTS, indent=1, sort_keys=True), file=stream)
    return 0

