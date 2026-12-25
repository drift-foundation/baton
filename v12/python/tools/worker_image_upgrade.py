"""Replace one stopped instance worker's immutable image, preserving attempt history."""
from tools import command_errors
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from baton_v12 import provider_policy
from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import profile_choices
from baton_v12.job_manager import stage_roles
from tools import bootstrap, installed_worker, instance, job_status, next_run_bindings
from tools import pool, runtime_upgrade, stack
from tools.fresh_attempt_ports import DeploymentBinding

INTENT = "worker-image-upgrade.json"
# 07T: where INSTALL.md's team-image switch block records its plans, so `pool check` reads them.
SWITCHES = os.path.join("config", "image-switches")
# A switch's identity: what a receipt's selection and a plan line record (the source path aside).
KEYS = ("worker", "from_image", "image", "cli_build")


def file_identity(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def arguments(verbs):
    parser = verbs.add_parser("upgrade-image", help="replace one stopped instance worker's image for future admissions")
    for flag in ("instance", "worker-id", "from-image", "image", "cli-build", "source"):
        parser.add_argument("--" + flag, required=True, help={
            "instance": "installed instance.json", "worker-id": "existing worker identity",
            "from-image": "expected current immutable image ID", "image": "selected new immutable image ID",
            "cli-build": "exact selected provider CLI version", "source": "v12 directory for installed adapter comparison"}[flag])


def worker_in(document, worker_id):
    matches = [one for one in document["workers"] if one["worker_id"] == worker_id]
    if len(matches) != 1:
        raise pool.PoolRefusal(f"expected one configured worker {worker_id!r}")
    return matches[0]


def replacement(worker, image, build):
    deployment = worker["deployment"]
    binding = deployment.get("provider_contract")
    # 084B1c: A PROVIDER WORKER THAT SERVES TEMPLATE STAGES -- one with no role, or one whose role a built-in stage
    # has -- and never by a list of stage names; its adapter keeps its own variant.
    if not binding or not any(bootstrap.serves(worker["role"], one) for one in stage_roles.KEYED.values()):
        raise pool.PoolRefusal("upgrade-image selects a provider worker that serves template stages")
    selection = provider_policy.selection(dict(binding["selection"], cli_build=build))
    adapter = provider_policy.adapter(selection, network=deployment["network"], **provider_policy.adapter_options(binding["adapter"]))
    profile = dict(binding["runtime_profile"], image_reference=image, image_digest=image, cli_build=build)
    # Certification keys include the name. A new digest must never reuse the old certification key.
    profile = next_run_bindings.content_named(profile, selection["provider"])
    manifest = dict(deployment["input_manifest"], worker_image_digest=image, runtime_profile_digest=digest(profile),
                    toolchain_digest=next_run_bindings.toolchain_digest(image, image, build))
    del manifest["manifest_digest"]
    manifest["manifest_digest"] = digest(manifest)
    return dict(image_digest=image, profile_name=profile["name"], profile_digest=digest(profile),
                adapter_digest=digest(adapter), input_manifest=manifest,
                provider_contract=dict(selection=selection, adapter=adapter, runtime_profile=profile))


def frozen_stages(store, job_id, stages):
    """084B1c: each of one Job's STAGES with its FROZEN record (`scheduler.stage_record`, the Job's own retained
    resolution) as `frozen`, and `approval_gated`: whether an owner approval gates it -- every stage the Job's
    records mark approved (`stage_roles.approval_after`), and for an approved review the producer it judges
    (`stage_roles.pair`). Never a key list and never another template's records."""
    from baton_v12.job_manager import scheduler
    records = stage_roles.job_stages(store, job_id)
    approved = [one for one in records if stage_roles.approval_after(one)]
    gated = {one["key"] for one in approved} | {producer["key"] for producer in (
        stage_roles.pair(records, one) for one in approved if stage_roles.is_review(one)) if producer is not None}
    return [dict(stage, frozen=scheduler.stage_record(store, stage, records), approval_gated=stage["kind"] in gated)
            for stage in stages]


def qualify(worker, source, build):
    report = installed_worker.measure({"workers": [worker]}, source)
    if not report["qualified"]:
        raise pool.PoolRefusal("installed image qualification failed: " + "; ".join(report["workers"][0]["problems"]))
    measured = report["workers"][0]
    provider = measured["provider"]
    raw = installed_worker._docker("docker", "run", "--rm", "--init", "--pull=never", "--network=none", "--read-only",
                                  "--cap-drop=ALL", "--security-opt=no-new-privileges",
                                  "--entrypoint", provider, measured["image"], "--version")
    actual = raw.decode("utf-8").strip()
    accepted = (build, build + " (Claude Code)") if provider == "claude" else ("codex-cli " + build,)
    if actual not in accepted:
        raise pool.PoolRefusal(f"{provider} in the selected image did not report CLI build {build}")
    return dict(measured, version_output=actual)


def upgrade_stages(selector, status):
    """Read the submitted choices. A status row can name a historical allocation's profile. 099 (review r1): a Run with
    no submitted stage (a host-only Run, open or closed) has no submission and pins no worker profile, so it is
    skipped rather than read."""
    from baton_v12.job_manager import JobStore
    from baton_v12.job_manager.submission import stages_of
    from tools import stage_execution

    jobs = [job["job_id"] for job in status["jobs"] if not job.get("integration") and job.get("stages")]
    if not jobs:
        return []
    store = JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                   incarnation=pool.INCARNATION, clock=stage_execution._now)
    try:
        return [stage for job in jobs for stage in frozen_stages(store, job, stages_of(store, job))]
    finally:
        store.close()


