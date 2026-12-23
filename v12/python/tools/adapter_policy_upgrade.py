"""Prepare and finish the worker configuration part of a stopped runtime upgrade."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from baton_v12 import provider_policy
from tools import instance, pool, worker_image_upgrade as images
from tools.runtime_upgrade import UpgradeRefusal, unresolved
from tools.worker_image_upgrade import file_identity


def selection(path):
    request = json.loads(Path(path).read_bytes())
    if not isinstance(request, dict) or set(request) != {"source", "workers"} or not isinstance(request["source"], str):
        raise UpgradeRefusal("worker-images requires a source directory and a list of workers")
    rows = request["workers"]
    if not isinstance(rows, list) or not rows:
        raise UpgradeRefusal("worker-images requires at least one provider worker")
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"worker", "from_image", "image", "cli_build"} or not all(isinstance(v, str) for v in row.values()):
            raise UpgradeRefusal("invalid worker image selection")
        if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", row[k]) for k in ("from_image", "image")) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", row["cli_build"]):
            raise UpgradeRefusal("worker-images requires immutable image IDs and exact CLI versions")
    if len({row["worker"] for row in rows}) != len(rows):
        raise UpgradeRefusal("worker-images repeats a worker")
    return dict(source=str(Path(request["source"]).resolve()), workers=sorted(rows, key=lambda r: r["worker"]))


def prior_status(document, place):
    # The manifest-verified installed executable checks the old policy using its
    # own strict validator. A successful live durable read includes construction
    # of the complete observation configuration, even for an empty Job store.
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if "LD_LIBRARY_PATH_ORIG" in environment:
        environment["LD_LIBRARY_PATH"] = environment["LD_LIBRARY_PATH_ORIG"]
    elif getattr(sys, "frozen", False):
        environment.pop("LD_LIBRARY_PATH", None)
    proc = subprocess.run([document["command"], "status", "--instance", str(place), "--json", "--archive", "all"],
                          capture_output=True, env=environment)
    if proc.returncode:
        raise UpgradeRefusal("installed runtime refused its deployment or stores; run its status --json --archive all for details")
    return json.loads(proc.stdout)


def paths(document):
    return (Path(document["destination"]) / "install-inputs.json", Path(document["deployment"]))


# Run only the image's adapter constructor. No provider, credentials, mounts or network.
PROBE = """import json, sys
sys.path.insert(0, %r)
import provider_policy
selection, options = json.loads(sys.argv[1])
print(provider_policy.digest(provider_policy.adapter(selection, **options)))
"""
IMAGE_PROBE = PROBE % "/opt/baton"


def probe(root):
    """IMAGE_PROBE over the `provider_policy` package under `root` (04X: a release's
    worker-context, `python/src/baton_v12`, holds the one its images install)."""
    return PROBE % str(root)


def provider_workers(deployment):
    return [w for w in deployment["workers"] if w["deployment"].get("provider_contract")]


def probe_operand(worker):
    """The probe's one operand: the worker's stored selection and adapter options."""
    dep = worker["deployment"]
    # 084B1c: the adapter's own variant, never the worker's role (a worker may name none).
    options = dict(network=dep["network"], **provider_policy.adapter_options(dep["provider_contract"]["adapter"]))
    return json.dumps([dep["provider_contract"]["selection"], options])


def changed_adapters(deployment, realize):
    """04X: the provider workers whose stored adapter digest is not what `realize(operand)`,
    a build's probe answer, says that build realizes for the same selection."""
    return [w["worker_id"] for w in provider_workers(deployment)
            if realize(probe_operand(w)) != w["deployment"]["adapter_digest"]]


def plan(deployment, record, source):
    """04X: the complete `--worker-images` selection moving every provider worker from its
    current pin to the image `record` (a worker-images record) holds, at the same CLI build."""
    rows = []
    for worker in provider_workers(deployment):
        dep = worker["deployment"]
        selected = dep["provider_contract"]["selection"]
        built = record["providers"].get(selected["provider"]) or {}
        if not built.get("digest"):
            raise UpgradeRefusal("the worker-images record has no built " + selected["provider"] + " image for "
                                 + worker["worker_id"])
        if built["cli_build"] != selected["cli_build"]:
            raise UpgradeRefusal("the built " + selected["provider"] + " image has CLI " + built["cli_build"] + " and "
                                 + worker["worker_id"] + " is configured for CLI " + selected["cli_build"])
        rows.append(dict(worker=worker["worker_id"], from_image=dep["image_digest"], image=built["digest"],
                         cli_build=selected["cli_build"]))
    return dict(source=str(source), workers=rows)


