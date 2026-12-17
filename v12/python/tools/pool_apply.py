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
                      packaged template and the first worker's --verification;
  the record          `<instance>/config/pool-record/{FINDING,PLAN}.md`, written
                      once, bound as root `baton-instance` (`--record` keeps the
                      repository binding for a development instance).

An instance whose manager or publisher may be running refuses, naming
`instance stop`: the repeat reconfigures what a running manager serves.
`--request-id` (035): a successful request keeps a receipt under
`<instance>/config/pool-requests/`; the same id with the same arguments
replays it and changes nothing, with other arguments it refuses.
"""
import grp
import json
import os
from pathlib import Path
import shlex

from tools import bootstrap
from tools import command_errors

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
    return "`" + command_errors.installed_line(list(words)) + "`"


class Instance:
    """One installed instance, read through its selector."""

    def __init__(self, selector):
        from tools import instance

        self.selector = os.path.abspath(selector)
        held = instance.read(self.selector)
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
        from tools import stack

        for name in stack.PROCESSES:
            held = stack.ownership(stack.read_record(self.state, name))
            if held in (stack.LIVE, stack.UNKNOWN):
                raise PoolRefusal(
                    "the " + name + " of this instance is " + held + ", and `pool " + verb + "` reconfigures what it "
                    "serves. Stop it with " + _line("instance", "stop", "--instance", self.selector)
                    + ", rerun this command, then start it again with "
                    + _line("instance", "start", "--instance", self.selector) + ". Nothing was changed.")

    def settings(self):
        place = self.config / SETTINGS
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

    def keep_settings(self, settings):
        from tools import account_command

        self.config.mkdir(mode=0o700, parents=True, exist_ok=True)
        account_command._publish_private(self.config / SETTINGS, dict(settings, schema=SETTINGS_SCHEMA))


# -- S3: the defaults ---------------------------------------------------------


def _images(instance, directory, provider):
    """(reference, digest, cli_build, marker) of `provider` from the installation's image record."""
    from tools import worker_image_install as images

    place = Path(directory) / images.RECORD
    try:
        record = images.read(place)
    except images.InstallRefusal as refusal:
        raise PoolRefusal(str(refusal) + "; rebuild the record with "
                          + _line("pool", "install-images", "--request-id", "<new-uuid>", "--state", str(directory))
                          + ". Nothing was changed.")
    if record is None:
        raise PoolRefusal(
            "there is no worker-image record at " + str(place) + "; build this machine's images from the unpacked "
            "release with " + _line("pool", "install-images", "--request-id", "<new-uuid>", "--state", str(directory))
            + " and rerun. Nothing was changed.")
    entry = record["providers"].get(provider)
    if entry is None or entry["digest"] is None:
        raise PoolRefusal(
            str(place) + " records no built " + provider + " image; rerun "
            + _line("pool", "install-images", "--request-id", "<new-uuid>", "--state", str(directory))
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
                + _line("pool", "install-images", "--request-id", "<new-uuid>", "--state", "<new state directory>")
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
    raise PoolRefusal(
        "this instance has no target repository to take the task document's declared base from (it was installed "
        "with --no-repositories); install one with " + _line(
            "instance", "bootstrap", "--inputs", "<inputs.json>", "--destination", "<absolute destination>",
            "--repository-source", "<repository>") + ". Nothing was changed.")


def _task(instance, document, verification, runner):
    """The instance's installed task document: written once, by the first worker that names --verification."""
    from tools import single_worker

    place = instance.config / TASK
    if place.exists():
        if verification is not None:
            held = json.loads(place.read_bytes())
            if held.get("verification") != shlex.split(verification):
                raise PoolRefusal(
                    "this instance's task document " + str(place) + " already selects verification "
                    + shlex.join(held.get("verification") or []) + "; every worker shares it, so omit "
                    "--verification here (each Job may select its own with `job create --verification`). "
                    "Nothing was changed.")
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
            "them), then added with " + _line("pool", "add-worker", shlex.quote(worker_id), "--instance",
                                              shlex.quote(instance.selector), "--request-id", '"$(uuidgen)"', "--worker",
                                              "DOC") + ", DOC being the file compose-worker wrote (--into). Nothing "
            "was changed.")
    if not args.account:
        raise PoolRefusal("a worker delivers one provider account: name it with --account ACCOUNT (see "
                          + _line("account", "list", "--instance", instance.selector) + "). Nothing was changed.")
    accounts = account_command.Context(instance.selector)
    if args.account not in accounts.registered():
        raise PoolRefusal(
            args.account + " is not registered with this instance; register it (it logs in only if needed) with "
            + _line("account", "add", args.account, "--instance", instance.selector, "--request-id", "<new-uuid>")
            + " and rerun. Nothing was changed.")
    provider = args.account.split("-", 1)[0]
    # 05C (SCH-3b/SCH-3c): every worker names its model, which the model
    # catalog must know; its identity and tier come from the catalog.
    if not (args.model and args.reported_identity):
        raise PoolRefusal("a worker is composed for one selected model: name --model MODEL and --reported-identity "
                          "IDENTITY (the exact identity the provider reports for it), e.g. " + _line(
                              "pool", "add-worker", worker_id, "--instance", instance.selector, "--request-id", "<new-uuid>",
                              "--role", role, "--account", args.account, "--model", "<model>", "--reported-identity", "<identity>")
                          + ". Nothing was changed.")
    level = getattr(args, "reasoning_level", None)
    _catalogued(args.model, instance, provider, level, retry=lambda good: _rerun(worker_id, instance, args, good),
                again=_rerun(worker_id, instance, args, level))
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
            "release with " + _line("pool", "install-images", "--request-id", "<new-uuid>", "--state", "<dir>")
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
    selection = None
    if args.model:
        selection = {"provider": provider, "requested_model": args.model,
                     "reported_identity": args.reported_identity, "cli_build": cli_build,
                     **({"reasoning_level": level} if level is not None else {})}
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
        provider_selection=selection), {"images": images and os.path.abspath(images), "network": network,
                                        "workspace_group": group}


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
        return bootstrap.main(["--inputs", str(pending)], stream=stream, runner=runner)
    finally:
        pending.unlink(missing_ok=True)