def prepare(document, inputs, stages, selected):
    return prepare_workers(document, inputs, stages, [selected])


def prepare_workers(document, inputs, stages, selections):
    from tools import stage_execution

    after, new_inputs = deepcopy(document), deepcopy(inputs)
    for selected in selections:
        _replace_worker(document, inputs, stages, selected, after, new_inputs)
    updates = after.get("stage_image_upgrades", {})
    if not updates:
        after.pop("stage_image_upgrades", None)
    held = stage_execution.held_configuration(after)
    after["pool_generation"] = pool.minted_generation(document, held)
    new_inputs["pool_generation"] = after["pool_generation"]
    if updates:
        new_inputs["stage_image_upgrades"] = deepcopy(updates)
    return new_inputs, after


def _replace_worker(document, inputs, stages, selected, after, new_inputs):
    worker = worker_in(document, selected["worker"])
    old = worker["deployment"]
    installed = worker_in(inputs, selected["worker"])
    if (installed["role"] != worker["role"] or installed["participant"] != old["participant"]
            or any(installed["deployment"].get(k) != old.get(k) for k in
                   ("provider_contract", "adapter_digest", "image_digest", "profile_digest", "input_manifest"))):
        raise pool.PoolRefusal("the selected worker differs between install-inputs and deployment")
    if old.get("provider_contract", {}).get("runtime_profile", {}).get("image_digest") != old["image_digest"]:
        raise pool.PoolRefusal("configured image differs from the provider runtime profile")
    if old["image_digest"] != selected["from_image"]:
        raise pool.PoolRefusal("current worker image differs from --from-image")
    if inputs.get("stage_image_upgrades", {}) != document.get("stage_image_upgrades", {}):
        raise pool.PoolRefusal("stored stage upgrades disagree between install inputs and deployment")
    changes = replacement(worker, selected["image"], selected["cli_build"])
    worker_in(after, selected["worker"])["deployment"].update(changes)
    remap_stages(document["workers"], worker, stages, after.setdefault("stage_image_upgrades", {}))
    worker_in(new_inputs, selected["worker"])["deployment"].update(changes)


def remap_stages(workers, worker, stages, updates):
    """THE ONE STAGE REMAP of a worker given a new runtime profile (an image switch, 099: new resource caps): each of
    the Jobs' `stages` (`upgrade_stages`) whose frozen record `worker`'s CURRENT profile serves is recorded in
    `updates` (`stage_image_upgrades`) as running on the worker's new one, so the change strands no live pin; a stage
    already recorded keeps its entry. `workers` are the configured workers before the change."""
    old = worker["deployment"]
    for stage in stages:
        key = stage["stage_id"]
        record = stage["frozen"]
        if key in updates or not bootstrap.serves(worker["role"], record) or not profile_choices.matches(stage, old["profile_name"], old["profile_digest"]):
            continue
        members = sorted(other["worker_id"] for other in workers
                         if bootstrap.serves(other["role"], record) and profile_choices.matches(
                             stage, other["deployment"]["profile_name"], other["deployment"]["profile_digest"]))
        # Approval-gated stage reservations use the recorded membership even for a single original worker.
        explicit_members = len(members) > 1 or "eligible_profiles" in stage or stage["approval_gated"]
        identity = {"worker_ids": members} if explicit_members else {"worker_id": worker["worker_id"]}
        if "eligible_profiles" in stage:
            identity["eligible_profiles"] = stage["eligible_profiles"]
        updates[key] = dict(identity, kind=stage["kind"], original_name=stage["profile_name"], original_digest=stage["profile_digest"])
    return updates


