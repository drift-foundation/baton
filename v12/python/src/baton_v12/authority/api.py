"""The two public faces of the authority.

`Authority` is TRUSTED BOOTSTRAP.  It creates, opens and disposes of the store,
and in later cuts it certifies contracts, permits transitions, configures
policy, routes and capabilities, creates Work, reads projections and MINTS
SESSIONS.  It performs no runtime transition itself: a bootstrap that could also
claim would be one object holding both the configuration authority and the
authority it configures.

The minted `AuthoritySession` is the RUNTIME face and arrives in cut 5.  It is
participant-bound: the actor and claimant identity come from the binding and not
from an operand, it accepts only owned exact operand documents, it exposes an
enumerated transition and read surface, and it returns fresh built-ins.  This
module holds its place deliberately rather than leaving the shape to be
discovered later.

CUT 1 IMPLEMENTS CREATION, OPENING AND DISPOSAL ONLY.  Every other method
belongs to a later reviewed cut and is absent rather than stubbed, because a
stub that raises `NotImplementedError` is a method the exported surface claims
to have.
"""

from .core import CAPABILITIES, Core
from .errors import Refusal
from .identity import check_authority_uuid
from .session import _mint_session
from .store import Store

__all__ = ["Authority"]


class Authority:
    """The trusted bootstrap face.

    Construct it through `create` or `open`.  Direct construction takes an
    already-owned `Store`, which is why it is not the documented entry point:
    the two named operations are what carry the non-adoption rules, and a
    constructor that also accepted a path would be a third way in that skipped
    them.
    """

    def __init__(self, store, *, clock=None, new_uuid=None):
        if not isinstance(store, Store):
            raise Refusal(
                "an Authority is constructed from an owned store; use "
                "Authority.create or Authority.open")
        self._core = Core(store, clock=clock, new_uuid=new_uuid)

    @classmethod
    def create(cls, path, *, authority_uuid, clock=None, new_uuid=None):
        """Create a NEW authority at an absent path.

        `clock` and `new_uuid` are injected at trusted bootstrap so tests are
        deterministic.  They are BOOTSTRAP operands and never runtime ones: a
        session that could supply its own clock could date its own evidence, and
        SQLite time and process-local counters are not authority.  Production
        defaults arrive with the transitions that need them, in later cuts.
        """
        check_authority_uuid(authority_uuid)
        return cls(Store.create(path, authority_uuid=authority_uuid),
                   clock=clock, new_uuid=new_uuid)

    @classmethod
    def open(cls, path, *, expected_authority_uuid=None, clock=None, new_uuid=None):
        """Open an EXISTING recognized authority store.

        `expected_authority_uuid` is a compare-and-swap on identity, not a
        default.  Supplying it and being wrong is a refusal; omitting it means
        "whichever authority this is", which is a legitimate thing for an
        operator tool to mean and is never a legitimate thing for a deployment
        that already knows the answer to mean.
        """
        return cls(Store.open(path,
                              expected_authority_uuid=expected_authority_uuid),
                   clock=clock, new_uuid=new_uuid)

    @staticmethod
    def upgrade_store_in_place(path, *, expected_authority_uuid):
        """Job 015: the one supported 10 -> 11 step, for `upgrade-runtime`."""
        return Store.upgrade_in_place(path, expected_authority_uuid=expected_authority_uuid)

    @classmethod
    def open_readonly(cls, path, *, expected_authority_uuid=None, clock=None,
                      new_uuid=None):
        """Open an EXISTING recognized authority store WITHOUT writing to it.

        W126880. The same public face and the same readers, over a store this
        process cannot write: `open` takes a write lock, applies the schema and
        sets a persistent journal mode, which is right for a serving
        deployment and wrong for a separate process that only wants to read
        committed evidence.

        `expected_authority_uuid` KEEPS ITS MEANING exactly. It is a
        compare-and-swap on identity rather than a default, and a deployment
        that already knows which authority it is reading supplies it; omitting
        it means "whichever authority this is", which stays a legitimate thing
        for an operator tool to mean.

        WHAT THE HANDLE CANNOT DO. Every transition on it refuses at this
        store's own boundary before a statement is issued, so a caller holding
        one reads the committed record and performs nothing.
        """
        return cls(
            Store.open_readonly(
                path, expected_authority_uuid=expected_authority_uuid),
            clock=clock, new_uuid=new_uuid)

    @property
    def authority_uuid(self):
        """The durable UUID this store answers to.

        Readable because every assignment identity names it and a consumer
        assembling one needs it.  It is the only fact about the store this face
        exposes: not the path, not the connection, not the schema.
        """
        return self._core.authority_uuid

    def register_team(self, owner, team_uuid, display_name, *, operation_id):
        from . import catalog
        return catalog.register_team(self._core, owner, team_uuid, display_name, operation_id)

    def register_project(self, owner, project_uuid, display_name, team_uuid, source, *, operation_id):
        from . import catalog
        return catalog.register_project(self._core, owner, project_uuid, display_name, team_uuid, source, operation_id)

    def rename_project(self, owner, project_uuid, display_name, *, operation_id):
        from . import catalog
        return catalog.rename_project(self._core, owner, project_uuid, display_name, operation_id)

    def catalog_teams(self):
        from . import catalog
        return catalog.teams(self._core)

    def catalog_projects(self):
        from . import catalog
        return catalog.projects(self._core)

    def catalog_project(self, project_uuid):
        from . import catalog
        return catalog.project(self._core, project_uuid)

    def select_job_project(self, owner, project_uuid, source):
        from . import catalog
        return catalog.select_project(self._core, owner, project_uuid, source)

    def create_project_work(self, owner, **operands):
        from . import catalog
        return catalog.create_project_work(self._core, owner, **operands)

    def admission_permits(self, instance_id):
        from . import drain
        return self._core._store.read_snapshot(lambda: drain.permits(self._core, instance_id))

    def capture_work(self, owner, *, project_uuid, source, display_name, objective,
                     operation_id, labels=()):
        from . import capture
        return capture.capture_work(self._core, owner, project_uuid=project_uuid,
                                    source=source, display_name=display_name, objective=objective,
                                    operation_id=operation_id, labels=labels)

    def load_works(self, owner, *, project_uuid, source, jobs, operation_id):
        """Job 06C: record exported Jobs (checked, all new) in one owner transaction."""
        from . import job_load
        return job_load.load(self._core, owner, project_uuid=project_uuid, source=source, jobs=jobs,
                             operation_id=operation_id)

    def revise_work(self, owner, *, work, operation_id, display_name=None, objective=None):
        """Job 015: append one title/objective revision to a parked Job."""
        from . import objective_revision
        return objective_revision.revise(self._core, owner, work=work, operation_id=operation_id,
                                         display_name=display_name, objective=objective)

    def owner_request(self, owner, *, request_id, verb, arguments):
        """Job 05Q: what an owner command's request id already means -- new,
        bound to exactly this command and arguments, bound to others, or used
        by an act without a binding. Owner-authenticated; a READ."""
        from . import request_binding
        return request_binding.match(self._core, owner, request_id=request_id, verb=verb, arguments=arguments)

    def bind_owner_request(self, owner, *, request_id, verb, arguments, attached=None, act=None):
        """Job 05Q: bind a new request id to its complete arguments and
        perform the command's own act (`act`, a call back into this face) in
        ONE transaction. Journal metadata like `bind_request`: it grants
        nothing, and the act is authorized on its own terms."""
        from . import request_binding
        return request_binding.bind(self._core, owner, request_id=request_id, verb=verb, arguments=arguments,
                                    attached=attached, act=act)

    def work_objective_history(self, work_id):
        """Every title/objective revision of a captured Job, oldest first."""
        from . import capture, objective_revision
        return objective_revision.history(self._core, capture.captured_receipt(self._core, work_id))

    def reserve_work_job(self, owner, **operands):
        from . import nomination
        return nomination.reserve_work_job(self._core, owner, **operands)

    def activate_work_job(self, owner, selection):
        from . import nomination
        return nomination.activate_work_job(self._core, owner, selection)

    def add_prerequisite(self, owner, **operands):
        from . import prerequisites
        return prerequisites.add(self._core, owner, **operands)

    def remove_prerequisite(self, owner, **operands):
        from . import prerequisites
        return prerequisites.remove(self._core, owner, **operands)

    def prerequisite_edge(self, edge_id):
        from . import prerequisites
        return prerequisites.edge(self._core, edge_id)

    def dependents(self, work_id):
        from . import prerequisites
        return prerequisites.dependents(self._core, work_id)

    def prerequisites(self, work_id):
        from . import prerequisites
        return prerequisites.graph(self._core, work_id)

    def job_runs(self, work_id):
        """Ordered Run selections and distinct selected/acting references."""
        from . import run_selection
        return run_selection.read(self._core, work_id)

    def job_archive(self, work):
        """Latest explicit Job visibility receipt, or None (visible)."""
        from . import job_archive
        return job_archive.read(self._core, work)

    def change_job_archive(self, owner, *, work, archived, operation_id, store, operations, control, integration_account=None):
        """Trusted owner composition; S6 supplies authenticated owner and stores."""
        from ..job_manager import job_archive
        return job_archive.change_authorized(store, self, owner, work=work, archived=archived,
            operation_id=operation_id, operations=operations, control=control, integration_account=integration_account)

    def work_selection(self, work_id):
        from . import nomination
        return nomination.work_selection(self._core, work_id)

    def work_snapshot(self):
        """Consistent read-only Work, capture and nomination facts."""
        from .read_snapshot import load
        self = load(self)
        def read():
            from . import progress
            from .. import mail
            latest = progress.latest_by_work(self._core)  # 05N: one read, latest only
            # 092 M4: each Job's mail `{total, new, waiting}` (`mail.summary`), only on a Job that has mail.
            posts = _mail_posts(self._core)
            held = {work_id: mail.summary(dict(posts=rows), owed=mail.owes(self.project_work(work_id)))
                    for work_id, rows in posts.items()}
            return dict(authority_uuid=self.authority_uuid, observed_at=self._core._now(), works=[
                dict(self.project_work(work_id), capture=self.work_capture(work_id),
                     nomination=self.work_selection(work_id), prerequisites=self.prerequisites(work_id),
                     run_selection=self._current_runs(work_id), progress=latest.get(work_id),
                     **({'mail': held[work_id]} if held.get(work_id) else {}))
                for work_id in self.works_with_labels()])
        return self._core._store.read_snapshot(read)

    def _current_runs(self, work_id):
        """03L: the Authority's CURRENT Run selection; the nomination keeps the first Run."""
        runs = self.job_runs(work_id)
        return dict(selected_job_id=runs['selected_job_id'], acting_job_id=runs['acting_job_id'])

    def work_capture(self, work_id):
        from . import capture
        return capture.work_capture(self._core, work_id)

    def work_loaded_by(self, work_id):
        """096: the `job load` request that recorded this Work, or None (`capture.loaded_by`)."""
        from . import capture
        return capture.loaded_by(self._core, work_id)

    def work_project(self, work_id):
        from . import catalog
        return catalog.work_project(self._core, work_id)

    # -- the compact operator-facing Work ID and what it carries --------------
    #
    # `resolve_work` is the one translation from an operator's spelling --
    # compact or full -- to the canonical identity every other operation takes.
    # Discussion threads and tags belong to the Work from capture and follow
    # the Work row through nomination unchanged; none of these operations has
    # any nomination or scheduling effect.

    def resolve_work(self, reference):
        from . import display
        return display.resolve(self._core, reference)

    def work_display_id(self, work_id):
        from . import display
        return display.display_of(self._core, work_id)

    def open_work_thread(self, owner, *, work, thread, operation_id, recorded=None):
        from . import discussion
        return discussion.open_thread(self._core, owner, work=work, thread=thread,
                                      operation_id=operation_id, recorded=recorded)

    def post_work_discussion(self, owner, *, work, thread, body, operation_id, recorded=None):
        """`recorded` ([author, at]) keeps a copied post's original author and time (06C load; 092 M2 continuation)."""
        from . import discussion
        return discussion.post(self._core, owner, work=work, thread=thread, body=body,
                               operation_id=operation_id, recorded=recorded)

    def work_discussion(self, work, thread=None):
        from . import discussion
        return discussion.discussion(self._core, work, thread)

    def work_of_thread(self, thread):
        """092 M2: the Works holding a thread, newest first. A read."""
        from . import discussion
        return discussion.work_of_thread(self._core, thread)

    def set_work_progress(self, owner, *, work, text, operation_id, author=None):
        """05N: a delegated `author` is checked against the instance's worker
        membership, which the Authority binds itself; no caller supplies it."""
        from . import progress
        return progress.set_progress(self._core, owner, work=work, text=text,
                                     operation_id=operation_id, author=author)

    def work_progress(self, work):
        from . import progress
        return progress.history(self._core, work)

    def progress_faults(self, owner, *, work, text, operation_id, author=None):
        """05N: every fault of one proposed progress call, {field: refusal}, by
        the setter's own rules; empty when it records or exactly replays. READ-ONLY."""
        from . import progress
        return progress.faults(self._core, owner, work_id=self.resolve_work(work), text=text,
                               operation_id=operation_id, author=author)

    def tag_work(self, owner, *, work, key, value, operation_id):
        from . import tags
        return tags.tag(self._core, owner, work=work, key=key, value=value,
                        operation_id=operation_id)

    def untag_work(self, owner, *, work, key, operation_id):
        from . import tags
        return tags.untag(self._core, owner, work=work, key=key,
                          operation_id=operation_id)

    def work_tags(self, work):
        from . import tags
        return tags.tags_of(self._core, work)

    # -- configuration -------------------------------------------------------
    #
    # This face CONFIGURES and it does not act.  A bootstrap that could also
    # claim would be one object holding both the configuration authority and
    # the authority it configures -- which is the defect the frozen Node host
    # was corrected for: through one advertised boundary a consumer granted
    # itself the close capability, closed the live Work as that actor, and
    # moved the canonical target with zero proposals and zero receipts.
    #
    # The runtime transitions therefore live on `Core` and reach the outside
    # world only through the participant-bound session, which arrives in cut 5.

    def certify_contract(self, contract, profile="reference"):
        return self._core.certify_contract(contract, profile)

    def withdraw_certification(self, contract):
        return self._core.withdraw_certification(contract)

    def is_certified(self, contract):
        return self._core.is_certified(contract)

    def permit_contract_transition(self, from_contract, to_contract):
        return self._core.permit_contract_transition(from_contract, to_contract)

    def permits_contract_transition(self, from_contract, to_contract):
        return self._core.permits_contract_transition(from_contract, to_contract)

    def set_policy(self, key, value):
        return self._core.set_policy(key, value)

    def policy(self, key, fallback=None):
        return self._core.policy(key, fallback)

    def canonical_target(self):
        return self._core.canonical_target()

    def accept_base(self, acceptance, *, operation_id):
        return self._core.accept_base(acceptance, operation_id=operation_id)

    def grant_capability(self, participant, capability, *, scope=None):
        return self._core.grant_capability(participant, capability,
                                           scope=scope)

    def revoke_capability(self, participant, capability, *, scope=None):
        return self._core.revoke_capability(participant, capability,
                                            scope=scope)

    def holds_capability(self, participant, capability, *, scope=None):
        return self._core.holds_capability(participant, capability,
                                           scope=scope)

    def handles_route(self, route, participant):
        """Whether `participant` is a configured handler of `route`: the
        decision a claim on a Work created there would be authorized by,
        asked BEFORE such a Work is created (W321608, native-labels-3)."""
        return self._core.authorize(participant, route=route) is not None

    def authorize_capability(self, participant, capability, *, scope=None):
        """W16821's ONE DECISION SEAM, as the document it answers with.

        W385624. `holds_capability` above answers a BOOLEAN, which is exactly
        what W16821 corrected: a boolean cannot be recorded beside the act it
        authorized -- it does not say who acted, in which scope, or by which
        grant -- and before this method the decision document was reachable
        only through `Core.authorize`, which this face deliberately does not
        expose. So an owner-facing consumer that must RETAIN its authorization
        provenance (DESIGN REC-8: "Bind owner identity/provenance ...") had a
        choice between composing the document itself out of `principal_of`,
        `grants_of` and `policy_generation` -- provenance the caller wrote --
        and reaching past this face. This is the third answer.

        IT DECIDES ONE CAPABILITY AND NEVER A ROUTE. `Core.authorize` takes
        exactly one of the two and a caller that could name either here would
        be able to ask this surface a question whose answer it then reads as
        the other. Route membership is `handles_route`'s, unchanged.

        THE SCOPE IS THE CALLER'S OPERAND HERE and the Work's row is where its
        callers read it from. That is the same posture `holds_capability` has
        had since W16821 -- it is a READ, and holding a capability is not
        using it -- and every transition that PERFORMS an act still resolves
        its own scope from the row it read inside its own transaction.
        """
        held = self._core.authorize(participant, capability=capability,
                                    scope=scope)
        return None if held is None else held.as_document()

    # -- the principal mapping (W16821) --------------------------------------
    #
    # ON THIS FACE AND NOT ON THE SESSION, for the reason the two faces exist
    # at all: a session that could rebind its own endpoint could move its claim
    # slot, its grants and everything it is attributed for onto another
    # identity.  Binding an address to a principal is a deployment act.

    def bind_endpoint(self, participant, principal):
        return self._core.bind_endpoint(participant, principal)

    def principal_of(self, participant):
        return self._core.principal_of(participant)

    def endpoints_of(self, principal):
        return self._core.endpoints_of(principal)

    def slot_holder_of_principal(self, principal):
        return self._core.slot_holder_of_principal(principal)

    def policy_generation(self):
        return self._core.policy_generation()

    def capabilities_of(self, participant):
        return self._core.capabilities_of(participant)

    def labels_of(self, work_id):
        return self._core.labels_of(work_id)

    # -- W385331: the native handoff reads and their configuration -----------
    #
    # THE READS ARE ON THIS FACE and not only the session's, for the reason the
    # dossier reads are: "what did this Work's participants say to each other"
    # is asked by operators, reviewers and the decision recipient whose
    # disposition is due -- none of whom holds a claim and none of whom should
    # need one. One retained record serves humans and agents alike, and a read
    # receipt is not a prerequisite for anybody's progress.
    #
    # `native_routing` IS CONFIGURATION AND SO IS ITS WRITE. Which address may
    # be asked and which address an unresolved question escalates to is a
    # deployment act of the same kind as granting the capability to answer --
    # so it is set through `set_policy` by whoever holds the deployment, and a
    # session can read neither.

    def native_routing(self):
        return self._core.native_routing()

    def work_messages(self, work_id):
        return self._core.work_messages(work_id)

    def work_message(self, message_id):
        return self._core.work_message(message_id)

    def work_message_reply(self, message_id):
        return self._core.work_message_reply(message_id)

    def work_message_transition(self, message_id):
        return self._core.work_message_transition(message_id)

    def pending_handoff_requests(self, work_id):
        return self._core.pending_handoff_requests(work_id)

    def handoff_escalations(self, work_id):
        return self._core.handoff_escalations(work_id)

    def work_creation(self, work_id):
        """W29400: the act that made this Work, from the Work alone."""
        return self._core.work_creation(work_id)

    def work_label_events(self, work_id):
        return self._core.work_label_events(work_id)

    def works_with_labels(self, *, all_of=(), none_of=()):
        return self._core.works_with_labels(all_of=all_of, none_of=none_of)

    def grants_of(self, participant):
        return self._core.grants_of(participant)

    def decision_of(self, act, act_id):
        return self._core.decision_of(act, act_id)

    def create_work(self, work_id, route, *, operation_id, contract=None,
                    phase="queued", gate=None, scope=None, labels=()):
        """W29400: the public creation face, with an identity and labels.

        `operation_id` is REQUIRED, which is what makes a creation replayable
        and what gives its create-time labels an act to be attributed to. The
        internal `Core.create_work` used to be the only door and took neither.
        """
        if contract is None:
            return self._core.create_work(work_id, route,
                                          operation_id=operation_id,
                                          phase=phase, gate=gate, scope=scope,
                                          labels=labels)
        return self._core.create_work(work_id, route,
                                      operation_id=operation_id,
                                      contract=contract, phase=phase,
                                      gate=gate, scope=scope, labels=labels)

    def add_route_handler(self, route, participant):
        return self._core.add_route_handler(route, participant)

    # -- W321688: the canonical dossier binding ------------------------------
    #
    # ON THE TRUSTED BOOTSTRAP FACE, not the session's, and that is the
    # deliberate part. A dossier address is deployment configuration of the same
    # kind as creating the Work it belongs to: it is allocated once by whoever
    # stands the Work up, and it is not a runtime transition a participant
    # performs against Work it holds. Putting `bind_dossier` on the session
    # would have made a claimant able to rename its own record.
    #
    # THE READS ARE HERE TOO rather than only on the session, because the
    # question "where does this Work's record live" is asked by operators,
    # materializers and reviewers who hold no claim and should need none.

    def bind_dossier(self, work_id, locator, *, operation_id):
        return self._core.bind_dossier(work_id, locator,
                                       operation_id=operation_id)

    def dossier_of(self, work_id):
        return self._core.dossier_of(work_id)

    def dossier_work(self, locator):
        return self._core.dossier_work(locator)

    def record_dossier_evidence(self, work_id, reference, digest, *,
                                operation_id):
        return self._core.record_dossier_evidence(
            work_id, reference, digest, operation_id=operation_id)

    def dossier_evidence(self, work_id):
        return self._core.dossier_evidence(work_id)

    # -- W321689: one command request, one durable meaning -------------------
    #
    # ON THE OPERATOR FACE, beside `accept_base` and for the same reason: it is
    # a composite COMMAND's own act, performed by whoever holds the deployment,
    # and it journals a request rather than performing a transition. A session
    # that could bind requests about Work it does not hold would be keeping a
    # record about somebody else's act.

    def bind_request(self, work_id, request, *, operation_id):
        return self._core.bind_request(work_id, request,
                                       operation_id=operation_id)

    @staticmethod
    def stored_identity(path):
        """What a store says it IS, read-only, without opening it for use.

        W321688 review 2026-10-18T08-48-00Z. THE SUPPORTED OBSERVATION THIS
        BOUNDARY WAS MISSING. `open` REFUSES a store this build does not speak,
        which is correct and is exactly why it cannot answer "which version is
        that file" -- so a recovery check asking the compatibility question had
        no public surface and reached for raw SQL instead. This is that surface:
        the authority's OWN read-only probe, the one `open` itself uses before
        it decides anything, exposed rather than reimplemented.

        It answers a fresh mapping of the recorded metadata, or `None` when the
        file is not a database this build can read at all -- which is an answer
        and not an error. It opens nothing for use, writes no row, creates no
        journal and performs no migration.

        WHAT IT STILL DOES NOT PROMISE, said plainly: `mode=ro` is SQLite's
        guarantee about the DATABASE, and owner M128249 accepted that reading a
        WAL database may create or maintain its `-shm`/`-wal` coordination
        files. A caller that must leave a byte-identical set behind reads a COPY
        and verifies the original afterwards; this method does not pretend that
        guarantee is SQLite's to give.
        """
        from .store import _probe

        return _probe(path)

    # -- projections ---------------------------------------------------------

    def project_work(self, work_id):
        return self._core.project_work(work_id)

    def assignment_of(self, work_id):
        return self._core.assignment_of(work_id)

    def fenced_generations(self, work_id):
        return self._core.fenced_generations(work_id)

    def assignment_events(self, work_id):
        return self._core.assignment_events(work_id)

    def gate_evidence(self, work_id):
        return self._core.gate_evidence(work_id)

    def slot_holder(self, participant):
        return self._core.slot_holder(participant)

    def assert_invariants(self, work_id):
        return self._core.assert_invariants(work_id)

    # -- journal READS ------------------------------------------------------
    #
    # Reads only.  `settle_operation` RETIRES an identity, which is a
    # transition, so it stays on `Core` and reaches the outside world through
    # the participant-bound session in cut 5 -- not through the face that
    # configures the deployment.

    def operation_result(self, operation_id):
        return self._core.operation_result(operation_id)

    def operation_record(self, operation_id):
        return self._core.operation_record(operation_id)

    # -- workflow READS ------------------------------------------------------

    def contract_events(self, work_id):
        return self._core.contract_events(work_id)

    def activities(self, work_id):
        return self._core.activities(work_id)

    def proposal(self, proposal_id):
        return self._core.proposal(proposal_id)

    def proposals_of(self, work_id):
        """W321689: which candidates one Work has published.

        ON THIS FACE and not the session's, for the reason `works_with_labels`
        is here: it answers an INVENTORY question rather than a fact about the
        asker's own assignment, and the asker is an operator -- the human whose
        disposition is due -- who holds no claim and should need none.  A
        session reading it would be reading the publication history of Work it
        may have no part in.
        """
        return self._core.proposals_of(work_id)

    def receipts(self, proposal_id):
        return self._core.receipts(proposal_id)

    def receipt(self, proposal_id, kind):
        return self._core.receipt(proposal_id, kind)

    def integration_attempts(self, proposal_id):
        return self._core.integration_attempts(proposal_id)

    # -- minting the runtime face --------------------------------------------

    def session(self, participant):
        """Mint the narrow runtime handle for ONE participant.

        This is the only route to a transition at all.  The bootstrap face
        performs none of them, which is the whole point of there being two
        faces: a deployment holds this object at start-up and hands out
        sessions, and a session holds no path, no store and no way back to
        here.
        """
        return _mint_session(self._core, participant)

    # -- disposal -------------------------------------------------------------

    def dispose(self):
        """Release the store handle.

        `dispose`, not `close`: `close` is the Baton verb that TERMINALIZES a
        Work, and cut 4 put exactly that verb on the session.  One name meaning
        both "release the file handle" and "end this Work with an outcome" is an
        API that invites the wrong one -- so the collision is removed rather
        than documented.
        """
        self._core.dispose()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.dispose()
        return False


def _mail_posts(core):
    """092 M4: {work_id: [{thread, body}, ...]} of every post in a `mail-*` thread, in publication order, for
    `work_snapshot`'s per-Job `mail`. READ-ONLY, through `read_rows`, so a detached status snapshot answers it
    (`read_snapshot` keeps line 1 of each post, the record `mail.counts` reads). A store an earlier producer wrote
    has no such table and answers {}."""
    from ..records import Records, read_rows
    db = core._store._db
    if isinstance(db, Records):
        if 'work_discussion' not in db.tables:
            return {}
    elif core._store.get("SELECT name FROM sqlite_master WHERE type='table' AND name='work_discussion'") is None:
        return {}
    held = {}
    for row in read_rows(db, 'work_discussion', columns=('work_id', 'thread', 'body'), glob=(('thread', 'mail-*'),), order=('seq',)):
        held.setdefault(row['work_id'], []).append(dict(thread=row['thread'], body=row['body']))
    return held