def _missing_roles(workers):
    """The implementation/review roles no configured worker serves (readiness only, owner 2026-12-15)."""
    present = {one.get("role") for one in workers if type(one) is dict}
    return [role for role in APPLIED_ROLES if role not in present]


def _add_line(instance, role):
    return _line("pool", "add-worker", "<worker-id>", "--instance", instance.selector, "--request-id", "<new-uuid>",
                 "--role", role, "--account", "<account>", "--model", "<model>", "--reported-identity", "<identity>")


# 05Q: the add-worker operands a rerun repeats, in the parser's order.
_RERUN = (("--role", "role"), ("--account", "account"), ("--images", "images"), ("--network", "network"),
          ("--workspace-group", "workspace_group"), ("--verification", "verification"), ("--model", "model"),
          ("--reported-identity", "reported_identity"), ("--participant", "participant"),
          ("--image-reference", "image_reference"), ("--image-digest", "image_digest"), ("--cli-build", "cli_build"),
          ("--verifier-layout", "verifier_layout"), ("--record", "record"), ("--checkout", "checkout"))


def _rerun(worker_id, instance, args, level):
    """05Q: the same `pool add-worker` with a fresh request id and `level`
    (None: no --reasoning-level, the provider's default), each operand
    shell-quoted so the printed line runs as is."""
    import shlex
    words = ["pool", "add-worker", shlex.quote(worker_id), "--instance", shlex.quote(instance.selector), "--request-id", '"$(uuidgen)"']
    for flag, name in _RERUN:
        if getattr(args, name, None) is not None:
            words += [flag, shlex.quote(str(getattr(args, name)))]
    if getattr(args, "legacy_verifier_layout", False):
        words.append("--legacy-verifier-layout")
    return _line(*words, *(["--reasoning-level", shlex.quote(level)] if level else []))


def _catalogued(model, instance, provider, level=None, retry=None, again=None):
    """05C: refuse a model the instance's model catalog (the release's plus its
    overlay) does not know, naming the overlay entry to add, or whose entry
    names another vendor than the release's for its provider (round 2). 05Q:
    first, a reasoning level the release's provider/model facts do not list
    (whatever the catalog knows of the model); returns a note when the
    model@level pair is untiered (accepted, never guessed)."""
    from baton_v12.job_manager import model_catalog
    try:
        catalog = model_catalog.for_instance(instance.destination)
        model_catalog.check_level(provider, model, level, catalog, retry=retry)
        if model_catalog.resolve(provider, model, catalog) is None:
            raise PoolRefusal("model " + repr(model) + " is not in the model catalog, so its vendor, family and cost tier "
                              "are unknown: " + model_catalog.unknown_model_fix(
                                  model, instance.destination,
                                  then="run " + again if again else "rerun this command with a fresh --request-id")
                              + ". Nothing was changed.")
        if model_catalog.resolve_pair(provider, model, level, catalog) is None:
            return ("note      " + model_catalog.pair(provider, model, level, catalog) + " is untiered: the tier choice never "
                    "picks it until you " + model_catalog.unknown_pair_fix(provider, model, level, instance.destination,
                                                                           catalog))
    except model_catalog.CatalogRefusal as refusal:
        raise PoolRefusal(str(refusal) + ". Nothing was changed.")
    return None