def qualify_plan(deployment, selected, adapters):
    """04X: every planned row qualified before any stop, exactly as `prepare` qualifies it after.

    The worker as the plan will configure it -- `replacement`'s identity for
    the planned image and CLI build (image, content-named profile, input
    manifest), as `prepare` composes it after the stop, with the adapter digest
    the target build realizes for its stored selection (`adapters`) -- through
    `qualify`: `docker image inspect` and the installed
    tree against the source, the CLI build, the in-image adapter probe; then
    its delivered verifier layouts, as `stale_layout` judges them.
    """
    from copy import deepcopy
    for row in selected["workers"]:
        worker = deepcopy(images.worker_in(deployment, row["worker"]))
        dep = worker["deployment"]
        dep.update(images.replacement(worker, row["image"], row["cli_build"]), adapter_digest=adapters[row["worker"]])
        qualify(worker, selected["source"], row["cli_build"])
        images.stale_layout(dep, row["from_image"])


def qualify(worker, source, build):
    evidence = images.qualify(worker, source, build)
    dep = worker["deployment"]
    operand = probe_operand(worker)
    answer = images.installed_worker._docker("docker", "run", "--rm", "--init", "--pull=never", "--network=none", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--entrypoint", "python3", dep["image_digest"],
        "-I", "-B", "-c", IMAGE_PROBE, operand)
    if answer.strip() != dep["adapter_digest"].encode("ascii"):
        raise UpgradeRefusal("image does not realize the selected adapter for " + worker["worker_id"])
    return dict(evidence, adapter_digest=dep["adapter_digest"])


def prepare(document, place, wanted, *, prior_reader=None):
    if any(p.is_symlink() for p in paths(document)):
        raise UpgradeRefusal("worker configuration must be local regular files")
    inputs, deployment = [pool.read_configuration(p) for p in paths(document)]
    if deployment["authority_uuid"] != document["authority_uuid"] or pool.job_store_of(deployment) != document["job_store"]:
        raise UpgradeRefusal("deployment and selector identify different stores")
    workers = {w["worker_id"] for w in deployment["workers"] if w["deployment"].get("provider_contract")}
    if workers != {r["worker"] for r in wanted["workers"]} or workers != {
            w["worker_id"] for w in inputs["workers"] if w["deployment"].get("provider_contract")}:
        raise UpgradeRefusal("select every configured provider worker exactly once")
    status = (prior_reader or prior_status)(document, place)
    check_settled(status, wanted)
    after = images.prepare_workers(deployment, inputs, images.upgrade_stages(document, status), wanted["workers"])
    evidence = {}
    for row in wanted["workers"]:
        worker = images.worker_in(after[1], row["worker"])
        evidence[row["worker"]] = qualify(worker, wanted["source"], row["cli_build"])
        images.stale_layout(worker["deployment"], row["from_image"])
    return dict(request=wanted, before=[file_identity(d) for d in (inputs, deployment)],
                after=after, qualification=evidence,
                previous_adapters={w["worker_id"]: w["deployment"]["adapter_digest"] for w in deployment["workers"] if w["worker_id"] in workers})


def check_settled(status, wanted):
    for row in wanted["workers"]:
        held = unresolved(status, worker_id=row["worker"])
        if held:
            raise UpgradeRefusal("worker upgrade not settled: " + "; ".join(held))


def validate(document, batch, reader):
    # Read original stores through the new runtime with the complete target
    # deployment, without publishing any part of it. Repeat after interruption.
    for p, old, new in zip(paths(document), batch["before"], batch["after"], strict=True):
        if p.is_symlink() or file_identity(pool.read_configuration(p)) not in (old, file_identity(new)):
            raise UpgradeRefusal(f"{p.name} differs from both recorded configurations")
    with tempfile.NamedTemporaryFile(dir=document["destination"], mode="w", suffix=".json") as draft:
        json.dump(batch["after"][1], draft)
        draft.flush()
        status = reader(instance.settings(dict(document, deployment=draft.name)))
    check_settled(status, batch["request"])


def publish(document, batch):
    for path, new in zip(paths(document), batch["after"], strict=True):
        if pool.read_configuration(path) != new:
            instance.publish(path, new)
    for row in batch["request"]["workers"]:
        worker = images.worker_in(batch["after"][1], row["worker"])
        images.retire_stale_layout(worker["deployment"], row["from_image"])


def receipt(batch):
    return dict(request=batch["request"], before=batch["before"], after=[file_identity(d) for d in batch["after"]],
                previous_adapters=batch["previous_adapters"],
                adapters={row["worker"]: images.worker_in(batch["after"][1], row["worker"])["deployment"]["adapter_digest"]
                          for row in batch["request"]["workers"]}, qualification=batch["qualification"])


def verify_completed(document, wanted, runtime_digest):
    from tools.runtime_upgrade import HISTORY
    journal = Path(document["destination"]) / HISTORY
    if journal.exists():
        for line in reversed(journal.read_text().splitlines()):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            workers = row.get("workers", {})
            if row["to"]["runtime"]["digest"] == runtime_digest and workers.get("request") == wanted:
                if workers["after"] == [file_identity(pool.read_configuration(p)) for p in paths(document)]:
                    return
                break
    raise UpgradeRefusal("no completed runtime upgrade matches these worker images and installed configuration")