LAYOUT_RETIRED = "verifier-layout.retired"


def _layout_place(deployment):
    """The worker's delivered verifier-layout document, or None when this deployment delivers none."""
    from baton_v12.worker_manager import source_boundary
    if deployment.get("verifier_layout") is None or not deployment.get("launch_home"):
        return None
    return os.path.join(os.path.realpath(deployment["launch_home"]), "verifier-layout", source_boundary.LAYOUT_NAME)


def _read_layout(place, directory):
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    except OSError as failure:
        raise pool.PoolRefusal(f"the delivered verifier layout at {place} cannot be opened ({type(failure).__name__})")
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise pool.PoolRefusal(f"the delivered verifier layout at {place} is not an ordinary file")
        raw = os.read(handle, 1 << 20)
    finally:
        os.close(handle)
    return raw


def stale_layout(deployment, from_image):
    """(place, bytes) of a delivered layout composed for `from_image`, None when absent or already current.

    Every delivered document is considered: the primary one and each authorized other-policy one. A document naming
    neither the replaced image nor this worker's configured identity is refused: it is not one this upgrade made
    stale, so retiring it would discard evidence of some other selection.
    """
    with ExitStack() as stack:
        found = _stale_layouts(stack, deployment, from_image)
        if found:
            place, _, raw = found[0]
            return place, raw
    return None


def _stale_layouts(stack, deployment, from_image):
    from baton_v12.worker_manager import source_boundary as layouts
    place = _layout_place(deployment)
    if place is None:
        return []
    root = os.path.dirname(place)
    primary = stack.enter_context(layouts.layout_directory(root, optional=True))
    if primary is None:
        return []
    entries = [(place, primary, None)]
    alternates = stack.enter_context(layouts.layout_directory(layouts.POLICY_LAYOUTS, parent=primary, optional=True))
    if alternates is not None:
        from tools import pool_policy
        grant = pool_policy.selection(deployment)
        names = {layouts.policy_layout_name(d): d for d in grant["supported"]} if grant else {}
        for name in sorted(os.listdir(alternates)):
            if name not in names:
                raise pool.PoolRefusal(f"unexpected policy layout entry {name}")
            entries.append((os.path.join(root, layouts.POLICY_LAYOUTS, name), alternates, names[name]))

    found = []
    for path, directory, policy in entries:
        raw = _read_layout(os.path.basename(path), directory)
        if raw is not None and _stale_at(path, raw, deployment, from_image, policy):
            found.append((path, directory, raw))
    return found


def _stale_at(place, raw, deployment, from_image, policy):
    try:
        held = json.loads(raw)
    except ValueError as failure:
        raise pool.PoolRefusal(f"the delivered verifier layout at {place} is not JSON") from failure
    if not isinstance(held, dict) or (policy is not None and held.get("policy_digest") != policy):
        raise pool.PoolRefusal(f"the verifier layout does not match its name at {place}")
    current = tuple(deployment.get(key) for key in ("image_digest", "profile_digest", "adapter_digest"))
    if tuple(held.get(key) for key in ("image_digest", "profile_digest", "adapter_digest")) == current:
        return None
    if held.get("image_digest") != from_image:
        raise pool.PoolRefusal(f"the delivered verifier layout at {place} names {held.get('image_digest')}, neither "
                               f"the replaced image {from_image} nor this worker's configured identity")
    return True


