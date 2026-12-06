"""Host resource composition for one private verifier execution.

Locks and Docker observations are outside transactions. The existing token owner
keeps permission/cessation separate from the service's candidate verdict.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os

from baton_v12.contracts import digest
from baton_v12.worker_manager import private_verifier as contract, tokens


def instant(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Resources:
    def __init__(self, control, *, root, api, admitted):
        self.control, self.api, self.admitted = control, api, admitted
        self.root = os.path.realpath(root)
        if not os.path.isabs(root) or self.root != root or not os.path.isdir(root):
            contract.refuse("verifier resource root must be provisioned and canonical", "path")
        if os.stat(root).st_mode & 0o077:
            contract.refuse("verifier resource root must be manager-private", "path")

    @contextmanager
    def exclusive(self, request):
        name = digest(request["identity"]["operation"]).split(":")[-1]
        fd = os.open(os.path.join(self.root, name + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def reserve(self, request):
        if not self.admitted(request):
            contract.refuse("verifier admission is no longer permitted")
        limits = request["limits"]
        # Absolute admitted clocks survive reserve/restart and are never reset.
        origin = datetime.fromisoformat(limits["clock_origin"].replace("Z", "+00:00")).timestamp()
        stop_at = min(limits["stage_deadline"], limits["job_deadline"],
                      origin + limits["preparation_seconds"] + limits["command_seconds"],
                      origin + limits["lease_seconds"])
        permission = {"started_at": instant(origin), "stop_at": instant(stop_at),
                      "expires_at": instant(stop_at + limits["shutdown_seconds"]),
                      "policy": request["toolchain"]["profile_digest"]}
        return tokens.acquire(self.control, tokens.domain_of("private-verifier", request["identity"]["operation"]),
            operation=request["identity"]["operation"], execution=request["identity"]["attempt"], permission=permission)

    def lease(self, request):
        service = contract.Service(self.control, resources=None, engine=None, custody=None)
        held = service._read(request, "lease")
        if held is None:
            contract.refuse("verifier has no reserved token")
        return held

    def permitted(self, request, lease):
        current = tokens.token_of(self.control, lease["domain"], lease["generation"])
        return bool(current is not None and current["owner"] == lease["owner"]
            and not any(current[k] for k in ("returned", "expired", "revoked", "timing_ambiguous"))
            and current["settlement_fence"] is None
            and self.control._now() < current["permission"]["stop_at"] and self.admitted(request))

    def dispatch_permitted(self, request):
        # A settled verifier token cannot be reused as coding authority. Ask
        # current admission, including phase/cancellation, under original clocks.
        now = datetime.fromisoformat(self.control._now().replace('Z', '+00:00')).timestamp()
        return self.admitted(request) and now < min(request['limits']['stage_deadline'], request['limits']['job_deadline'])

    def revoke(self, request, lease):
        from baton_v12.worker_manager.store import manager_signature
        kind = "private-verifier-cancellation/1"
        selection = {"operation_id": kind + ":" + request["identity"]["operation"], "request_digest": digest(request)}
        def fence(connection):
            current = tokens.token_of(self.control, lease["domain"], lease["generation"])
            if current is None or current["execution"] != request["identity"]["attempt"] or current["operation"] != request["identity"]["operation"]:
                contract.refuse("verifier cancellation names another token")
            if not current["returned"]:
                tokens._fence_settlement(self.control, lease, selection)
            return selection
        return self.control.transact(selection["operation_id"], kind, manager_signature(kind, selection), fence)

    def settle(self, request, lease, runtime):
        current = tokens.token_of(self.control, lease["domain"], lease["generation"])
        if current is None or current["owner"] != lease["owner"]:
            contract.refuse("verifier settlement names another token")
        if current["returned"]:
            return None
        # No child-written result or stop request can return this resource.
        observed = self.api.call("GET", "/containers/" + runtime["id"] + "/json")
        if (observed is None or observed.get("Id") != runtime["id"]
                or observed.get("State", {}).get("Running") is not False
                or observed.get("State", {}).get("Status") not in ("exited", "dead")
                or observed.get("Config", {}).get("Labels", {}).get("baton.verifier.request") != digest(request)):
            contract.refuse("verifier cessation lacks the exact Docker observation", "operation")
        return tokens.returned(self.control, lease, reclaiming=True, cessation={"domain": lease["domain"],
            "generation": lease["generation"], "launch": request["identity"]["operation"],
            "container": runtime["id"], "stopped": True, "helpers": []})