def _no_compose_line(place, level):
    """05Q (review r2): a precomposed worker document does not record the
    `pool compose-worker` operands that wrote it, so no complete command can
    be printed for recomposing it; this says so plainly and names the one
    operand to change (`level`; None: drop it)."""
    return ("recompose " + place + " (no complete command can be printed here: the document does not record the "
            "`baton-v12-stack pool compose-worker` operands that wrote it, so run your own compose-worker command "
            "line again, " + ("with " + level if level else "leaving out --reasoning-level")
            + " and --into a new file, and name that file as --worker)")


def add_worker(selector, worker_id, args, *, stream, runner=None):
    from tools import pool

    instance = Instance(selector)
    instance.stopped("add-worker")
    bootstrap._safe_name(worker_id)
    document = instance.inputs()
    if any(type(one) is dict and one.get("worker_id") == worker_id for one in bootstrap.workers_of(document)):
        raise PoolRefusal(
            "worker " + repr(worker_id) + " is already configured in this instance; remove it first with "
            + _line("pool", "remove-worker", worker_id, "--instance", instance.selector, "--request-id", "<new-uuid>")
            + ", or choose another worker id. Nothing was changed.")
    settings = instance.settings()
    writes = {}
    if args.worker and getattr(args, "reasoning_level", None) is not None:
        # 05Q: a precomposed worker already names its level (or none).
        raise PoolRefusal("--reasoning-level composes a worker, and --worker " + args.worker + " is already composed "
                          "with its own level (or none). To add it as composed, run " + _line(
                              "pool", "add-worker", shlex.quote(worker_id), "--instance", shlex.quote(instance.selector),
                              "--request-id", '"$(uuidgen)"', "--worker", shlex.quote(args.worker))
                          + ". To change its level, " + _no_compose_line(args.worker, "--reasoning-level "
                                                                           + shlex.quote(args.reasoning_level))
                          + ", then run that add-worker command. Nothing was changed.")
    if args.worker:
        worker = pool.read_worker(args.worker)
        if worker["worker_id"] != worker_id:
            raise PoolRefusal(args.worker + " is worker " + repr(worker["worker_id"]) + ", not " + repr(worker_id)
                              + "; name the same id. Nothing was changed.")
        remembered = None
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
    untiered = None
    if selected.get("requested_model"):
        untiered = _catalogued(selected["requested_model"], instance, selected.get("provider"),
                               selected.get("reasoning_level"),
                               retry=(lambda good: _no_compose_line(args.worker, "--reasoning-level " + shlex.quote(good)
                                                                    if good else None)
                                      + ", then run " + _line("pool", "add-worker", shlex.quote(worker_id), "--instance",
                                                              shlex.quote(instance.selector), "--request-id", '"$(uuidgen)"',
                                                              "--worker", shlex.quote(args.worker)))
                               if args.worker else None,
                               again=_line("pool", "add-worker", shlex.quote(worker_id), "--instance",
                                           shlex.quote(instance.selector), "--request-id", '"$(uuidgen)"', "--worker",
                                           shlex.quote(args.worker)) if args.worker else None)
    amended = dict(document, workers=list(bootstrap.workers_of(document)) + [worker],
                   pool_generation=int(document.get("pool_generation") or 1) + 1)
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
    if untiered:
        print(untiered, file=stream)
    print("generation " + str(instance.inputs().get("pool_generation")) + "; check the pool with "
          + _line("pool", "check", "--instance", instance.selector), file=stream)
    return 0