def retire_stale_layout(deployment, from_image):
    """Move every stale delivered layout aside under its content digest; idempotent, None when nothing is stale.

    Every document is judged before any is moved, so a foreign one refuses with nothing retired. Answers the
    retired place of the first document (the primary one when it was stale).
    """
    from baton_v12.worker_manager.source_boundary import layout_directory
    with ExitStack() as stack:
        found = _stale_layouts(stack, deployment, from_image)
        if not found:
            return None
        retired = os.path.join(os.path.realpath(deployment["launch_home"]), LAYOUT_RETIRED)
        destination = stack.enter_context(layout_directory(retired, create=True))
        moves = []
        for place, directory, raw in found:
            target = hashlib.sha256(raw).hexdigest() + ".json"
            prior = _read_layout(target, destination)
            if prior is not None and prior != raw:
                raise pool.PoolRefusal(f"{target} exists with other bytes; nothing was retired")
            moves.append((os.path.basename(place), directory, target, prior is not None))
        for name, directory, target, already_retained in moves:
            if already_retained:
                os.unlink(name, dir_fd=directory)
            else:
                os.rename(name, target, src_dir_fd=directory, dst_dir_fd=destination)
            os.fsync(directory)
            os.fsync(destination)
        return os.path.join(retired, moves[0][2])


def completed_receipt(root, selected):
    """The one receipt recording this exact switch (the source path aside), or a refusal."""
    wanted = {k: v for k, v in selected.items() if k != "source"}
    found = []
    for path in sorted(Path(root).glob("worker-image-[0-9a-f]*.json")):
        recorded = json.loads(path.read_bytes()).get("selection", {})
        if {k: recorded.get(k) for k in wanted} == wanted:
            found.append(path)
    if len(found) != 1:
        raise pool.PoolRefusal(f"expected one receipt for {wanted['worker']} {wanted['from_image']} -> {wanted['image']}, "
                               f"found {len(found)}; nothing was retired")
    return found[0]


def marker(plan, worker):
    """THE completion marker of one worker's line in one switch plan (INSTALL.md's block skips a marked worker)."""
    return Path(str(plan) + "." + worker + ".done")


def plan_lines(root):
    """THE reader of the recorded switch plans: (plan, line number, selection or None for a torn line) of every
    line `worker from-image image cli-build source` under `<instance>/SWITCHES`."""
    for plan in sorted((Path(root) / SWITCHES).glob("*.plan")):
        for number, line in enumerate(plan.read_text().splitlines(), 1):
            fields = line.split(" ", 4)
            yield plan, number, (dict(zip(KEYS + ("source",), fields)) if len(fields) == 5 and all(fields) else None)


def mark_plans(root, selected):
    """07T: this switch completed (or was already in place), so every plan line recording exactly it is applied:
    mark it, scoped to that plan and worker. Only this command writes the marker, for the switch block and a
    hand-run fix alike."""
    wanted = tuple(selected[key] for key in KEYS)
    for plan, _, recorded in plan_lines(root):
        if recorded is not None and tuple(recorded[key] for key in KEYS) == wanted:
            marker(plan, selected["worker"]).touch()


def retry_words(selector, selected):
    """The `pool upgrade-image` words of one recorded selection (an intent's or a switch plan line's), generated
    from the parser by `pool.generated`; a field it lacks is a `<placeholder>`. Pass them to `pool.template`."""
    return pool.generated("upgrade-image", dict(instance=selector, worker_id=selected.get("worker"),
                                                **{key: selected.get(key) for key in KEYS[1:] + ("source",)}))


def stale_named(rows):
    """0AD: `W (image I: what differs)` of each `installed_worker.stale` row, for a finding or refusal."""
    return "; ".join(row["worker_id"] + " (image " + row["image"] + ": " + ", ".join(row["problems"][:3])
                     + (", ..." if len(row["problems"]) > 3 else "") + ")" for row in rows)


