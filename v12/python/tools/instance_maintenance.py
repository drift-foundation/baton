"""Online instance backups and journalled, forward-only release orchestration.

This composes the existing drain, conversion, runtime/image and lifecycle owners.
It never bumps a pool generation or restores a store over new activity.
"""
from contextlib import ExitStack, closing, contextmanager
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid

from tools import instance, runtime_upgrade, stack

SNAPSHOT_SCHEMA = "baton.v12.instance-snapshot/1"
UPGRADE_SCHEMA = "baton.v12.instance-upgrade/1"
STORES = ("authority_store", "job_store", "control_store", "integration_store")
CONFIG = ("instance", "deployment", "install_inputs", "record", "identity")


class MaintenanceRefusal(Exception):
    pass


class MoveRefusal(MaintenanceRefusal):
    """09I (DEP-3a): a refusal whose remedy is the export, fresh install and load it carries as exits, not a retry
    of the upgrade, so `upgrade` re-raises it unwrapped."""


def _require(condition, reason):
    if not condition:
        raise MaintenanceRefusal(reason)


def _digest(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _publish(path, value):
    instance.publish(path, value)
    with open(path, "rb") as source:
        os.fsync(source.fileno())
    descriptor = os.open(Path(path).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _binding(document):
    return {key: document[key] for key in ("destination", "authority_uuid")}


@contextmanager
def _lock(root):
    descriptor = os.open(Path(root) / ".maintenance.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as failure:
            raise MaintenanceRefusal("another snapshot or upgrade is active; retry the same command after it ends") from failure
        yield
    finally:
        os.close(descriptor)


def _regular(path):
    mode = Path(path).lstat().st_mode
    _require(stat.S_ISREG(mode), str(path) + " is not a regular file; select the original instance files")
    return stat.S_IMODE(mode)


def _private_directory(place):
    """`place` and its missing ancestors, each made here at an explicit 0700.

    Job 04F: `mkdir(parents=True, mode=0o700)` gives the INTERMEDIATE
    directories the umask's answer, so a snapshot's `db/` was 0775 under umask
    0002. Existing directories are left as they are.
    """
    place = Path(place)
    missing = []
    probe = place
    while not os.path.lexists(probe) and probe != probe.parent:
        missing.append(probe)
        probe = probe.parent
    for one in reversed(missing):
        try:
            os.mkdir(one, 0o700)
        except FileExistsError:
            continue
        descriptor = os.open(one, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fchmod(descriptor, 0o700)
        finally:
            os.close(descriptor)
    _require(place.is_dir() and not place.is_symlink(), str(place) + " is not a directory; select a snapshot location that is one")


def _copy(source, target):
    mode = _regular(source)
    def identity(value):
        return (value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    before = identity(Path(source).stat())
    _private_directory(target.parent)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as reading, open(target, "wb") as writing:
        _require(identity(os.fstat(reading.fileno())) == before, str(source) + " changed during snapshot; retry snapshot")
        shutil.copyfileobj(reading, writing)
        _require(identity(os.fstat(reading.fileno())) == before and identity(Path(source).stat()) == before,
                 str(source) + " changed during snapshot; retry snapshot")
    os.chmod(target, mode)


def _registries(document):
    found = set()
    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "credential_sources" and item:
                    _require(isinstance(item, str) and os.path.isabs(item), "credential registry must be an absolute path; repair the deployment configuration")
                    found.add(item)
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    paths = instance.layout(document["destination"])
    for key in ("deployment", "install_inputs"):
        visit(json.loads(Path(paths[key]).read_bytes()))
    return sorted(found)


def _readonly(path):
    return sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=5, isolation_level=None)


def _backup(reader, destination):
    with closing(sqlite3.connect(destination)) as writer:
        reader.backup(writer)
        _require(writer.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                 str(destination) + " failed integrity_check; investigate the store before retrying snapshot")
        writer.execute("PRAGMA journal_mode=DELETE")


def _ids(paths):
    result = {}
    for key, table, column in (("authority_store", "work", "work_id"), ("job_store", "jobs", "job_id")):
        with closing(_readonly(paths[key])) as connection:
            values = sorted(row[0] for row in connection.execute(f'SELECT "{column}" FROM "{table}"'))
        result[table] = dict(count=len(values), ids=values)
    return result


def verify_snapshot(place, snapshot):
    document = instance.read(place)
    root = Path(snapshot)
    _require(not root.is_symlink(), "snapshot directory is a symlink; select its original directory")
    _regular(root / "snapshot.json")
    record = json.loads((root / "snapshot.json").read_bytes())
    _require(isinstance(record, dict), "snapshot manifest is not an object; select an intact snapshot")
    _require({"schema", "instance", "identity", "version", "commit", "runtime", "include_data", "files", "identities"} <= record.keys(),
             "snapshot manifest is incomplete; select an intact snapshot")
    _require(record.get("schema") == SNAPSHOT_SCHEMA and record.get("instance") == _binding(document),
             "snapshot belongs to another instance; use snapshot --instance with its original selector")
    required = {"instance.json", "deployment.json", "install-inputs.json", "bootstrap.json", "authority-identity.json",
                "db/authority.sqlite3", "db/jobs.sqlite3", "db/control.sqlite3", "db/integration.sqlite3"}
    _require(isinstance(record.get("files"), dict) and required <= record["files"].keys(),
             "snapshot manifest is incomplete; select an intact snapshot")
    for name, held in record["files"].items():
        _require(isinstance(held, dict) and {"mode", "sha256", "source"} <= held.keys(),
                 "snapshot file record is incomplete; select an intact snapshot")
        path = root / name
        _require(not Path(name).is_absolute() and ".." not in Path(name).parts and path.resolve().is_relative_to(root.resolve()),
                 "snapshot has an unsafe path; select an intact snapshot")
        _require(_regular(path) == held["mode"] and _digest(path) == held["sha256"],
                 name + " differs from the snapshot manifest; select an intact snapshot")
    return record


def snapshot(place, *, stream, output=None, include_data=False):
    document = instance.read(place)
    with _lock(document["destination"]):
        return _snapshot(place, stream=stream, output=output, include_data=include_data)


def _snapshot(place, *, stream, output=None, include_data=False):
    from tools.fresh_attempt_ports import DeploymentBinding
    document = instance.read(place)
    paths = instance.layout(document["destination"])
    stamp = document["identity"].get("build_stamp") or {}
    version = str(document["identity"].get("version") or document["runtime"]["digest"][:16])
    version = "".join(c if c.isalnum() or c in "-_." else "_" for c in version)
    parent = Path(document["destination"]).parent / "snapshots"
    target = Path(output) if output else parent / (datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + version)
    _require(target.is_absolute() and target.parent == parent and not parent.is_symlink(),
             "snapshot must be directly in " + str(parent) + "; rerun snapshot with --output there")
    if os.path.lexists(target):
        record = verify_snapshot(place, target)
        _require(record["include_data"] == include_data, "snapshot options differ; choose a new --output")
        print("snapshot already complete " + str(target), file=stream)
        return target
    _private_directory(parent)
    # Configuration publication and lifecycle changes are excluded. Online
    # backup owns its SQLite-internal transaction; never retain a transaction
    # across filesystem work or another store (DESIGN DB-1/DB-4). Each source's
    # data_version must stay unchanged over the entire capture. These overlapping
    # stable intervals prove a common cut; concurrent commits refuse publication.
    with stack.admission(Path(document["state"])), DeploymentBinding(Path(document["destination"]))._publishing(), ExitStack() as held:
        _require(instance.read(place) == document, "instance changed before snapshot acquired its locks; retry snapshot")
        instance.verify(document)
        readers = {}
        source_files = {}
        for key in STORES:
            _regular(paths[key])
            source = Path(paths[key]).stat()
            source_files[key] = (source.st_dev, source.st_ino)
            reader = held.enter_context(closing(_readonly(paths[key])))
            meta = dict(reader.execute("SELECT key,value FROM meta"))
            if key in ("authority_store", "job_store"):
                _require(meta.get("authority_uuid") == document["authority_uuid"],
                         key + " belongs to another Authority; select the original instance stores")
            readers[key] = reader
        versions = {key: reader.execute("PRAGMA data_version").fetchone()[0] for key, reader in readers.items()}
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=parent) as temporary:
            root = Path(temporary)
            sources = {}
            for key in STORES:
                source = Path(paths[key])
                relative = source.relative_to(document["destination"])
                destination = root / relative
                _private_directory(destination.parent)
                _backup(readers[key], destination)
                os.chmod(destination, _regular(source))
                sources[str(relative)] = str(source)
            for key in CONFIG:
                source = Path(paths[key])
                relative = source.relative_to(document["destination"])
                _copy(source, root / relative)
                sources[str(relative)] = str(source)
            for index, source in enumerate(_registries(document)):
                _require(_regular(source) == 0o600, "credential source registry must have mode 0600; run chmod 600 " + shlex.quote(source))
                relative = f"credential-sources/{index}.json"
                _copy(source, root / relative)
                sources[relative] = source
            if include_data:
                # Optional mutable payload is copied only when stopped and
                # settled; online consistency applies to stores/config only.
                runtime_upgrade._stopped(Path(document["state"]))
                from tools.adapter_policy_upgrade import prior_status
                _require(not runtime_upgrade.unresolved(prior_status(document, place)),
                         "optional data still has writers; drain and stop before snapshot --include-data")
                for name in ("repo", "workers", "deployment-state", "logs"):
                    source = Path(document["destination"]) / name
                    if source.exists():
                        _require(not source.is_symlink(), "optional data root is a symlink; use snapshot without --include-data")
                        for path in source.rglob("*"):
                            _require(not path.is_symlink(), "optional data contains a symlink; use snapshot without --include-data")
                            if path.is_file():
                                relative = path.relative_to(document["destination"])
                                _copy(path, root / relative)
                                sources[str(relative)] = str(path)
            files = {name: dict(sha256=_digest(root / name), mode=_regular(root / name), source=source)
                     for name, source in sorted(sources.items())}
            record = dict(schema=SNAPSHOT_SCHEMA, instance=_binding(document), identity=document["identity"],
                          version=version, commit=stamp.get("commit"), runtime=document["runtime"],
                          include_data=include_data, files=files,
                          identities=_ids({key: str(root / Path(paths[key]).relative_to(document["destination"])) for key in STORES}))
            for key, reader in readers.items():
                source = Path(paths[key]).stat()
                _require(not Path(paths[key]).is_symlink() and (source.st_dev, source.st_ino) == source_files[key],
                         key + " was replaced during capture; retry snapshot with the original --instance")
                _require(reader.execute("PRAGMA data_version").fetchone()[0] == versions[key],
                         key + " changed during capture; retry snapshot when store writers are briefly idle")
            for name in files:
                with open(root / name, "rb") as source:
                    os.fsync(source.fileno())
            _publish(root / "snapshot.json", record)
            os.rename(root, target)
            descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    print("snapshot complete " + str(target), file=stream)
    return target


def _command(command, operands):
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if "LD_LIBRARY_PATH_ORIG" in environment:
        environment["LD_LIBRARY_PATH"] = environment["LD_LIBRARY_PATH_ORIG"]
    elif getattr(sys, "frozen", False):
        environment.pop("LD_LIBRARY_PATH", None)
    result = subprocess.run([str(command), *map(str, operands)], capture_output=True, text=True, env=environment, timeout=180)
    _require(result.returncode == 0, "command refused: " + shlex.join([str(command), *map(str, operands)]) + "; " + (result.stderr or result.stdout)[-1500:])
    return result.stdout


def _conversion_plan(paths):
    from baton_v12.authority import schema as authority_schema
    from baton_v12.job_manager import schema as job_schema
    from tools import authority_conversion, job_store_conversion
    result = []
    for key, current, source, converter in (("authority_store", authority_schema.SCHEMA_VERSION, 9, authority_conversion),
                                           ("job_store", job_schema.SCHEMA_VERSION, job_store_conversion.SOURCE_VERSION, job_store_conversion)):
        version = _schema_version(paths[key])
        if version != current and not (key == "authority_store" and version in authority_schema.IN_PLACE_FROM):
            # Job 015: an IN_PLACE_FROM Authority needs no converter; the
            # runtime upgrade below migrates it (10 -> 11) under its intent.
            _require(version == source, f"{key} schema {version} has no converter to {current}; install an intermediate forward release with upgrade --distro INTERMEDIATE")
            result.append(converter)
    return result


def _schema_version(path):
    with closing(_readonly(path)) as connection:
        return int(dict(connection.execute("SELECT key,value FROM meta"))["schema_version"])


def _refuse_unconverted_jobs(paths, document, distro):
    """09I (084L, DESIGN SCH-1c/DEP-3a): an instance whose Job store (PATHS) is at a format this build converts no
    further refuses, as a `MoveRefusal`, BEFORE the upgrade's first effect (superseded journal, drain, stop, snapshot), naming the move as exits (`store.move_exits`): schema 18 by the
    converter's own format check (`job_store_conversion._shapes`), the previous release's format (which this release
    exports read-only, `store.EXPORT_READABLE`) by its export with the NEW release DISTRO's command (INSTALL.md,
    "Move to a later release"), a fresh install and load."""
    from baton_v12 import exits
    from baton_v12.job_manager.store import EXPORT_READABLE, move_exits
    from baton_v12.job_manager import schema as job_schema
    from tools import job_export, job_store_conversion, stack_command
    if job_store_conversion.TARGET_VERSION == EXPORT_READABLE[-1]:
        return  # a build the in-place converter still carries
    if (version := _schema_version(paths["job_store"])) == job_schema.SCHEMA_VERSION:
        return
    if version == job_store_conversion.SOURCE_VERSION:
        try:
            job_store_conversion._shapes(document)
        except job_store_conversion.ConversionRefusal as refused:
            raise MoveRefusal(str(refused)) from refused  # its exits travel by the cause chain (`exits.carried`)
    if version == EXPORT_READABLE[0]:
        raise exits.attach(MoveRefusal(
            f"job_store schema {version} is the previous release's format and this build converts no store in place; "
            f"move the instance's Jobs by export, fresh install and load. Nothing was changed"),
            move_exits(instance.own_argv(dict(instance.layout(document["destination"]),
                                              command=str(Path(distro) / stack_command.COMMAND)),
                                         ["job", "export", "--output", "<jobs.json>"]),
                       "export the instance's Jobs with this release's command, which reads that format read-only",
                       job_export.load_argv("<jobs.json>"), job_export.LOAD_FILL))


def _converted_status_reader(document, snapshot, status_file):
    """Old build's pre-conversion read, bound to the backed-up configuration.

    After cutover the old engine cannot read the new format. Conversion owners
    have verified the copies; the new runtime still validates current stores
    against its prepared worker policy through its ordinary reader.
    """
    record = verify_snapshot(Path(document["destination"]) / "instance.json", snapshot)
    for name in ("deployment.json", "install-inputs.json"):
        _require(_digest(Path(document["destination"]) / name) == record["files"][name]["sha256"],
                 "configuration changed after the pre-conversion read; investigate before retrying upgrade")
    status = json.loads(Path(status_file).read_bytes())
    _require(not runtime_upgrade.unresolved(status), "pre-conversion status is not settled; inspect upgrade-settled-status.json")
    return status


def upgrade(place, distro, *, stream, worker_images=None, wait_seconds=600, command=_command, sleep=time.sleep, monotonic=time.monotonic):
    from tools import adapter_policy_upgrade
    document = instance.read(place)
    with _lock(document["destination"]):
        runtime_upgrade._running_is(distro)
        target = instance.manifest(distro)
        paths = instance.layout(document["destination"])
        journal = Path(document["destination"]) / "upgrade.json"
        wanted = adapter_policy_upgrade.selection(worker_images) if worker_images else None
        retry = shlex.join([str(Path(distro) / "baton-v12-stack"), "upgrade", "--instance", str(place), "--distro", str(distro)] +
                           (["--worker-images", str(worker_images)] if worker_images else []))
        try:
            # Before any effect, the superseded-journal publish included: a Job store this build moves only by
            # export, fresh install and load refuses here, saying nothing was changed.
            _refuse_unconverted_jobs(paths, document, distro)
            record = json.loads(journal.read_bytes()) if journal.exists() else None
            operands = dict(instance=_binding(document), runtime=target, workers=wanted)
            if record and record["operands"] != operands:
                if record["phase"] == "convert":
                    # No cutover has been selected: a repaired forward build
                    # may replace the failed converter without restoring data.
                    instance.verify(document)
                    backup = verify_snapshot(place, record["snapshot"])
                    _require(document["runtime"] == backup["runtime"], "runtime changed during failed conversion; finish the recorded upgrade first")
                    _publish(journal.with_name("upgrade-superseded-" + record["operation_id"] + ".json"), record)
                else:
                    _require(record["phase"] == "complete", "a different upgrade is pending; retry its recorded distro " + record["distro"])
                record = None
            if record is None:
                instance.verify(document)
                from tools import bootstrap
                bootstrap._identity_of(Path(distro) / "baton-v12-stack", target, str(distro))
                deployment = json.loads(Path(document["deployment"]).read_bytes())
                providers = [w for w in deployment.get("workers", []) if w["deployment"].get("provider_contract")]
                _require(not providers or wanted is not None, "provider workers require --worker-images PLAN; repeat upgrade with the complete image selection")
                _conversion_plan(paths)  # unsupported formats refuse before draining
                record = dict(schema=UPGRADE_SCHEMA, operands=operands, distro=str(Path(distro).resolve()),
                              operation_id="upgrade-" + uuid.uuid4().hex, phase="drain",
                              snapshot=str(Path(document["destination"]).parent / "snapshots" /
                                           (datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + document["runtime"]["digest"][:16])))
                _publish(journal, record)
            _require(record.get("schema") == UPGRADE_SCHEMA, "unknown upgrade journal; inspect upgrade.json before retrying")
            _require(record.get("phase") in ("drain", "wait", "stop", "snapshot", "convert", "cutover", "runtime", "start", "verify", "complete"),
                     "unknown upgrade phase; inspect upgrade.json before retrying upgrade")
            def advance(phase):
                record["phase"] = phase
                _publish(journal, record)
            old_command = document["command"]
            common = ["--instance", str(place)]
            from tools import cli_renames

            # 01L S6e: THE OLD AND THE NEW RUNTIME EACH IN ITS OWN SPELLING,
            # read from the identity the selector records for exactly the
            # runtime bytes it names (`instance.verify` binds them) -- never by
            # trying one spelling and swallowing its refusal.
            def spoken(selected, operands):
                return cli_renames.spoken_by(selected["identity"], operands)
            if record["phase"] == "drain":
                drain = json.loads(command(old_command, spoken(document, ["manager", "drain-status", *common])))
                if drain["drain"]["open"] is None:
                    command(old_command, spoken(document, ["manager", "drain-admissions", *common, "--operation-id", record["operation_id"], "--reason", "forward runtime upgrade"]))
                advance("wait")
            if record["phase"] == "wait":
                deadline = monotonic() + wait_seconds
                while True:
                    status = json.loads(command(old_command, ["status", *common, "--json", "--archive", "all"]))
                    unresolved = runtime_upgrade.unresolved(status)
                    if not unresolved:
                        break
                    _require(monotonic() < deadline, "attempts have not ended: " + "; ".join(unresolved))
                    sleep(min(1, max(0, deadline - monotonic())))
                advance("stop")
            if record["phase"] == "stop":
                command(old_command, spoken(document, ["stop", *common]))
                status = json.loads(command(old_command, ["status", *common, "--json", "--archive", "all"]))
                _require(not runtime_upgrade.unresolved(status), "attempts remain unresolved after stop")
                status_file = Path(document["destination"]) / "upgrade-settled-status.json"
                _publish(status_file, status)
                record["settled_sha256"] = _digest(status_file)
                advance("snapshot")
            if record["phase"] == "snapshot":
                _snapshot(place, stream=stream, output=record["snapshot"])
                record["identities"] = verify_snapshot(place, record["snapshot"])["identities"]
                advance("convert")
            if record["phase"] == "convert":
                converters = _conversion_plan(paths)
                settled = str(Path(document["destination"]) / "upgrade-settled-status.json")
                _require(_digest(settled) == record["settled_sha256"], "settled status changed; preserve upgrade.json and investigate before retrying upgrade")
                # Prepare and verify every copy before the first cutover. A
                # failed conversion leaves original stores/runtime runnable.
                for converter in converters:
                    # Job 04V: a refusal inside upgrade names the upgrade as the command to rerun.
                    converter.convert(place, settled, stream=stream, retry=retry)
                    if converter.__name__ == "tools.job_store_conversion" and any(c.__name__ == "tools.authority_conversion" for c in converters):
                        from tools import authority_conversion, job_status
                        def staged_reader(settings, *, clock=None):
                            deployment = json.loads(Path(document["deployment"]).read_bytes())
                            deployment["authority_store"] = authority_conversion.names(paths["authority_store"])["converted"]
                            with tempfile.NamedTemporaryFile(mode="w", dir=document["destination"], suffix=".json") as draft:
                                json.dump(deployment, draft)
                                draft.flush()
                                return job_status.read(dict(settings, BATON_V12_STAGE_EXECUTION_CONFIG=draft.name), clock=clock)
                        converter.verify(place, stream=stream, reader=staged_reader)
                    else:
                        converter.verify(place, stream=stream)
                record["converters"] = [c.__name__ for c in converters]
                advance("cutover")
            if record["phase"] == "cutover":
                from tools import authority_conversion, job_store_conversion
                converters = {c.__name__: c for c in (authority_conversion, job_store_conversion)}
                for name in record["converters"]:
                    converters[name].cutover(place, stream=stream)
                advance("runtime")
            if record["phase"] == "runtime":
                prior_reader = None
                if record["converters"]:
                    _require(_digest(Path(document["destination"]) / "upgrade-settled-status.json") == record["settled_sha256"],
                             "settled status changed after conversion; investigate before retrying upgrade")
                    prior_reader = lambda selected, _place: _converted_status_reader(selected, record["snapshot"], Path(document["destination"]) / "upgrade-settled-status.json")
                _require(instance.manifest(distro) == target, "selected distro changed; restore the recorded distro bytes before retrying upgrade")
                selected_images = None
                if record["operands"]["workers"] is not None:
                    selected_images = Path(document["destination"]) / "upgrade-worker-images.json"
                    _publish(selected_images, record["operands"]["workers"])
                runtime_upgrade.upgrade(place, distro, stream=stream, worker_images=selected_images, prior_reader=prior_reader)
                advance("start")
            if record["phase"] == "start":
                installed = instance.read(place)
                command(installed["command"], spoken(installed, ["start", *common]))
                advance("verify")
            if record["phase"] in ("verify", "complete"):
                installed = instance.read(place)
                instance.verify(installed)
                _require(installed["runtime"]["digest"] == target["digest"], "installed identity does not match the selected distro")
                _require(_ids(paths) == record["identities"], "Job/Work/Run identity sets or counts changed; investigate concurrent creation before retrying upgrade")
                drain = json.loads(command(installed["command"], spoken(installed, ["manager", "drain-status", *common])))
                _require(drain["drain"]["open"] is not None, "admissions were resumed during upgrade; run "
                         + shlex.join([installed["command"], *spoken(installed, ["manager", "drain-admissions", *common,
                                                                                 "--operation-id", "NEW-ID", "--reason", "REASON"])])
                         + " before retrying")
                record["identity"] = installed["identity"]
                advance("complete")
                print("upgrade complete; identity " + json.dumps(installed["identity"], sort_keys=True) + "; admissions remain drained", file=stream)
                print("Next: " + shlex.join([installed["command"], *spoken(installed, ["manager", "resume-admissions", *common,
                                            "--epoch", str(drain["drain"]["open"]["epoch"]), "--operation-id", "OWNER-NEW-ID"])]), file=stream)
                return 0
        except MoveRefusal:
            raise
        except Exception as failure:
            raise MaintenanceRefusal(str(failure) + "; fix forward, then retry: " + retry) from failure