def remove_worker(selector, worker_id, *, stream, runner=None):
    instance = Instance(selector)
    instance.stopped("remove-worker")
    document = instance.inputs()
    workers = list(bootstrap.workers_of(document))
    kept = [one for one in workers if not (type(one) is dict and one.get("worker_id") == worker_id)]
    if len(kept) == len(workers):
        print("worker " + worker_id + " is not configured in this instance; nothing changed", file=stream)
        return 0
    amended = dict(document, workers=kept, pool_generation=int(document.get("pool_generation") or 1) + 1)
    _checked(amended)
    code = _applied(instance, amended, stream, runner)
    if code != 0:
        return code
    print("removed   " + worker_id + "; its source repository and retained history are kept", file=stream)
    print("generation " + str(instance.inputs().get("pool_generation")) + "; check the pool with "
          + _line("pool", "check", "--instance", instance.selector), file=stream)
    return 0


def _recompose(worker, instance, model, level):
    """05Q: the recomposition of one configured worker at `level`."""
    from baton_v12.job_manager import model_catalog
    deployment = worker.get("deployment") or {}
    selection = (deployment.get("provider_contract") or {}).get("selection") or {}
    accounts = sorted({str(slot.get("reference")) for slot in (deployment.get("credential_profile") or {}).values()
                       if type(slot) is dict and slot.get("reference")})
    return model_catalog.recompose_line(worker["worker_id"], model, level, destination=instance.destination,
                                        role=worker.get("role"), account=accounts[0] if len(accounts) == 1 else None,
                                        reported=selection.get("reported_identity"))


def _identity_text(worker, notes, instance, catalog, faults):
    """05C (SCH-3b): `  vendor/family/model` from the instance's model catalog,
    or a note that the worker's model is unknown (ranked as the same as any
    author, never picked by tier). 05Q: model@level, at that pair's tier."""
    from baton_v12.job_manager import model_catalog
    selection = ((worker.get("deployment") or {}).get("provider_contract") or {}).get("selection") or {}
    model = selection.get("requested_model")
    level = selection.get("reasoning_level")
    provider = selection.get("provider")
    try:
        if model:
            model_catalog.check_level(provider, model, level, catalog,
                                      retry=lambda good: _recompose(worker, instance, model, good))
        entry = model_catalog.resolve(provider, model, catalog) if model else None
        placed = model_catalog.resolve_pair(provider, model, level, catalog) if entry is not None else None
    except model_catalog.CatalogRefusal as refusal:
        faults.append("worker " + worker["worker_id"] + ": " + str(refusal))
        return "  identity refused"
    refresh = "run " + _line("pool", "refresh", "--instance", shlex.quote(instance.selector)) + " and restart the stack"
    if entry is None:
        notes.append("worker " + worker["worker_id"] + "'s model " + (repr(model) if model else "is not selected and")
                     + (" is not in the model catalog" if model else " has no catalog identity")
                     + ": it ranks as the same as any author in review choice and has no cost tier, so the tier choice never picks it; fix: "
                     + (model_catalog.unknown_model_fix(model, instance.destination, then=refresh)
                        if model else "recompose it naming a --model (no complete command can be printed: which model "
                        "it runs is the owner's choice)"))
        return "  identity unknown"
    # 05Q: the worker is its model@level; an omitted level is shown as the
    # provider default it is, and an unplaced pair as untiered with its fix.
    shown = model_catalog.pair(provider, model, level, catalog)
    named = entry["vendor"] + "/" + entry["family"] + "/" + shown + (" (provider default level)" if level is None else "")
    if placed is None:
        notes.append("worker " + worker["worker_id"] + "'s " + shown + " is untiered, so the tier choice never picks it; "
                     "fix: " + model_catalog.unknown_pair_fix(provider, model, level, instance.destination, catalog,
                                                               then=refresh))
        return "  " + named + " untiered"
    return "  " + named + " tier " + str(placed["tier"])