def stale_exits(selector, deployment, rows, *, distro=None, installed=None):
    """0AD: THE exits (commands as data, `baton_v12.exits`) that replace stale worker images (`installed_worker.stale`
    rows): build the release's images from its worker-context, rebuild a team image on the new base, then switch
    each stale worker -- one `pool upgrade-image` on the installed runtime (`pool check`), or, before the runtime at
    `distro` is installed, its `instance upgrade-runtime --worker-images` plan, so the host never runs ahead of its
    workers. A replacement image's CLI build is the one the release's worker-images.json names, so it is left to
    fill; a worker that is current keeps its own image and build. `installed` is the deployment the instance serves
    now (default `deployment`): each plan row's `from_image` is the image it pins, whatever `deployment` -- a
    prepared, unpublished one -- selects, and a current worker keeps the image and build `deployment` selects. Every
    command, the plan's writer included, travels whole as an exit (never through bounded prose)."""
    from baton_v12 import command_line, exits
    from tools import adapter_policy_upgrade
    context = "<release>/worker-context"
    named = "baton-v12-stack" if distro is None else str(Path(distro) / "baton-v12-stack")

    def own(words):
        # Every placeholder word is named for the owner, `<release>/worker-context` included (the one fill rule).
        argv = pool.template(words)[0]
        return (argv if distro is None else [named, *argv[1:]]), command_line.fill_of(argv)
    found = []
    argv, fill = own(["pool", "install-images", "--request-id", "<new-uuid>", "--state", "<new state directory>",
                      "--context", context])
    found.append(exits.exit("Build", argv, "build the release's worker images from its worker-context with " + named
                            + "; its worker-images.json names each provider's reference, image ID and CLI build", fill))
    # The team's own build (its Dockerfile, its tag): INSTALL.md gives it; `worker_image_install` alone builds images.
    found.append(exits.exit("Team image", None, "a team image (a toolchain layer on a release image) is rebuilt on "
                            "that reference with the team's own build (INSTALL.md, A team's own worker image: BASE "
                            "set to the reference) and its ID used instead"))
    if distro is None:
        for row in rows:
            argv, fill = own(retry_words(selector, dict(worker=row["worker_id"], from_image=row["image"],
                                                        image=None, cli_build=None, source=context)))
            found.append(exits.exit("Switch " + row["worker_id"], argv, "with the instance stopped, switch "
                                    + row["worker_id"] + " to its new image", fill))
        return found
    # The plan selects every provider worker exactly once (`adapter_policy_upgrade.prepare`): a stale one moves to
    # its new image, a current one stays on its own.
    stale = {row["worker_id"] for row in rows}
    pinned = {one["worker_id"]: one["deployment"]["image_digest"]
              for one in adapter_policy_upgrade.provider_workers(installed or deployment)}
    plan = {"source": context, "workers": [dict(
        worker=one["worker_id"], from_image=pinned[one["worker_id"]],
        image="<new image ID>" if one["worker_id"] in stale else one["deployment"]["image_digest"],
        cli_build="<its CLI build>" if one["worker_id"] in stale
        else one["deployment"]["provider_contract"]["selection"]["cli_build"])
        for one in adapter_policy_upgrade.provider_workers(deployment)]}
    words = ["sh", "-c", 'printf "%s\\n" "$1" > "$2"', "sh", json.dumps(plan, sort_keys=True), "<plan.json>"]
    found.append(exits.exit("Plan", words, "write <plan.json>, the selection of every provider worker (a stale one "
                            "at its new image ID and that image's CLI build)",
                            [one for one in (context, "<new image ID>", "<its CLI build>", "<plan.json>")
                             if one in words[4] or one in words[5:]]))
    argv, fill = own(["instance", "upgrade-runtime", "--instance", str(selector), "--distro", str(distro),
                      "--worker-images", "<plan.json>"])
    found.append(exits.exit("Upgrade", argv, "upgrade the runtime and replace the images in one step", fill))
    return found


def stale_images(selector, distro, deployment, *, read=None):
    """0AD: `pool check`'s finding for each worker whose image's worker code is not the installed runtime's
    (`installed_worker.runtime_pins` of `distro`, judged by `installed_worker.stale`), each with its exit lines;
    an image that cannot be read is its own finding and the others are still judged. A runtime that carries no
    pins (built before 0AD) has nothing to compare with: no finding."""
    from baton_v12 import exits
    from types import SimpleNamespace
    from tools import worker_image_install
    unreadable = []
    try:
        pins = installed_worker.runtime_pins(distro)
        if pins is None or not os.path.isfile(deployment):
            return []
        document = pool.read_configuration(deployment)
        rows = installed_worker.stale(document, pins, read=read, unreadable=unreadable)
    except (installed_worker.Unreadable, worker_image_install.InstallRefusal, pool.PoolRefusal, OSError,
            ValueError, KeyError, TypeError) as failure:
        return ["the worker images cannot be compared with this runtime's worker code (" + type(failure).__name__
                + ": " + str(failure)[:300] + ")"]
    found = ["worker " + one["worker_id"] + "'s image " + one["image"] + " cannot be read to compare its worker code ("
             + one["reason"][:300] + "); restore it or switch the worker with pool upgrade-image" for one in unreadable]
    for row in rows:
        held = exits.attach(SimpleNamespace(), stale_exits(selector, document, [row]))
        found.append("\n".join(["stale worker image: worker " + row["worker_id"] + "'s image does not carry this "
                                 "runtime's worker code (" + stale_named([row]) + "); fix:"]
                                + command_errors.exit_lines(held)))
    return found


