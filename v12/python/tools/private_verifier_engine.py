"""Docker exec observations for the credential-free verifier.

The daemon, not candidate-authored JSON, reports child completion. Each create,
start and exec has a durable intent before dispatch. Missing replies hold the
same operation; they do not authorize replacement containers or commands.
This adapter is manager-side only and never mounted into the verifier.
"""
import http.client
import json
import os
import re
import socket
import time
from urllib.parse import quote

from baton_v12.contracts import digest
from baton_v12.worker_manager import private_verifier as contract, tokens
from baton_v12.worker_manager.store import manager_signature, replayed_as_signed


class VerifierDeadline(RuntimeError):
    """The manager's monotonic command deadline, not a child exit code."""


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class DockerAPI:
    """Explicit local manager endpoint. No environment-derived engine endpoint."""
    def __init__(self, socket_path):
        if not os.path.isabs(socket_path):
            contract.refuse("Docker socket is an explicit absolute manager path", "path")
        self.socket_path = socket_path

    def call(self, method, path, body=None, *, timeout=30):
        connection = UnixConnection(self.socket_path, timeout)
        try:
            raw = None if body is None else json.dumps(body).encode()
            connection.request(method, path, body=raw, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read(1 << 20)
            if response.status == 404:
                return None
            # Docker reports an already stopped container as 304. This is an
            # acknowledgement only, and applies exclusively to the stop POST.
            if response.status == 304 and method == "POST" and re.fullmatch(r"/containers/[^/?]+/stop\?t=[0-9]+", path):
                return {}
            if response.status not in (200, 201, 204):
                contract.refuse("Docker refused the verifier operation", "operation")
            return json.loads(data) if data else {}
        except (OSError, http.client.HTTPException, ValueError):
            contract.refuse("Docker verifier operation has an uncertain reply", "operation")
        finally:
            connection.close()

    def start_exec(self, execution_id, *, timeout, sink):
        """Bounded spooling with an absolute deadline, including active output."""
        connection = UnixConnection(self.socket_path, timeout)
        deadline = time.monotonic() + timeout
        try:
            connection.request("POST", "/exec/" + quote(execution_id, safe="") + "/start",
                               body=b'{"Detach":false,"Tty":false}', headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                contract.refuse("Docker exec start is uncertain", "operation")
            def read(size):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise VerifierDeadline()
                sock = connection.sock or response.fp.raw._sock
                sock.settimeout(remaining)
                return response.read1(size)
            while True:
                header = read(8)
                if not header:
                    break
                while len(header) < 8:
                    block = read(8 - len(header))
                    if not block:
                        contract.refuse("Docker exec stream header is incomplete", "operation")
                    header += block
                if header[0] not in (1, 2) or header[1:4] != b"\0\0\0":
                    contract.refuse("Docker exec stream framing is invalid", "operation")
                remaining = int.from_bytes(header[4:], "big")
                while remaining:
                    block = read(min(remaining, 65536))
                    if not block:
                        contract.refuse("Docker exec stream is incomplete", "operation")
                    sink(header[0], block)
                    remaining -= len(block)
        except (OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise VerifierDeadline() from None
            contract.refuse("Docker exec stream ended without completion evidence", "operation")
        finally:
            connection.close()


class Engine:
    """One verifier container, a trusted preparation exec, then exact approved argv.

    `storage` is the manager's source/evidence owner. It validates provisioned
    roots, records bounded stream artifacts, and never accepts paths from code
    inside the candidate. `resources` supplies the existing resource-token owner.
    """
    def __init__(self, control, *, api, storage, resources, uid, gid, clock=time.time):
        if type(uid) is not int or uid <= 0 or type(gid) is not int or gid <= 0:
            contract.refuse("verifier requires an explicit non-root uid and gid", "schema")
        self.control, self.api, self.storage, self.resources = control, api, storage, resources
        self.uid, self.gid, self.clock = uid, gid, clock

    def _id(self, request, phase):
        return "verifier-engine:" + digest({"operation": request["identity"]["operation"], "phase": phase}).split(":")[-1]

    def _read(self, request, phase):
        return replayed_as_signed(self.control, self._id(request, phase), "verifier-engine-" + phase, what="verifier engine " + phase)

    def _write(self, request, phase, value):
        kind = "verifier-engine-" + phase
        return self.control.transact(self._id(request, phase), kind, manager_signature(kind, value), lambda connection: value)

    def _remaining(self, request, ceiling):
        from datetime import datetime
        lease = self.resources.lease(request)
        stop_at = datetime.fromisoformat(lease["permission"]["stop_at"].replace("Z", "+00:00")).timestamp()
        remaining = min(ceiling, stop_at - self.clock(), request["limits"]["stage_deadline"] - self.clock(), request["limits"]["job_deadline"] - self.clock())
        if remaining <= 0:
            contract.refuse("verifier deadline has elapsed")
        return remaining

    def launch(self, request, lease):
        request = contract.request(request)
        if "profile" in request and (self.uid, self.gid) != (request["profile"]["profile"]["uid"], request["profile"]["profile"]["gid"]):
            contract.refuse("verifier user differs from selected profile", "digest")
        roots = self.storage.prepare_runtime(request, uid=self.uid, gid=self.gid)
        # Exactly these roots; no provider state, engine socket, authority store,
        # source checkout or credential mounts can enter this vector.
        targets = {"input": "/input", "work": "/work", "scratch": "/scratch", "home": "/home/verifier", "evidence": "/evidence"}
        if set(roots) != set(targets):
            contract.refuse("verifier storage returned an unsupported root set", "schema")
        paths = [os.path.realpath(roots[k]) for k in targets]
        for key in targets:
            if not os.path.isabs(roots[key]) or os.path.realpath(roots[key]) != roots[key] or "," in roots[key]:
                contract.refuse("verifier mount is substituted or noncanonical", "path")
        if any(a == b or a.startswith(b + "/") or b.startswith(a + "/") for i, a in enumerate(paths) for b in paths[i+1:]):
            contract.refuse("verifier roots overlap", "path")
        limits = request["limits"]
        label = digest(request)
        name = "baton-verifier-" + label.split(":")[-1]
        body = {"Image": request["toolchain"]["image"], "User": f"{self.uid}:{self.gid}",
                "Entrypoint": ["/usr/bin/python3", "-I", "/opt/baton/verifier_idle.py"], "Cmd": [],
                "Env": ["HOME=/home/verifier", "PATH=/usr/local/bin:/usr/bin:/bin"],
                "Labels": {"baton.verifier.request": label, "baton.verifier.operation": request["identity"]["operation"]},
                "HostConfig": {"ReadonlyRootfs": True, "NetworkMode": "none", "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"], "NanoCpus": limits["cpu_millis"] * 1000000,
                    "Memory": limits["memory_bytes"], "MemorySwap": limits["memory_bytes"], "PidsLimit": limits["pids"],
                    "Mounts": [{"Type": "bind", "Source": roots[k], "Target": target, "ReadOnly": k == "input", "BindOptions": {"Propagation": "rprivate"}} for k, target in targets.items()]}}
        tokens.journal_launch(self.control, lease, request["identity"]["operation"])
        self._write(request, "create-intent", {"request_digest": label, "name": name, "body": body})
        created = self.api.call("POST", "/containers/create?name=" + name + "&platform=" + quote(request["toolchain"]["platform"], safe=""), body)
        if created is None or not created.get("Id"):
            contract.refuse("Docker create has no attributable runtime", "operation")
        runtime = {"id": created["Id"]}
        self._write(request, "runtime", runtime)
        if request["schema"] != contract.REQUEST_SCHEMA:
            observed = self.api.call("GET", "/containers/" + runtime["id"] + "/json")
            if observed is None or observed.get("Image") != request["toolchain"]["image"]:
                contract.refuse("verifier runtime image differs from the selected profile", "operation")
        tokens.bind_container(self.control, lease, runtime["id"], launch=request["identity"]["operation"])
        tokens.admit_activation(self.control, lease, container=runtime["id"])
        self.api.call("POST", "/containers/" + runtime["id"] + "/start")
        tokens.settle_activation(self.control, lease, container=runtime["id"], started=True)
        return runtime

    def reconcile(self, request, lease):
        recorded = self._read(request, "runtime")
        intended = self._read(request, "create-intent")
        if intended is None:
            return None
        name = intended["name"] if recorded is None else recorded["id"]
        observed = self.api.call("GET", "/containers/" + quote(name, safe="") + "/json")
        if observed is None:
            return None
        if observed.get("Config", {}).get("Labels", {}).get("baton.verifier.request") != digest(request):
            contract.refuse("reconciled Docker runtime has another request", "operation-collision")
        if request["schema"] != contract.REQUEST_SCHEMA and observed.get("Image") != request["toolchain"]["image"]:
            contract.refuse("reconciled verifier image differs from selection", "operation-collision")
        runtime = {"id": observed["Id"]}
        self._write(request, "runtime", runtime)
        current = tokens.token_of(self.control, lease["domain"], lease["generation"])
        if (current is None or current["owner"] != lease["owner"]
                or current["operation"] != request["identity"]["operation"]
                or current["execution"] != request["identity"]["attempt"]):
            contract.refuse("reconciled verifier has another resource owner", "operation-collision")
        # Read an existing binding during cancellation recovery. Replaying the
        # acting bind operation after a settlement fence correctly refuses.
        if current["container"] is None:
            tokens.bind_container(self.control, lease, runtime["id"], launch=request["identity"]["operation"])
        elif current["container"] != runtime["id"] or current["launch"] != request["identity"]["operation"]:
            contract.refuse("reconciled verifier differs from its bound runtime", "operation-collision")
        # A create/start reply loss never dispatches start again. Recovery can
        # observe a running/exited exact runtime; a created-only runtime holds.
        if observed["State"]["Status"] == "created":
            return None
        current = tokens.token_of(self.control, lease["domain"], lease["generation"])
        if current["activating"] and observed["State"]["Status"] in ("running", "exited", "dead"):
            tokens.settle_activation(self.control, lease, container=runtime["id"], started=True)
        return runtime

    def _exec(self, request, runtime, phase, argv, cwd, environment, ceiling):
        completed = self._read(request, phase + "-completed")
        if completed is not None:
            return completed
        intended = self._read(request, phase + "-intent")
        if intended is not None:
            # The command is never redispatched. Stop the exact container and
            # recover only an engine-observed status; missing streams remain
            # explicitly interrupted even if the recovered child status is zero.
            self.stop(request, runtime)
            status = None
            return {"exit_status": status, "started_at": intended["started_at"],
                    "ended_at": int(self.clock()), "interrupted": True, "command_started": False}
        remaining = self._remaining(request, ceiling)
        if not self.resources.permitted(request, self.resources.lease(request)):
            contract.refuse("verifier permission ended before exec")
        body = {"AttachStdout": True, "AttachStderr": True, "AttachStdin": False,
                "Tty": False, "Privileged": False, "User": f"{self.uid}:{self.gid}",
                "WorkingDir": cwd, "Env": [k + "=" + v for k, v in sorted(environment.items())], "Cmd": argv}
        self._write(request, phase + "-intent", {"runtime": runtime, "body": body, "started_at": int(self.clock())})
        execution = self.api.call("POST", "/containers/" + runtime["id"] + "/exec", body)
        if execution is None or not execution.get("Id"):
            contract.refuse("verifier exec creation is uncertain", "operation")
        self._write(request, phase + "-exec", {"id": execution["Id"]})
        try:
            with self.storage.streams(request, phase) as sink:
                self.api.start_exec(execution["Id"], timeout=remaining, sink=sink)
        except (contract.ContractRefusal, VerifierDeadline) as failure:
            # An uncertain response fences further work and retains the same
            # execution identity. Reconciliation never calls start_exec again.
            self.stop(request, runtime)
            return {"exit_status": None, "started_at": self._read(request, phase + "-intent")["started_at"],
                    "ended_at": int(self.clock()), "interrupted": True, "command_started": False, "timed_out": isinstance(failure, VerifierDeadline)}
        observed = self.api.call("GET", "/exec/" + execution["Id"] + "/json")
        if observed is None or observed.get("Running") is not False or type(observed.get("ExitCode")) is not int or observed.get("ContainerID") != runtime["id"]:
            contract.refuse("Docker supplies no completed child command", "operation")
        return self._write(request, phase + "-completed", {"exit_status": observed["ExitCode"], "started_at": self._read(request, phase + "-intent")["started_at"], "ended_at": int(self.clock()), "exec_id": execution["Id"]})

    def observe(self, request, runtime):
        env = {"HOME": "/home/verifier", "TMPDIR": "/scratch/tmp", "XDG_CACHE_HOME": "/scratch/cache", "XDG_STATE_HOME": "/scratch/state", "PYTHONPYCACHEPREFIX": "/scratch/pycache", "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "BATON_V12_DISK_ROOT": "/scratch/tmp", "BATON_V12_STACK_TEST_ROOT": "/scratch/tmp", "BATON_V12_VENV": "/scratch/venv", "JUST_TEMPDIR": "/scratch/tmp", "PYTHONNOUSERSITE": "1", "PIP_NO_INDEX": "1", "PIP_FIND_LINKS": "/opt/baton/wheels"}
        env["BATON_V12_TEST_SUMMARY"] = "/evidence/accounting.json"
        if request["schema"] != contract.REQUEST_SCHEMA:
            from baton_v12.job_manager.verification_profiles import ENVIRONMENT
            env = dict(ENVIRONMENT)
        service = contract.Service(self.control, resources=None, engine=None, custody=None)
        if service._read(request, "fence") is not None:
            prepared = {"exit_status": None, "started_at": int(self.clock()), "ended_at": int(self.clock()), "interrupted": True, "command_started": False}
        else:
            prepared = self._exec(request, runtime, "prepare", ["/usr/bin/python3", "-I", "/opt/baton/verifier_prepare.py"], "/work", env, request["limits"]["preparation_seconds"])
        command = None
        if prepared["exit_status"] == 0 and not prepared.get("interrupted") and request["schema"] != contract.PREFLIGHT_SCHEMA:
            env["PYTHONPATH"] = ":".join("/work/view/" + request["command"]["cwd"] + "/" + p for p in request["command"]["import_roots"])
            command = self._exec(request, runtime, "command", request["command"]["argv"], "/work/view/" + request["command"]["cwd"], env, request["limits"]["command_seconds"])
        observed = self.stop(request, runtime)
        return self.storage.result(request, runtime, prepared=prepared, command=command, container=observed)

    def stop(self, request, runtime):
        self._write(request, "stop-intent", {"runtime": runtime})
        path = "/containers/" + quote(runtime["id"], safe="")
        reply = self.api.call("POST", path + "/stop?t=" + str(request["limits"]["shutdown_seconds"]), timeout=request["limits"]["shutdown_seconds"] + 5)
        if reply is None:
            contract.refuse("verifier stop runtime is missing; cessation is held", "operation")
        observed = self.api.call("GET", path + "/json")
        if (not isinstance(observed, dict) or observed.get("Id") != runtime["id"]
                or not isinstance(observed.get("State"), dict)
                or observed["State"].get("Running") is not False
                or observed["State"].get("Status") not in ("exited", "dead")
                or not isinstance(observed.get("Config"), dict)
                or not isinstance(observed["Config"].get("Labels"), dict)
                or observed["Config"]["Labels"].get("baton.verifier.request") != digest(request)
                or observed["Config"]["Labels"].get("baton.verifier.operation") != request["identity"]["operation"]):
            contract.refuse("verifier cessation lacks the exact stopped Docker runtime; execution is held", "operation")
        return observed