def _tier_note(workers, catalog, instance=None):
    """05C (SCH-3c, clarification 9), 05Q: the pool's tiers against the start
    tier. Returns `(notes, faults)`: a pool whose implementation workers are
    all untiered, or all below an unasked start tier, is not ready (every
    fresh Run would hold DECISION); one without workers at the start tier
    runs every Job at the nearest higher tier present."""
    from baton_v12.job_manager import model_catalog
    tiers, untiered, entries, unknown = {}, {}, {}, {}
    for worker in workers:
        selection = ((worker.get("deployment") or {}).get("provider_contract") or {}).get("selection") or {}
        model = selection.get("requested_model")
        try:
            entry = model_catalog.entry_of(model, catalog) if model else None
            tier = model_catalog.tier_of(model, catalog, level=selection.get("reasoning_level"),
                                         provider=selection.get("provider")) if entry else None
        except model_catalog.CatalogRefusal:
            continue
        if tier is not None:
            tiers.setdefault(worker.get("role"), []).append(tier)
        elif entry is not None:
            untiered.setdefault(worker.get("role"), []).append(worker["worker_id"])
            entries.setdefault(worker.get("role"), []).append(json.dumps(
                {"pattern": model_catalog.pattern_of(selection.get("provider"), model, selection.get("reasoning_level"), catalog),
                 "vendor": entry["vendor"], "family": entry["family"], "tier": model_catalog.start_tier(catalog),
                 "fitted_for": []}))
        elif (worker.get("deployment") or {}).get("provider_contract"):
            # 05Q (review r2): a worker whose model the catalog does not know
            # is never picked by tier either (a worker with no provider
            # selection at all carries no identity and is not judged here).
            unknown.setdefault(worker.get("role"), []).append(worker["worker_id"])
    start = model_catalog.start_tier(catalog)
    overlay = model_catalog.overlay_path(instance.destination) if instance else model_catalog.overlay_place()
    refresh = _line("pool", "refresh", "--instance", shlex.quote(instance.selector)) if instance else model_catalog.refresh_line()
    notes, faults = [], []
    implementation = sorted(set(tiers.get("implementation") or []))
    if not implementation and untiered.get("implementation"):
        faults.append("no implementation worker has a cost tier (untiered model@level: "
                      + (", ".join(untiered.get("implementation", [])) or "none") + "; model unknown to the catalog: "
                      + (", ".join(unknown.get("implementation", [])) or "none") + "), and an untiered or unknown worker is "
                      "never picked, so every fresh Run holds DECISION; "
                      + ("add " + ", ".join(sorted(set(entries["implementation"]))) + " to \"models\" in " + overlay
                         + " (create it if absent, with \"schema\": \"" + model_catalog.SCHEMA + "\"), each with the tier "
                         "you choose, then run " + refresh if entries.get("implementation") else
                         "add the overlay entry each unknown-model NOTE above names to " + overlay + ", then run " + refresh))
    elif implementation and max(implementation) < start:
        faults.append("no implementation worker is at or above the start tier %d (tiers present: %s), and a lower tier is "
                      "used only when asked, so every fresh Run whose Job names no tier holds DECISION; add an "
                      "implementation worker the catalog places at tier %d or higher, or set \"start_tier\": %d in %s and "
                      "run %s" % (start, ", ".join(map(str, implementation)), start, max(implementation), overlay, refresh))
    elif implementation and start not in implementation:
        notes.append("no implementation worker at the start tier %d: every Job that names no tier starts at tier %d, "
                     "the nearest higher present" % (start, min(one for one in implementation if one > start)))
    below = [one for one in implementation if one < start]
    if below and max(implementation) >= start:
        notes.append("implementation workers at tiers below the start tier %d (%s) are used only when a Job or the "
                     "instance's start tier asks" % (start, ", ".join(map(str, below))))
    return notes, faults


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
                                  "--request-id", "<new-uuid>"))
    accounts = account_command.Context(instance.selector)
    registered = accounts.registered()
    for worker in workers:
        for slot, mapped in sorted((worker["deployment"].get("credential_profile") or {}).items()):
            name = mapped.get("reference")
            if mapped.get("provider") != "operator-file" or name in registered:
                reason = accounts.account(name).login_reason() if name in registered else None
                if reason:
                    faults.append("worker " + worker["worker_id"] + "'s account " + name + " needs login (" + reason
                                  + "); fix: " + _line("account", "login", name, "--instance", instance.selector))
                continue
            faults.append("worker " + worker["worker_id"] + " delivers account " + str(name) + ", which is not "
                          "registered with this instance; fix: " + _line(
                              "account", "add", str(name), "--instance", instance.selector, "--request-id",
                              "<new-uuid>"))
    from baton_v12.job_manager import model_catalog
    try:
        catalog = model_catalog.for_instance(instance.destination)
    except model_catalog.CatalogRefusal as refusal:
        faults.append(str(refusal))
        catalog = model_catalog.load()
    stale = _stale_generation(instance)
    if stale:
        faults.append(stale + "; fix: " + _line("pool", "refresh", "--instance", instance.selector))
    notes = []
    for worker in workers:
        print("worker    %-24s %-14s %s%s" % (worker["worker_id"], worker.get("role"), worker.get("participant"),
                                             _identity_text(worker, notes, instance, catalog, faults)), file=stream)
    tiered, unready = _tier_note(workers, catalog, instance)
    faults.extend(unready)
    notes.extend(tiered)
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