def unapplied(selector, destination, deployment):
    """07T (Drift 21): `pool check`'s finding for each recorded image switch not applied, naming its exact fix.

    A pending selection is this command's own record. A team-image switch plan (INSTALL.md's switch block) keeps
    one line `worker from-image image cli-build source` per worker under `<instance>/SWITCHES`; a line is unapplied
    while its plan has no completion marker for that worker (`mark_plans`; a receipt is not scoped to one plan) and
    deployment.json still runs that worker on its from-image. A worker on
    another image has moved on (a later plan) and a removed worker has nothing to switch. While a selection is
    pending, every other switch refuses until it finishes, so their fixes say so."""
    import shlex
    root, found = Path(destination), []

    def fix(selected, after=""):
        return ("; fix, " + after + "with the instance stopped: `"
                + shlex.join(pool.template(retry_words(selector, selected))[0]) + "`")
    pending, first = None, ""
    try:
        if (root / INTENT).is_file():
            pending = json.loads((root / INTENT).read_bytes())["selection"]
            found.append("an image switch of worker " + pending["worker"] + " to " + pending["image"]
                         + " is pending" + fix(pending))
            first = "after the pending switch of worker " + pending["worker"] + " finishes, "
        images = {one["worker_id"]: one["deployment"]["image_digest"]
                  for one in pool.read_configuration(deployment)["workers"]} if os.path.isfile(deployment) else {}
        for plan, number, selected in plan_lines(root):
            if selected is None:
                found.append("%s line %d is not `worker from-image image cli-build source`; restore the lines "
                             "INSTALL.md's switch block wrote" % (plan, number))
            elif images.get(selected["worker"]) == selected["from_image"] != selected["image"] \
                    and not marker(plan, selected["worker"]).exists() \
                    and (pending or {}).get("worker") != selected["worker"]:
                found.append("worker " + selected["worker"] + " still runs " + selected["from_image"]
                             + ": team-image switch plan " + str(plan) + " switches it to " + selected["image"]
                             + " and is not applied" + fix(selected, first))
    except (OSError, ValueError, KeyError, TypeError, pool.PoolRefusal) as failure:
        found.append("the recorded image switches cannot be read (" + type(failure).__name__ + ": "
                     + str(failure)[:300] + ")")
    return found


def run(args, stream):
    try:
        upgrade(args, stream)
        return 0
    except (pool.PoolRefusal, runtime_upgrade.UpgradeRefusal, instance.InstanceRefusal, stack.StackRefusal,
            installed_worker.Unreadable, ContractRefusal, OSError, ValueError) as error:
        command_errors.diagnostic("refused: " + str(error), file=stream)
        return 2


def upgrade(args, stream):
    selected = dict(worker=args.worker_id, from_image=args.from_image, image=args.image,
                    cli_build=args.cli_build, source=str(Path(args.source).resolve()))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.cli_build):
        raise pool.PoolRefusal("select an exact provider CLI version")
    if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", selected[k]) for k in ("image", "from_image")):
        raise pool.PoolRefusal("both images must be immutable sha256 IDs")
    selector = instance.read(args.instance)
    root = Path(selector["destination"])
    pending = root / INTENT
    places = (root / "install-inputs.json", Path(selector["deployment"]))
    # Refuse existing reservations before even creating a lifecycle or publication lock file.
    # Recheck after locking because an admission could have won in between.
    runtime_upgrade._quiet(selector, job_status.read, worker_id=args.worker_id)
    with stack.admission(Path(selector["state"])), DeploymentBinding(root)._publishing(image_upgrade=True):
        instance.verify(selector)
        runtime_upgrade._stopped(Path(selector["state"]))
        status = runtime_upgrade._quiet(selector, job_status.read, worker_id=args.worker_id)
        if (root / runtime_upgrade.INTENT).exists():
            raise pool.PoolRefusal("finish the pending host runtime upgrade first")
        if any(path.is_symlink() for path in (*places, pending)):
            raise pool.PoolRefusal("instance configuration and upgrade intent must be local regular files")
        inputs, deployment = [pool.read_configuration(path) for path in places]
        worker = worker_in(deployment, args.worker_id)
        if deployment["authority_uuid"] != selector["authority_uuid"] or pool.job_store_of(deployment) != selector["job_store"]:
            raise pool.PoolRefusal("worker deployment and instance selector identify different stores")
        if pending.exists():
            intent = json.loads(pending.read_bytes())
            if intent.get("content_digest") != file_identity({k: v for k, v in intent.items() if k != "content_digest"}):
                raise pool.PoolRefusal("the pending image upgrade does not match its recorded content digest")
            if intent["selection"] != selected:
                raise pool.PoolRefusal("another image upgrade is pending; retry its exact selection")
        else:
            if worker["deployment"]["image_digest"] == args.image:
                installed = worker_in(inputs, args.worker_id)["deployment"]
                if installed.get("provider_contract") != worker["deployment"].get("provider_contract") or installed.get("image_digest") != args.image:
                    raise pool.PoolRefusal("the installation inputs and active deployment disagree on the selected image")
                if worker["deployment"].get("provider_contract", {}).get("selection", {}).get("cli_build") != args.cli_build:
                    raise pool.PoolRefusal("the configured image has another CLI build")
                # W386447 M386505 RECOVERY: a switch that completed before stale layouts were retired.
                if stale_layout(worker["deployment"], args.from_image) is not None:
                    receipt = completed_receipt(root, selected)
                    retired = retire_stale_layout(worker["deployment"], args.from_image)
                    mark_plans(root, selected)
                    print(f"recovered  {args.worker_id}: retired the verifier layout delivered for {args.from_image} "
                          f"to {retired}; receipt {receipt} unchanged", file=stream)
                    return
                mark_plans(root, selected)
                print("unchanged  worker already configured for selected image and CLI build", file=stream)
                return
            new_inputs, new_deployment = prepare(deployment, inputs, upgrade_stages(selector, status), selected)
            evidence = qualify(worker_in(new_deployment, args.worker_id), args.source, args.cli_build)
            intent = dict(selection=selected, qualification=evidence, before=[file_identity(inputs), file_identity(deployment)],
                          after=[new_inputs, new_deployment])
            intent["content_digest"] = file_identity(intent)
            instance.publish(pending, intent)
        for path, current, original, new in zip(places, (inputs, deployment), intent["before"], intent["after"], strict=True):
            if current != new and file_identity(current) != original:
                raise pool.PoolRefusal(f"{path.name} changed during this upgrade; retained the intent")
        for path, current, new in zip(places, (inputs, deployment), intent["after"], strict=True):
            if current != new:
                instance.publish(path, new)
        # The manager adopts a delivered verifier layout only if it is byte-identical to the one it composes, and
        # that document names the image, profile and adapter. Retire the old image's document, after the
        # configuration names the new image and before the receipt, so the next start delivers the new one.
        retired = retire_stale_layout(worker_in(intent["after"][1], args.worker_id)["deployment"], args.from_image)
        if retired is not None:
            print(f"retired    the verifier layout delivered for {args.from_image} to {retired}", file=stream)
        receipt = root / ("worker-image-" + file_identity(intent) + ".json")
        evidence = {key: intent[key] for key in ("selection", "qualification", "before")}
        evidence["after"] = [file_identity(one) for one in intent["after"]]
        if receipt.exists():
            if json.loads(receipt.read_bytes()) != evidence:
                raise pool.PoolRefusal("existing image upgrade receipt conflicts with the pending selection")
        else:
            instance.create(receipt, evidence)
        pending.unlink()
        mark_plans(root, selected)
        print(f"upgraded   {args.worker_id} to {args.image}, CLI {args.cli_build}; receipt {receipt}", file=stream)
