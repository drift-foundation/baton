"""W361912 — ORDINARY CREATION, THROUGH THE REAL COMMAND AND A REAL INSTALL.

Every earlier claim of this Work proved the operation and its ports against
documents and stand-in owners. This suite is the one the PLAN's current
milestone asks for: the supported CLI, against an instance this fixture
really INSTALLS, with the deployment's own stores, its own Authority, its own
install document and the real additive binding that publishes into it and
prepares again.

WHAT IS REAL. `tools.bootstrap.main` installs the destination; the deployment
configuration, the Authority, the identity, the selector and the install
document are its own. `tools.job_manager.main` is entered with the operator's
argv -- there is no helper here that composes the operation's operands. Behind
it `creation.create_template_job` runs under the Job store's lock and the
instance guard, and `creation_ports.NewJobBinding` publishes the Job entry
into `install-inputs.json` and calls `bootstrap.prepare` on it.

WHAT STANDS IN, NAMED. The one-folder RUNTIME is a directory carrying the
launcher's name and a file beside it -- `test_bootstrap`'s own stand-in, whose
docstring explains why: a frozen bundle cannot be built here and nothing in
this suite executes it. `_identity_of` is patched for the same reason, exactly
as that suite patches it. The CONTROL STORE is created by this fixture with
one `ControlStore.open`, which is what a deployment's manager does on its
first run; the creation opens it READ-ONLY and reads nothing from it but the
instance guard. No container engine, no provider, no serving loop and no
version control: `--no-repositories` is passed and the installed workers'
sources are directories.

WHAT DRIVING IT FOUND. Three defects, all of them invisible to a fixture that
composed the ports itself, all fixed in this candidate:

  * `install-inputs.json` was never written by anything. Its reader's
    docstring said `bootstrap.install` wrote it; nothing did, so on a real
    install EVERY additive binding -- an ordinary creation's and a fresh
    attempt's -- refused with "there is nothing here to add to".
  * the document `install` is handed is not the document `prepare` accepts:
    `main` adds the resolved `authority_uuid` for the selector and that
    member is SUPERSEDED as an input. Keeping it made the first binding
    refuse with "nothing reads authority_uuid".
  * the servability question was asked without the task the Job is being
    created with, so a Job whose submitted input identity is its own task's
    was compared against the INSTALLED one and refused as unservable by a
    pool that could serve it.
"""

import contextlib
import io
import json
import os
import re
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import ControlStore

from tools import bootstrap, job_manager
from tools.creation_ports import instance_identity
from tools.fresh_attempt_ports import BindingRefusal

from tests.tools import test_bootstrap


def fixture_job_id(name):
    """Deterministic UUIDv4-shaped operands for tests, never client generation."""
    import hashlib
    import uuid
    return str(uuid.UUID(bytes=name.encode()[:12].ljust(12, b"\0") + hashlib.sha256(name.encode()).digest()[:4], version=4))


class ConnectedCreationCase(test_bootstrap.ValidFixture):
    """One really installed instance, and the real command against it.

    `ValidFixture` is `test_bootstrap`'s own: a bootstrap input document whose
    workers are the ACCEPTED stage fixture's, a state root outside the
    checkout, and this instance's Authority identity persisted before anything
    is composed -- which is the fresh-install order itself.
    """

    def setUp(self):
        super().setUp()
        # Job 032: credential custody preflight proves every configured
        # registry and the sources it names. The workers these cases compose
        # name `<root>/credential-sources.json`, so it exists, private.
        source = Path(self.root, "fixture-credential")
        source.write_text("deterministic fixture credential")
        source.chmod(0o600)
        registry = Path(self.root, "credential-sources.json")
        registry.write_text(json.dumps({"schema": "baton.user-credential-sources/1",
            "sources": [{"provider": "claude", "reference": "operator-file:w202663-development",
                         "path": str(source)}]}))
        registry.chmod(0o600)

    def document(self, **members):
        members.setdefault("owner_participant", "baton.slaw")
        return super().document(**members)

    def stand_in_runtime(self):
        """A directory shaped like a one-folder bundle, and nothing more."""
        source = Path(self.root) / "stand-in-distro"
        (source / "_internal").mkdir(parents=True, exist_ok=True)
        (source / "baton-v12-stack").write_text("a stand-in for the launcher")
        (source / "_internal" / "lib.so").write_text("stand-in bytes")
        return str(source)

    def installed(self, **members):
        """One instance, installed by the real installer."""
        members.setdefault("owner_participant", "baton.slaw")
        document = self.document(**members)
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "operator-inputs.json")
        Path(inputs).write_text(json.dumps(document))
        said = {"command": "baton-v12-stack", "frozen": True,
                "python": "3.13.7", "platform": "Linux", "machine": "x86_64",
                "schema_assets": {"agent-session-1.0": 10,
                                  "input-manifest-template": 30,
                                  "worker-control-1.0": 20},
                "native_rpds": str(Path(self.stand_in_runtime())
                                   / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(
                bootstrap, "_identity_of",
                lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(
                ["--inputs", inputs, *test_bootstrap.placing(self.state),
                 "--distro", self.stand_in_runtime(), "--no-repositories"],
                stream=out)
        self.assertEqual(code, 0, out.getvalue())
        self.owned = instance_identity(self.state)
        # THE MANAGER'S FIRST RUN, standing in: a deployment's control store
        # is created when its manager first opens it, and the creation opens
        # it read-only.
        with ControlStore.open(self.owned["control_store"],
                               incarnation="manager-1",
                               clock=lambda: "2026-09-02T00:00:00.000Z"):
            pass
        self.register_creation_project()
        return self.state, out.getvalue()

    def register_creation_project(self):
        from baton_v12.authority import Authority
        from tools import instance, project_catalog
        from tests.job_manager.project_fixture import PROJECT, TEAM
        from baton_v12.job_manager import JobStore
        with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                           incarnation="fixture-project", clock=job_manager._utc_clock()):
            pass
        selector = instance.layout(self.state)["instance"]
        owner = project_catalog._authenticate(instance.read(selector), selector)
        workers = [w for w in self.configuration()["workers"] if w["role"] == "implementation"]
        self.creation_projects = {}
        with Authority.open(self.owned["authority_store"]) as authority:
            authority.register_team(owner, TEAM, "Fixture team", operation_id="fixture-team")
            for index, worker in enumerate(workers):
                project = PROJECT if index == 0 else fixture_job_id("project-" + worker["worker_id"])
                authority.register_project(owner, project, "Fixture project", TEAM,
                                           worker["deployment"]["nominated_source"], operation_id="fixture-project-" + str(index))
                self.creation_projects[worker["worker_id"]] = project
        self.creation_project = PROJECT

    def argv(self, task="cli-first", statement="The first CLI task.",
             **named):
        held = ["--store", self.owned["job_store"], "--incarnation", "cli-1",
                "--authority-uuid", self.owned["authority_uuid"],
                "create", "--instance", self.state,
                "--control", self.owned["control_store"],
                "--authority", self.owned["authority_store"],
                "--task", task, "--statement", statement,
                "--acceptance", "The CLI creates a bound, servable Job.",
                "--work-scope", "v12/python/tools/job_manager.py"]
        if not hasattr(self, "creation_project"):
            self.register_creation_project()
        named.setdefault("project", self.creation_projects.get(named.get("implementation_worker"), self.creation_project))
        named.setdefault("job_id", fixture_job_id("job-" + task))
        # 07U (owner ruling 2026-12-19): an operator's creation names its template; these cases mean the first one.
        named.setdefault("template", "implementation-review/1")
        import uuid
        named.setdefault("request_file", os.path.join(self.root, "request-" + str(uuid.uuid4()) + ".json"))
        for name, value in named.items():
            held += ["--" + name.replace("_", "-"), str(value)]
        return held

    def created(self, **named):
        """One ordinary creation, through `job_manager.main`."""
        said = io.StringIO()
        code = job_manager.main(self.argv(**named), stream=said)
        return code, said.getvalue()

    def refused(self, expected=ContractRefusal, **named):
        """One creation this command refuses.

        THE REFUSAL IS AN EXCEPTION, which is this CLI's shape for every
        command: `job_manager.main` parses, dispatches and catches nothing, so
        a typed refusal reaches the caller rather than becoming an exit code.
        That is not this Work's choice -- `submit`, `fresh-attempt` and
        `status` all behave this way -- and a case that expected exit 2 would
        be asserting a surface nothing here has.
        """
        said = io.StringIO()
        with self.assertRaises(expected) as caught:
            job_manager.main(self.argv(**named), stream=said)
        return caught.exception, said.getvalue()

    def submitted(self, job_id):
        """The stage rows a SUBMISSION writes, which a reservation does not."""
        from baton_v12.job_manager import submission as job_rows

        store, _creation = self.rows()
        return [dict(one) for one in job_rows.stage_rows(store)
                if one["job_id"] == job_id]

    def answered(self, **named):
        code, said = self.created(**named)
        self.assertEqual(code, 0, said)
        return json.loads(said)

    def configuration(self):
        return json.loads(
            Path(self.owned["configuration"]
                 if "configuration" in self.owned
                 else os.path.join(self.state, "deployment.json")).read_text())

    def install_document(self):
        return json.loads(
            Path(os.path.join(self.state, "install-inputs.json")).read_text())

    def creation_requests(self):
        """Every creation request row this instance's Job store holds (the durable Job identity reservation)."""
        if not os.path.exists(self.owned["job_store"]):
            return []
        store, _creation = self.rows()
        return [tuple(one) for one in store._connection.execute("SELECT request_id, state FROM creation_requests")]

    def bindings(self):
        return {one["job_id"]: one
                for one in self.configuration().get("job_bindings") or []}

    def job_work(self, job_id=fixture_job_id("job-cli-first")):
        """W386365: the Work an ordinary Job is created under -- its own,
        named from this instance's Authority and the Job identity."""
        from baton_v12.job_manager import creation

        return creation.generated_work_id(self.owned["authority_uuid"],
                                          job_id)

    def rows(self):
        from baton_v12.job_manager import JobStore, creation

        store = JobStore.open(self.owned["job_store"],
                              authority_uuid=self.owned["authority_uuid"],
                              incarnation="reader-1",
                              clock=lambda: "2026-09-02T00:00:00.000Z")
        self.addCleanup(store.close)
        return store, creation


class TheNativeRoutingThroughTheRealInstaller(ConnectedCreationCase):
    """W385331 R4a (review 2026-11-20T20-53-37Z): a malformed routing
    address is refused by the REAL installer before anything durable exists,
    and a refused repeat leaves the installed selection unchanged. The
    positive path -- install, supported composition, ordinary `/3` creation
    -- is `TheReusableInstanceComposesHandoffCapableWorkers` below, which
    composes its workers through `pool compose-worker --template` rather than
    patching a fixture's manifests.
    """

    ROUTING = {"reviewer": "baton.reviewer", "decision_recipient": "baton.slaw"}

    def authority(self):
        from baton_v12.authority import Authority

        held = Authority.open(self.owned["authority_store"],
                              expected_authority_uuid=self.owned["authority_uuid"])
        self.addCleanup(held.dispose)
        return held

    def refused_install(self, routing):
        """The real installer, refusing: exit 2, the refusal said, and
        nothing durable at the destination -- no selector, no record, no
        configuration, no Authority store, no install document."""
        document = self.document(jobs=[], line_declared_base="a" * 40,
                                 canonical_target_id="target-1",
                                 native_handoff_routing=routing)
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "operator-inputs-bad.json")
        Path(inputs).write_text(json.dumps(document))
        out = io.StringIO()
        code = bootstrap.main(
            ["--inputs", inputs, *test_bootstrap.placing(self.state),
             "--distro", self.stand_in_runtime(), "--no-repositories"],
            stream=out)
        said = out.getvalue()
        self.assertEqual(code, 2, said)
        self.assertIn("refused:", said)
        self.assertIn("a participant is team.member", said)
        for name in ("instance.json", "install-inputs.json", "deployment.json",
                     "justfile", "distro"):
            self.assertFalse(os.path.exists(os.path.join(self.state, name)),
                             name)
        places = bootstrap.layout(self.state)
        for name in ("record", "configuration", "authority_store"):
            self.assertFalse(os.path.exists(places[name]), name)
        return said

    def test_a_malformed_decision_recipient_is_refused_before_any_effect(self):
        """The reviewer's own public-path probe (`evidence/review-385364/
        operator-probe.py`), now refused where it must be."""
        said = self.refused_install({"reviewer": "baton.reviewer",
                                     "decision_recipient": "not-an-address"})
        self.assertIn("decision_recipient", said)

    def test_a_malformed_reviewer_is_refused_before_any_effect(self):
        self.refused_install({"reviewer": "reviewer-without-a-team",
                              "decision_recipient": "baton.slaw"})

    def test_a_refused_repeat_leaves_the_installed_routing_unchanged(self):
        """A valid install, then a one-operand repeat naming a malformed
        address: refused, and the policy and install document stand."""
        from baton_v12.authority import messages

        self.installed(jobs=[], line_declared_base="a" * 40,
                       canonical_target_id="target-1",
                       native_handoff_routing=dict(self.ROUTING))
        before = Path(os.path.join(self.state, "install-inputs.json")).read_bytes()
        bad = dict(self.install_document(),
                   native_handoff_routing={"reviewer": "baton.reviewer",
                                           "decision_recipient": "nobody"})
        inputs = os.path.join(self.root, "operator-inputs-repeat.json")
        Path(inputs).write_text(json.dumps(bad))
        out = io.StringIO()
        code = bootstrap.main(["--inputs", inputs], stream=out)
        self.assertEqual(code, 2, out.getvalue())
        self.assertIn("a participant is team.member", out.getvalue())
        self.assertEqual(
            Path(os.path.join(self.state, "install-inputs.json")).read_bytes(),
            before)
        self.assertEqual(self.authority().native_routing(),
                         dict(self.ROUTING, schema=messages.ROUTING_SCHEMA))


class TheInstallKeepsTheDocumentItConsumed(ConnectedCreationCase):
    """The first defect, and the smallest one to state.

    An additive binding prepares from this instance's own install document.
    Nothing wrote it, so there was nothing to add to.
    """

    def test_a_real_install_leaves_a_preparable_input_document(self):
        self.installed()
        place = os.path.join(self.state, "install-inputs.json")
        self.assertTrue(os.path.isfile(place))
        document = self.install_document()
        # IT IS AN INPUT DOCUMENT, not the emitted configuration.
        self.assertEqual(document["schema"], bootstrap.SCHEMA)
        self.assertIn("jobs", document)
        # AND IT IS THE ONE `prepare` ACCEPTS: the superseded member `main`
        # adds for the selector is not in it.
        self.assertNotIn("authority_uuid", document)
        bootstrap.prepare(document, stream=io.StringIO())

    def test_the_installer_says_where_it_put_it(self):
        _destination, said = self.installed()
        self.assertIn("install-inputs.json", said)


class TheInstallerInputIsOwnedOrRefused(ConnectedCreationCase):
    """W361912 review 2026-10-26T23-51-22Z: custody over the document I added.

    The first version of that write used `_publish`, which renames a `.tmp`
    into place and asks nobody about either name. The reviewer's probe proved
    the three consequences, and these cases are those three plus the retry:

      a regular `install-inputs.json` carrying foreign bytes was OVERWRITTEN
        and the install still published a selector;
      a LINK at the temporary name was followed by the write and then
        promoted onto the real name by the rename;
      and a failure after the write LEFT the document behind, which the
        comment beside it claimed it did not.

    The correction uses the patterns this module already has for the justfile
    and the selector: `custody` refuses a foreign name before any effect, the
    write is exclusive and no-follow with no temporary at all, the identity is
    pinned from the moment the file exists, and the unwind removes it only
    while it is still the file this attempt made.
    """

    def inputs_place(self):
        return os.path.join(self.state, "install-inputs.json")

    def foreign(self, place, body="FOREIGN\n"):
        """Somebody else's bytes, at a name this install derives."""
        Path(os.path.dirname(place)).mkdir(parents=True, exist_ok=True)
        Path(place).write_text(body)
        return place

    def refused_install(self, **members):
        """One install this destination refuses, with its output."""
        document = self.document(**members)
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "operator-inputs.json")
        Path(inputs).write_text(json.dumps(document))
        said = {"command": "baton-v12-stack", "frozen": True,
                "python": "3.13.7", "platform": "Linux", "machine": "x86_64",
                "schema_assets": {"agent-session-1.0": 10,
                                  "input-manifest-template": 30,
                                  "worker-control-1.0": 20},
                "native_rpds": str(Path(self.stand_in_runtime())
                                   / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(
                bootstrap, "_identity_of",
                lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(
                ["--inputs", inputs, *test_bootstrap.placing(self.state),
                 "--distro", self.stand_in_runtime(), "--no-repositories"],
                stream=out)
        return code, out.getvalue()

    def nothing_was_published(self):
        """No selector, no runtime, no justfile: the install had no effect."""
        for name in ("instance.json", "distro", "justfile"):
            self.assertFalse(
                os.path.lexists(os.path.join(self.state, name)), name)

    def no_selector_and_every_effect_retained(self, said):
        """The ending of an install that DID have effects before it refused.

        W376956: `nothing_was_published` is the right question for a refusal
        that comes before any effect, and the wrong one after it. Under the
        selected pre-deletion retention a failure past the copy leaves its own
        runtime and justfile in place, so what has to hold is that no SELECTOR
        was published, that every effect is named as retained, and that the
        report claims no removal.
        """
        self.assertFalse(
            os.path.lexists(os.path.join(self.state, "instance.json")),
            "a selector was published by a refused install")
        for name in ("distro", "justfile"):
            place = os.path.join(self.state, name)
            self.assertTrue(os.path.lexists(place), place)
            self.assertIn("retained " + place, said)
        self.assertIn("RETAINED", said)
        # NO REMOVAL IS CLAIMED ANYWHERE in the output -- not by the cleanup
        # lines and not by the refusal. ("Nothing was deleted." belongs to the
        # OSError refusal `main` prints; these cases end in a BootstrapRefusal
        # with its own sentence, so the property is asserted on the absence of
        # a removal claim rather than on that one pointer.)
        self.assertNotIn("unwound", said)
        self.assertNotIn("could not remove", said)

    def test_a_foreign_regular_input_document_is_refused_untouched(self):
        self.foreign(self.inputs_place())
        code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertIn("install-inputs.json", said)
        self.assertEqual(Path(self.inputs_place()).read_text(), "FOREIGN\n")
        self.nothing_was_published()

    def test_a_link_at_the_input_name_is_refused_and_its_target_survives(self):
        target = self.foreign(os.path.join(self.root, "elsewhere.json"))
        Path(os.path.dirname(self.inputs_place())).mkdir(parents=True,
                                                         exist_ok=True)
        os.symlink(target, self.inputs_place())
        code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertTrue(os.path.islink(self.inputs_place()))
        self.assertEqual(Path(target).read_text(), "FOREIGN\n")
        self.nothing_was_published()

    def test_a_dangling_link_at_the_input_name_is_refused(self):
        Path(self.state).mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.join(self.root, "nothing-here.json"),
                   self.inputs_place())
        code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertTrue(os.path.islink(self.inputs_place()))
        self.assertFalse(os.path.exists(
            os.path.join(self.root, "nothing-here.json")))
        self.nothing_was_published()

    def test_a_link_at_the_temporary_name_is_refused_and_not_followed(self):
        """The reviewer's second consequence, closed twice over.

        `custody` refuses this name, and the write that used to follow it does
        not exist any more -- the document is created exclusively at its own
        name with no rename. So the foreign target survives and nothing is
        promoted onto the real name.
        """
        target = self.foreign(os.path.join(self.root, "temporary-target.json"))
        Path(self.state).mkdir(parents=True, exist_ok=True)
        os.symlink(target, os.path.join(self.state,
                                        "install-inputs.json.partial"))
        code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertEqual(Path(target).read_text(), "FOREIGN\n")
        self.assertFalse(os.path.lexists(self.inputs_place()))
        self.nothing_was_published()

    def test_a_selector_failure_RETAINS_what_this_attempt_made(self):
        """The third consequence: the cleanup now covers the input document.

        W376956: AND COVERING IT MEANS RETAINING AND NAMING IT. This case read
        `..._removes_only_what_this_attempt_made` and asserted
        `unwound <input document>`, the absent runtime and a SUCCEEDING retry.
        The owner selected pre-deletion fail-closed retention instead --
        `unlinkat` names an entry and never an inode, so the destructive call
        cannot be bound to the object the ownership proof was about -- and
        under it the input document is kept, named, and the destination stays
        occupied so the retry refuses. The name moved with the behaviour
        because a case whose title asserts a removal that no longer happens is
        worse than a red one.

        This is the FOURTH file of this outcome. The three pinned ones were
        converted in earlier claims; these two cases are the same conversion
        in the suite that drives `main` end to end, and they were red until
        now.
        """
        from tools import instance as instances

        def refusing(place, selector):
            raise instances.InstanceRefusal("the fixture refuses the selector")

        with mock.patch.object(instances, "create", refusing):
            code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        # THE INPUT DOCUMENT IS THIS ATTEMPT'S, AND IT STAYS, named as ours.
        self.assertIn("retained " + self.inputs_place(), said)
        self.assertIn("this attempt made the installer input document", said)
        self.assertTrue(os.path.isfile(self.inputs_place()))
        # NO HALF INSTALL IS PUBLISHED: no selector, and the runtime and
        # justfile that were made are named rather than deleted.
        self.no_selector_and_every_effect_retained(said)
        # AND THE RETRY REFUSES THE OCCUPIED DESTINATION, naming what is
        # there. That is what retention means operationally: a failed attempt
        # does not clear the ground for the next one, and nothing repairs or
        # replaces the residue.
        code, again = self.refused_install()
        self.assertEqual(code, 2, again)
        self.assertIn("already", again)
        self.assertTrue(os.path.isfile(self.inputs_place()))

    def test_an_input_replaced_during_the_failure_is_left_alone(self):
        """A path is not an identity, and the unwind knows the difference.

        The document is REPLACED between its creation and the failure, so the
        file this attempt made is gone and somebody else's is at that name.
        Removing it would be this attempt deleting bytes it did not write.
        """
        from tools import instance as instances

        def refusing(place, selector):
            # RENAMED OVER, not rewritten in place: a file created and then
            # unlinked at the same path can be handed the same inode back,
            # and then "replaced" would be indistinguishable from "ours".
            # The replacement is allocated before the original is gone.
            beside = self.inputs_place() + ".somebody-else"
            Path(beside).write_text("SOMEBODY ELSE\n")
            os.replace(beside, self.inputs_place())
            raise instances.InstanceRefusal("the fixture refuses the selector")

        with mock.patch.object(instances, "create", refusing):
            code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertEqual(Path(self.inputs_place()).read_text(),
                         "SOMEBODY ELSE\n")
        self.assertIn("no longer the installer input document", said)
        # W376956: THEIR BYTES SURVIVE EITHER WAY, and now by construction:
        # the cleanup makes no removal at all, so there is no window for a
        # replacement to be deleted in. The identity check that used to be the
        # protection still runs, and what it decides is which of the three
        # things the report SAYS about the path -- not whether it is deleted.
        self.assertIn("not this attempt's", said)
        self.no_selector_and_every_effect_retained(said)

    def test_a_stale_tmp_link_cannot_be_followed_because_none_is_used(self):
        """The reviewer's exact second setup, and why it is now inert.

        Their probe put a LINK at `install-inputs.json.tmp` -- the name
        `_publish` renames from -- and the write followed it. That name is not
        used by anything now: the document is created exclusively at its own
        name. So this install SUCCEEDS with the link untouched, which is a
        stronger answer than refusing it would be.
        """
        target = self.foreign(os.path.join(self.root, "tmp-target.json"))
        Path(self.state).mkdir(parents=True, exist_ok=True)
        os.symlink(target, self.inputs_place() + ".tmp")
        self.installed()
        self.assertEqual(Path(target).read_text(), "FOREIGN\n")
        self.assertTrue(os.path.isfile(self.inputs_place()))
        self.assertFalse(os.path.islink(self.inputs_place()))
        # AND THE CREATION OVER IT STILL WORKS.
        self.assertEqual(self.answered()["job_id"], fixture_job_id("job-cli-first"))

    def test_a_successful_install_owns_the_document_it_wrote(self):
        """And it is a regular file this install created, not a link."""
        self.installed()
        place = self.inputs_place()
        self.assertTrue(os.path.isfile(place))
        self.assertFalse(os.path.islink(place))
        # NO TEMPORARY IS LEFT, because none is used.
        self.assertFalse(os.path.lexists(place + ".partial"))
        self.assertFalse(os.path.lexists(place + ".tmp"))
        # AND A SECOND INSTALL INTO THE SAME DESTINATION IS REFUSED, naming
        # what it would have replaced rather than replacing it.
        code, said = self.refused_install()
        self.assertEqual(code, 2, said)
        self.assertTrue(os.path.isfile(place))


class TheConnectedCreation(ConnectedCreationCase):
    """The milestone: the real command, the real install, one Job."""

    def test_the_installed_job_create_schedule_spelling_creates_the_same_job(self):
        """01L S6b: `job create --schedule` (Run store triple after the verb,
        as an operator types it) is the installed creation; `manager create`
        is refused naming it, and nothing is created by the refusal."""
        from tools import command_errors, stack_command
        self.installed()
        argv = self.argv()
        verb = argv.index("create")
        with self.assertRaisesRegex(command_errors.CommandRefusal, "is now `job create`; use `baton-v12-stack job create .*--schedule"):
            stack_command.main(["manager", *argv])
        said = io.StringIO()
        with mock.patch("sys.stdout", said):
            from tools import cli_renames  # 05A: the installed flag spellings
            code = stack_command.main(cli_renames.flag_user(["job", "create", "--schedule", *argv[:verb], *argv[verb + 1:]]))
        self.assertEqual(code, 0, said.getvalue())
        held = json.loads(said.getvalue())
        self.assertEqual(held["job_id"], fixture_job_id("job-cli-first"))
        self.assertEqual(held["work_id"], self.job_work())

    def test_job_create_takes_its_stores_from_the_instance(self):
        """059 addendum (05B review): `--control` and `--authority` are the
        instance's own; omitted, both are derived from --instance, and a value
        naming another store refuses before any effect."""
        self.installed()
        argv = self.argv(task="from-instance", statement="Stores from the instance.")
        for flag in ("--control", "--authority"):
            at = argv.index(flag)
            del argv[at:at + 2]
        said = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=said), 0, said.getvalue())
        self.assertEqual(json.loads(said.getvalue())["job_id"], fixture_job_id("job-from-instance"))
        other = os.path.join(self.root, "other-control.sqlite3")
        with self.assertRaisesRegex(ContractRefusal, "--control " + re.escape(other) + " is not this instance's control store .*omit --control"):
            job_manager.main(self.argv(task="elsewhere", statement="Never created.", control=other), stream=io.StringIO())
        self.assertEqual(self.submitted(fixture_job_id("job-elsewhere")), [])

    def test_the_command_creates_binds_and_submits_one_job(self):
        self.installed()
        held = self.answered()
        self.assertEqual(held["job_id"], fixture_job_id("job-cli-first"))
        # W386365: ITS OWN WORK, not the one the install's Job runs under.
        self.assertEqual(held["work_id"], self.job_work())
        self.assertNotEqual(held["work_id"], self.work)
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["template"]["origin"], "request")
        # EVERY DIGEST IS DERIVED: the operator named none.
        self.assertEqual(held["source"]["policy_digest"],
                         self.config["policy_digest"])
        self.assertTrue(held["source"]["input_digest"].startswith("sha256:"))
        # THE BINDING IS PUBLISHED INTO THE CONFIGURATION.
        bound = self.bindings()
        self.assertIn(fixture_job_id("job-cli-first"), bound)
        self.assertEqual(bound[fixture_job_id("job-cli-first")]["job_work_id"],
                         self.job_work())
        self.assertEqual(bound["job-a"]["job_work_id"], self.work)
        self.assertEqual(bound[fixture_job_id("job-cli-first")]["source_worker_id"], "impl-a")
        # AND INTO THE INSTALL DOCUMENT, additively: the Job the install
        # already named is still there.
        named = [one["job_id"] for one in self.install_document()["jobs"]]
        self.assertEqual(named, ["job-a", fixture_job_id("job-cli-first")])
        # THE SUBMISSION IS ADMITTED and the Job carries its own task.
        store, creation = self.rows()
        self.assertEqual(held["submission_id"], "sub-" + fixture_job_id("job-cli-first"))
        task = creation.job_task_of(store, fixture_job_id("job-cli-first"))
        self.assertIsNotNone(task)
        document = json.loads(task)
        self.assertEqual(document["task_id"], fixture_job_id("job-cli-first"))
        self.assertIn("The first CLI task.", document["instructions"])
        # AND EVERY RESOLVED STAGE HAS A WORKER THAT CAN SERVE IT -- 084L4 (owner Round 12, "workers can fulfil any
        # role"): either worker, whatever role it was configured with.
        self.assertEqual(held["servable"],
                         {"implementation": ["impl-a", "review-a"], "review": ["impl-a", "review-a"]})

    def test_a_scheduled_creation_grants_the_owner_close_and_approve_in_its_scope(self):
        """08X question 1 (review r1): `job create --schedule` binds the Job, and the binding repeats the
        composition, which grants the owner OWNER_GRANTS in the new Work's scope -- the deployment scope, where
        parked, captured and loaded Jobs also live. Before 08X that was the only path to them: the owner grants are
        withdrawn here first, as a 12.14.3 install that never scheduled a Job holds them."""
        from baton_v12.authority import Authority
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        with Authority.open(self.owned["authority_store"]) as authority:
            for capability in ("approve", "integrate", "close", "start-phase"):
                authority.revoke_capability("baton.slaw", capability, scope="scope:deployment")
        held = self.answered()
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            scope = authority.project_work(held["work_id"])["scope"]
            self.assertEqual(scope, "scope:deployment")
            for capability in ("close", "approve"):
                self.assertTrue(authority.holds_capability("baton.slaw", capability, scope=scope), capability)
            for capability in ("verify", "review"):
                self.assertFalse(authority.holds_capability("baton.slaw", capability, scope=scope), capability)

    def test_a_created_job_carries_the_verification_it_named(self):
        """W321608: through the real command and the real install, two
        defined Jobs on one installed task -- one naming its own verification,
        one not -- each receive their intended instructions and verification;
        nothing of the installation was written per Job.
        081 (Drift pilot 28): the creation reply and `job status` name that argv in a top-level `verification`."""
        self.installed()
        before = Path(self.owned["configuration"]).read_bytes() \
            if "configuration" in self.owned else None
        first = self.answered()
        self.assertEqual(first["verification"], ["python3", "-c", "raise SystemExit(0)"])
        argv = self.argv(task="cli-verified", statement="The verified task.")
        argv += ["--verification", "python3", "--verification=-c",
                 "--verification", "raise SystemExit(3)"]
        said = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=said), 0,
                         said.getvalue())
        answer = json.loads(said.getvalue())
        store, creation = self.rows()
        verified = json.loads(creation.job_task_of(store, fixture_job_id("job-cli-verified")))
        plain = json.loads(creation.job_task_of(store, fixture_job_id("job-cli-first")))
        self.assertEqual(verified["verification"],
                         ["python3", "-c", "raise SystemExit(3)"])
        self.assertEqual(plain["verification"],
                         ["python3", "-c", "raise SystemExit(0)"])
        self.assertIn("The verified task.", verified["instructions"])
        self.assertNotEqual(verified["instructions"], plain["instructions"])
        self.assertEqual(answer["job_id"], fixture_job_id("job-cli-verified"))
        self.assertEqual(answer["verification"], ["python3", "-c", "raise SystemExit(3)"])
        # `job status` reads it through the one status read (`job_status.read`'s Run `verification`).
        from contextlib import redirect_stdout
        from tools import instance, work_show
        shown = io.StringIO()
        with redirect_stdout(shown):
            self.assertEqual(work_show.main(["--instance", instance.layout(self.state)["instance"],
                                             "--work", self.job_work(fixture_job_id("job-cli-verified"))]), 0)
        self.assertEqual(json.loads(shown.getvalue())["verification"], ["python3", "-c", "raise SystemExit(3)"])
        self.assertEqual(sorted(self.bindings()),
                         sorted(["job-a", fixture_job_id("job-cli-first"), fixture_job_id("job-cli-verified")]))
        # THE SAME COMMAND AGAIN CONVERGES; another verification is refused.
        said = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=said), 0)
        self.assertEqual(json.loads(said.getvalue())["job_id"],
                         fixture_job_id("job-cli-verified"))
        changed = argv[:-1] + ["raise SystemExit(4)"]
        with self.assertRaises(ContractRefusal):
            job_manager.main(changed, stream=io.StringIO())
        del before

    def test_a_corrupt_task_reads_unknown_verification_and_never_hides_other_jobs(self):
        """081 review r1 (K, C-c): the status read's `verification` is contained per Run. A Job whose task
        document its delivery reader refuses (here emptied) reads UNKNOWN with that refusal; every other Job of
        the same read still carries its own argv, and the read itself never fails."""
        from tools import instance, job_status
        self.installed()
        first = self.answered()
        verified = self.answered(task="cli-verified", statement="The verified task.")
        store, _creation = self.rows()
        with store._connection:
            store._connection.execute("UPDATE template_jobs SET task_document = '' WHERE job_id = ?", (first["job_id"],))
        selected = instance.read(instance.layout(self.state)["instance"])
        jobs = {job["job_id"]: job for job in job_status.read(instance.settings(selected))["jobs"]}
        self.assertEqual(jobs[first["job_id"]]["verification"]["state"], "UNKNOWN")
        self.assertIn("task_document is durable text", jobs[first["job_id"]]["verification"]["reason"])
        self.assertEqual(jobs[verified["job_id"]]["verification"], ["python3", "-c", "raise SystemExit(0)"])

    def test_two_ordinary_creations_bind_two_jobs(self):
        self.installed()
        self.answered()
        self.answered(task="cli-second", statement="The second CLI task.")
        named = [one["job_id"] for one in self.install_document()["jobs"]]
        self.assertEqual(named, ["job-a", fixture_job_id("job-cli-first"), fixture_job_id("job-cli-second")])
        self.assertEqual(sorted(self.bindings()),
                         sorted(["job-a", fixture_job_id("job-cli-first"), fixture_job_id("job-cli-second")]))
        store, creation = self.rows()
        first = json.loads(creation.job_task_of(store, fixture_job_id("job-cli-first")))
        second = json.loads(creation.job_task_of(store, fixture_job_id("job-cli-second")))
        self.assertNotEqual(first["instructions"], second["instructions"])


class TheReusableInstanceServesDefinedJobs(ConnectedCreationCase):
    """W321608: the complete supported path from reusable product
    configuration to a reusable instance, then two ordinary Jobs.

    Instance-only install with its repositories prepared (no worker, no Job,
    the source commit named once) -> two workers composed by `pool
    compose-worker` from this build's own documents plus ordinary operator
    configuration -> the one-operand repeat bootstrap that configures them
    AND clones their sources from the instance's own target -> two `manager
    create` invocations with distinct instructions and verification. No
    dossier document, no hand-sealed manifest, no per-Job installation, and
    no fixture effect on the filesystem: the only stand-in is the `git`
    process boundary, whose every call is asserted. CREATION is what this
    proves; the Jobs are not run here.
    """

    BASE = "a" * 40
    SOURCE = "/srv/the-owners-source"

    def git(self, issued):
        def runner(argv, **named):
            issued.append(list(argv))
            if argv[1] == "clone":
                place = Path(argv[-1])
                (place / "objects" / "info").mkdir(parents=True, exist_ok=True)
                (place / "refs").mkdir(parents=True, exist_ok=True)
                (place / "HEAD").write_text("ref: refs/heads/main\n")
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if "rev-parse" in argv and "--verify" not in argv:
                return SimpleNamespace(returncode=0, stdout=argv[2],
                                       stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return runner

    def installed_with_repositories(self, issued, **members):
        # THE CHECKPOINT PROFILE IS THE DETERMINISTIC SEAM every connected
        # serving case uses (`test_connected_startup`, `test_job_task_delivery`):
        # the line is materialized without version control, so dispatch is
        # proved up to the engine boundary and no git process runs.
        from tests.job_manager.test_review_driver import Profile
        self.profile_seam = Profile.simulating(self)
        document = self.document(workers=[], jobs=[],
                                 line_declared_base=self.BASE,
                                 canonical_target_id=self.BASE,
                                 checkpoint_profile=self.profile_seam.name,
                                 **members)
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "operator-inputs.json")
        Path(inputs).write_text(json.dumps(document))
        said = {"command": "baton-v12-stack", "frozen": True,
                "python": "3.13.7", "platform": "Linux", "machine": "x86_64",
                "schema_assets": {"agent-session-1.0": 10,
                                  "input-manifest-template": 30,
                                  "worker-control-1.0": 20},
                "native_rpds": str(Path(self.stand_in_runtime())
                                   / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(
                bootstrap, "_identity_of",
                lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(
                ["--inputs", inputs, *test_bootstrap.placing(self.state),
                 "--distro", self.stand_in_runtime(),
                 "--repository-source", self.SOURCE],
                stream=out, runner=self.git(issued))
        self.assertEqual(code, 0, out.getvalue())
        self.owned = instance_identity(self.state)
        with ControlStore.open(self.owned["control_store"],
                               incarnation="manager-1",
                               clock=lambda: "2026-09-02T00:00:00.000Z"):
            pass

    def test_two_defined_jobs_run_on_one_product_configured_instance(self):
        from tools import pool
        from baton_v12.worker_manager import source_boundary

        issued = []
        self.installed_with_repositories(issued)
        before = self.configuration()
        self.assertEqual(before["workers"], [])
        self.assertEqual([one[-1] for one in issued if one[1] == "clone"],
                         [os.path.join(self.state, "repo", "target.git"),
                          os.path.join(self.state, "repo", "workspace")])
        # THE INSTALLED TASK DOCUMENT is ordinary configuration: one file the
        # operator places inside the instance.
        task_place = os.path.join(self.state, "state", "task",
                                  "installed-task.json")
        os.makedirs(os.path.dirname(task_place), exist_ok=True)
        held = json.loads(Path(self.config["task_document"]).read_bytes())
        held["task_id"] = "installed-task"
        Path(task_place).write_bytes(json.dumps(held, sort_keys=True).encode())
        record_path = ("work/records/2026/08/finding-v12-work-tags/findings/"
                       "finding-v12-work-label-protocol-cli")
        record = Path(self.checkout, record_path)
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Finding\n")
        (record / "PLAN.md").write_text("# Plan\n")
        workers = []
        for worker_id, role, participant in (
                ("impl-a", "implementation", "baton.impl-a"),
                ("review-a", "review", "baton.reviewer")):
            answer = pool.composed(
                before, template_version=pool.TEMPLATE_VERSION, worker_id=worker_id, role=role,
                participant=participant,
                image_reference="baton-v12-worker:test",
                image_digest=self.config["image_digest"],
                cli_build="2.1.247", network=self.config["network"],
                credential_sources=os.path.join(self.root,
                                                "credential-sources.json"),
                credentials=["claude=operator-file:w202663-development"],
                workspace_group=self.config["workspace_group"],
                task_document=task_place, record_path=record_path,
                checkout=self.checkout,
                # M385234: the native path selects the image's marker; the
                # verb writes nothing without an explicit selection.
                verifier_layout=source_boundary.image_layout_marker(),
                provider_selection=dict(provider="claude", requested_model="claude-opus-5-5", reported_identity="claude-opus-5-5",
                                        cli_build="2.1.247", reasoning_level="medium"))
            manifest = answer["worker"]["deployment"]["input_manifest"]
            # PROVENANCE IS THIS INSTANCE'S (review 2026-11-19T06-06-42Z).
            self.assertEqual(manifest["record_binding"]["path"], record_path)
            self.assertEqual(manifest["retention_policy_digest"],
                             before["retention_policy_digest"])
            from baton_v12.contracts import frozen
            from tools import next_run_bindings
            template = frozen.input_manifest_template()
            for name in next_run_bindings.BOUND_MEMBERS:
                self.assertNotEqual(manifest[name], template[name], name)
            workers.append(answer["worker"])
        for worker in workers:
            self.assertFalse(os.path.exists(
                worker["deployment"]["nominated_source"]))
        # THE ONE-OPERAND REPEAT: the instance document, its state_root, the
        # derived selections it already holds, and the two composed workers.
        # It clones each worker's source from the instance's own target.
        carried = {name: before[name]
                   for name in ("integration_target", "integration_workspace")
                   if before.get(name)}
        document = self.document(workers=workers, jobs=[],
                                 checkpoint_profile=self.profile_seam.name,
                                 line_declared_base=self.BASE,
                                 canonical_target_id=self.BASE, **carried)
        updated = os.path.join(self.root, "updated-inputs.json")
        Path(updated).write_text(json.dumps(document))
        mark = len(issued)
        said = io.StringIO()
        self.assertEqual(bootstrap.main(
            ["--inputs", updated, "--repository-source", self.SOURCE],
            stream=said, runner=self.git(issued)), 0, said.getvalue())
        target = os.path.join(self.state, "repo", "target.git")
        self.assertEqual(
            [one for one in issued[mark:] if one[1] == "clone"],
            [["git", "clone", "--no-local", target,
              os.path.join(self.state, "repo", "source-impl-a")],
             ["git", "clone", "--no-local", target,
              os.path.join(self.state, "repo", "source-review-a")]])
        self.assertIn(["git", "-C", target, "cat-file", "-e",
                       self.BASE + "^{commit}"], issued[mark:])
        for worker in workers:
            self.assertTrue(os.path.isdir(
                worker["deployment"]["nominated_source"]))
        after = self.configuration()
        self.assertEqual([one["worker_id"] for one in after["workers"]],
                         ["impl-a", "review-a"])
        self.assertRegex(after["workers"][0]["deployment"]["profile_name"],
                         "^claude-[0-9a-f]{64}$")  # W02W: named by content
        # AND THE ROOTS A MANAGER STARTS IN EXIST (review 2026-11-19T05-23-45Z):
        # the manager's own workspace check accepts the configured store.
        from baton_v12.worker_manager import workspaces

        self.assertEqual(bootstrap.prerequisite_report(document), [])
        for worker in after["workers"]:
            for name in bootstrap.PREREQUISITE_ROOTS:
                self.assertTrue(os.path.isdir(worker["deployment"][name]),
                                name)
        workspaces.check_workspace_storage(
            after["workers"][0]["deployment"]["workspace_storage"],
            physical=False)
        # THE REAL MANAGER COMPOSITION STARTS IDLE OVER THIS INSTANCE (review
        # 2026-11-19T05-33-40Z): configured capacity, zero bound Jobs, no
        # receipt session minted, honest zeros from a real sweep and status,
        # and not one engine call.
        from baton_v12.job_manager import JobStore, reconcile, status, sweep
        from baton_v12.worker_manager import ControlStore
        from tests.job_manager import fixtures
        from tests.tools.test_single_worker import Engine
        from tools import stage_execution

        profile_seam = self.profile_seam

        def composed_now(engine=None):
            engine = engine if engine is not None else Engine()
            job_store = JobStore.open(self.owned["job_store"],
                                      authority_uuid=self.owned["authority_uuid"],
                                      incarnation="idle-proof",
                                      clock=lambda: fixtures.NOW)
            self.addCleanup(job_store.close)
            control = ControlStore.open(self.owned["control_store"],
                                        incarnation="idle-proof",
                                        clock=lambda: fixtures.NOW)
            self.addCleanup(control.close)
            composed = stage_execution.operations_from(
                self.configuration(), job_store, control, engine_run=engine,
                credential_provider=lambda provider, reference: "a-secret",
                clock=lambda: fixtures.NOW, checkout=self.checkout,
                checkpoint_profile=profile_seam)
            self.addCleanup(composed.close)
            return job_store, composed, engine

        job_store, idle, engine = composed_now()
        self.assertIsNone(idle.sessions)
        report = sweep(job_store, idle, now=fixtures.NOW)
        self.assertEqual(report.get("acts", []), [])
        self.assertEqual(status(job_store, idle,
                                observed_at=fixtures.NOW)["jobs"], [])
        self.assertEqual(engine.vectors, [])
        idle.close()
        job_store.close()
        # AN EXPLICIT ROUTE NO CONFIGURED IMPLEMENTATION WORKER HANDLES IS
        # REFUSED BEFORE ANY WORK OR JOB EXISTS (W321608, native-labels-3):
        # the first create on an idle instance makes the derived Work, and a
        # Work on an unhandled route could never be claimed.
        from baton_v12.authority.api import Authority

        def authority():
            opened = Authority.open_readonly(
                self.owned["authority_store"],
                expected_authority_uuid=self.owned["authority_uuid"])
            self.addCleanup(opened.dispose)
            return opened

        workers = {one["worker_id"]: one
                   for one in self.configuration()["workers"]}
        derived = (workers["impl-a"]["deployment"]["input_manifest"]
                   ["work_ref"]["work_id"])
        unserved = self.argv(task="labels-zero", statement="Never created.")
        unserved += ["--route", "baton.impl"]
        with self.assertRaises(ContractRefusal) as caught:
            job_manager.main(unserved, stream=io.StringIO())
        self.assertIn("baton.impl", caught.exception.message)
        self.assertIn("baton.impl-a", caught.exception.message)
        self.assertIsNone(authority().work_creation(derived))
        self.assertEqual(self.bindings(), {})
        self.assertEqual(self.install_document().get("jobs") or [], [])
        # TWO ORDINARY JOBS, input-only, each with its own instructions and
        # its own verification; the installation is not written per Job.
        configured = json.dumps(self.configuration()["workers"],
                                sort_keys=True)
        first = self.argv(task="labels-one", statement="The first slice.")
        first += ["--verification", "python3", "--verification=-c",
                  "--verification", "raise SystemExit(1)"]
        second = self.argv(task="labels-two", statement="The second slice.")
        second += ["--verification", "python3", "--verification=-c",
                   "--verification", "raise SystemExit(2)"]
        for argv in (first, second):
            said = io.StringIO()
            self.assertEqual(job_manager.main(argv, stream=said), 0,
                             said.getvalue())
        store, creation = self.rows()
        one = json.loads(creation.job_task_of(store, fixture_job_id("job-labels-one")))
        two = json.loads(creation.job_task_of(store, fixture_job_id("job-labels-two")))
        self.assertIn("The first slice.", one["instructions"])
        self.assertIn("The second slice.", two["instructions"])
        self.assertEqual(one["verification"],
                         ["python3", "-c", "raise SystemExit(1)"])
        self.assertEqual(two["verification"],
                         ["python3", "-c", "raise SystemExit(2)"])
        self.assertEqual(sorted(self.bindings()),
                         [fixture_job_id("job-labels-one"), fixture_job_id("job-labels-two")])
        bound = self.bindings()[fixture_job_id("job-labels-one")]
        self.assertEqual(bound["line_declared_base"], self.BASE)
        self.assertEqual(bound["source_worker_id"], "impl-a")
        self.assertEqual(json.dumps(self.configuration()["workers"],
                                    sort_keys=True), configured)
        self.assertEqual(
            {one["job_id"] for one in self.install_document()["jobs"]},
            {fixture_job_id("job-labels-one"), fixture_job_id("job-labels-two")})
        # EACH JOB'S OWN WORK WAS CREATED ON THE DEPLOYMENT'S OWN
        # IMPLEMENTATION ROUTE -- the one its bootstrap registered impl-a on
        # -- and the review handoff route the implementation worker carries
        # resolves to the configured reviewer, so stage two does not meet the
        # same mismatch. The old fixture spelling resolves to nobody here.
        # W386365: two Jobs, two Works; the Work the manifests were installed
        # against is a name no Job uses and is never created.
        held = authority()
        one_work = self.job_work(fixture_job_id("job-labels-one"))
        two_work = self.job_work(fixture_job_id("job-labels-two"))
        self.assertNotEqual(one_work, two_work)
        self.assertEqual(self.bindings()[fixture_job_id("job-labels-one")]["job_work_id"],
                         one_work)
        self.assertEqual(self.bindings()[fixture_job_id("job-labels-two")]["job_work_id"],
                         two_work)
        self.assertIsNone(held.work_creation(derived))
        for made in (one_work, two_work):
            self.assertEqual(held.project_work(made)["route"],
                             bootstrap.ROUTES["implementation"])  # "impl"
        self.assertTrue(held.handles_route(bootstrap.ROUTES["implementation"],
                                           "baton.impl-a"))
        self.assertEqual(workers["impl-a"]["deployment"]["review_route"],
                         bootstrap.ROUTES["review"])
        self.assertTrue(held.handles_route(
            workers["impl-a"]["deployment"]["review_route"], "baton.reviewer"))
        self.assertFalse(held.handles_route("baton.impl", "baton.impl-a"))
        # AND THE BOUND WORK IS AUTHORIZED BEFORE ANYTHING IS SERVED: the
        # same composition over the configuration that now binds the two Jobs
        # mints the receipt sessions in the bound Work's own scope (the
        # grants the creation made), and status shows the two queued Jobs.
        # 084L4 (owner Round 12): either worker may produce, so both Jobs may
        # code at once -- an engine holding several containers
        # (`test_stage_execution._ConcurrentEngine`).
        from tests.tools.test_stage_execution import _ConcurrentEngine
        job_store, bound, engine = composed_now(_ConcurrentEngine())
        self.assertIsNotNone(bound.sessions)
        for name in stage_execution.RECEIPT_SESSIONS:
            self.assertIn(name, bound.sessions, name)
        shown = status(job_store, bound, observed_at=fixtures.NOW)
        self.assertEqual(sorted(one["job_id"] for one in shown["jobs"]),
                         [fixture_job_id("job-labels-one"), fixture_job_id("job-labels-two")])
        self.assertEqual(engine.vectors, [])
        # REAL SWEEPS CLAIM EACH JOB'S IMPLEMENTATION THROUGH THE AUTHORITY
        # -- the claim native-labels-3 refused -- and dispatch each once
        # through the deterministic engine; later sweeps over the same state
        # dispatch nothing again.
        def implementation_stages():
            return {one["job_id"]: stage
                    for one in status(job_store, bound,
                                      observed_at=fixtures.NOW)["jobs"]
                    for stage in one["stages"]
                    if stage["kind"] == "implementation"}

        # The scheduler reaches a launch over a few ticks (offer, claim,
        # allocation, writer, dispatch), as `test_connected_startup.driven`
        # drives it; this stops at the second launch and bounds the rounds.
        reports = []
        for _ in range(16):
            reconcile(job_store, bound, now=fixtures.NOW)
            reports.append(sweep(job_store, bound, now=fixtures.NOW))
            if len(engine.starts) >= 2:
                break
        launched = engine.starts
        self.assertEqual(len(launched), 2,
                         (engine.vectors, implementation_stages(), reports))
        stages = implementation_stages()
        for job_id, stage in stages.items():
            self.assertNotIn("does not resolve",
                             json.dumps(stage.get("deferral") or []), job_id)
        # 084L4 (owner Round 12): EACH JOB IS RUNNING (`waiting`, the state
        # `test_connected_startup.driven` drives to) ON ITS OWN WORKER -- the
        # review-configured one produces too -- not refused, not exceptional.
        self.assertEqual({job_id: stage["state"]
                          for job_id, stage in stages.items()},
                         {fixture_job_id("job-labels-one"): "waiting",
                          fixture_job_id("job-labels-two"): "waiting"}, stages)
        self.assertEqual(sorted(stage["allocation"]["worker_id"] for stage in stages.values()),
                         ["impl-a", "review-a"], stages)
        for _ in range(4):
            reconcile(job_store, bound, now=fixtures.NOW)
            sweep(job_store, bound, now=fixtures.NOW)
        self.assertEqual(len(engine.starts),
                         2, engine.vectors)
        self.assertEqual({job_id: stage["state"] for job_id, stage in implementation_stages().items()},
                         {job_id: stage["state"] for job_id, stage in stages.items()})
        bound.close()
        job_store.close()
        # A BOUND WORK WHOSE RECEIPT ACTOR HOLDS NO GRANT REFUSES AT
        # COMPOSITION, before any dispatch or publication: the implementation
        # participant is a real participant and holds no verify capability.
        configured = self.configuration()
        configured["receipt_participants"]["verification"] = "baton.impl-a"
        job_store = JobStore.open(self.owned["job_store"],
                                  authority_uuid=self.owned["authority_uuid"],
                                  incarnation="grant-proof",
                                  clock=lambda: fixtures.NOW)
        self.addCleanup(job_store.close)
        control = ControlStore.open(self.owned["control_store"],
                                    incarnation="grant-proof",
                                    clock=lambda: fixtures.NOW)
        self.addCleanup(control.close)
        engine = Engine()
        with self.assertRaises(ContractRefusal) as caught:
            stage_execution.operations_from(
                configured, job_store, control, engine_run=engine,
                credential_provider=lambda provider, reference: "a-secret",
                clock=lambda: fixtures.NOW, checkout=self.checkout,
                checkpoint_profile=profile_seam)
        self.assertIn("verify", caught.exception.message)
        self.assertIn("baton.impl-a", caught.exception.message)
        self.assertEqual(engine.vectors, [])


class TheReusableInstanceComposesHandoffCapableWorkers(
        TheReusableInstanceServesDefinedJobs):
    """W385331 (T321608 M385374): install -> SUPPORTED composition for the
    handoff-capable template -> repeat -> ordinary `/3` creation, with no
    hand-patched manifest anywhere.

    Everything `TheReusableInstanceServesDefinedJobs` keeps real stays real:
    the real installer with the routing selection, `pool compose-worker
    --template …/3` through its own command line, the one-operand repeat
    that clones the composed workers' sources, and `job_manager.main create
    --template …/3 --control-profile native-handoff/1`. What the proof then
    reads back is the Authority's routing policy and scoped grant, the
    creation record's template, and the composed workers' declarations.
    """

    HANDOFF = "baton.v12.job-template.implementation-review/3"
    ROUTING = {"reviewer": "baton.reviewer", "decision_recipient": "baton.slaw"}

    def installed_task(self):
        place = os.path.join(self.state, "state", "task", "installed-task.json")
        os.makedirs(os.path.dirname(place), exist_ok=True)
        held = json.loads(Path(self.config["task_document"]).read_bytes())
        held["task_id"] = "installed-task"
        Path(place).write_bytes(json.dumps(held, sort_keys=True).encode())
        record_path = ("work/records/2026/08/finding-v12-work-tags/findings/"
                       "finding-v12-work-label-protocol-cli")
        record = Path(self.checkout, record_path)
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Finding\n")
        (record / "PLAN.md").write_text("# Plan\n")
        return place, record_path

    def authority(self):
        from baton_v12.authority import Authority

        held = Authority.open(self.owned["authority_store"],
                              expected_authority_uuid=self.owned["authority_uuid"])
        self.addCleanup(held.dispose)
        return held

    def composed_by_command(self, worker_id, role, participant, *extra):
        """One worker composed by the REAL `pool compose-worker` command."""
        from tools import pool
        from baton_v12.worker_manager import source_boundary
        from baton_v12.job_manager import model_catalog
        from tools import pool_apply
        # 09Y: a worker names no model, so the instance's tier map names each assignment's (`pool set-tier`'s entry).
        held = pool_apply.settings_of(self.state)
        if not held.get(model_catalog.TIER_MAP):
            place = Path(self.state, "config", pool_apply.SETTINGS)
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(json.dumps(dict(held, schema=pool_apply.SETTINGS_SCHEMA, **{model_catalog.TIER_MAP: {"claude": {"1": {
                "model": "claude-sonnet-5-5", "level": "medium", "reported_identity": "claude-sonnet-5-5"}}}})))

        task, record_path = self.installed_task()
        marker = os.path.join(self.root, "verifier-layout-marker.json")
        Path(marker).write_text(json.dumps(
            source_boundary.image_layout_marker()))
        into = os.path.join(self.root, "composed", worker_id + ".json")
        argv = [pool.VERB_COMPOSE,
                "--deployment", os.path.join(self.state, "deployment.json"),
                "--worker-id", worker_id, "--role", role,
                "--participant", participant,
                "--image-reference", "baton-v12-worker:test",
                "--image-digest", self.config["image_digest"],
                "--cli-build", "2.1.247", "--network", self.config["network"],
                # 09Y: a worker names its provider; the tier map names each assignment's model@level.
                "--provider", "claude",
                "--credential-sources",
                os.path.join(self.root, "credential-sources.json"),
                "--credential", "claude=operator-file:w202663-development",
                "--workspace-group", str(self.config["workspace_group"]),
                "--task-document", task, "--record", record_path,
                "--checkout", self.checkout, "--verifier-layout", marker,
                "--into", into, *extra]
        said = io.StringIO()
        code = pool.main(argv, stream=said)
        return code, said.getvalue(), into

    def repeated(self, issued, workers, routing):
        before = self.configuration()
        carried = {name: before[name]
                   for name in ("integration_target", "integration_workspace")
                   if before.get(name)}
        selection = ({} if routing is None
                     else {"native_handoff_routing": dict(routing)})
        document = self.document(workers=workers, jobs=[],
                                 checkpoint_profile=self.profile_seam.name,
                                 line_declared_base=self.BASE,
                                 canonical_target_id=self.BASE,
                                 **selection, **carried)
        updated = os.path.join(self.root, "updated-inputs.json")
        Path(updated).write_text(json.dumps(document))
        said = io.StringIO()
        code = bootstrap.main(["--inputs", updated,
                               "--repository-source", self.SOURCE],
                              stream=said, runner=self.git(issued))
        return code, said.getvalue()

    def test_install_supported_composition_repeat_and_an_ordinary_3_creation(self):
        self.assert_supported_creation()

    def test_install_supported_composition_and_100m_creation(self):
        from baton_v12.job_manager import role_contract
        self.HANDOFF = role_contract.PROPOSAL100M_TEMPLATE
        self.assert_supported_creation()

    def assert_supported_creation(self):
        from baton_v12.authority import messages
        from baton_v12.job_manager import native_handoffs, role_contract

        issued = []
        self.installed_with_repositories(
            issued, native_handoff_routing=dict(self.ROUTING))
        self.assertEqual(self.configuration()["workers"], [])
        self.assertEqual(self.authority().native_routing(),
                         dict(self.ROUTING, schema=messages.ROUTING_SCHEMA))
        workers = []
        for worker_id, role, participant in (
                ("impl-a", "implementation", "baton.impl-a"),
                ("review-a", "review", "baton.reviewer")):
            code, said, into = self.composed_by_command(
                worker_id, role, participant, "--template", self.HANDOFF)
            self.assertEqual(code, 0, said)
            self.assertIn("template  " + self.HANDOFF, said)
            worker = json.loads(Path(into).read_text())
            manifest = worker["deployment"]["input_manifest"]
            self.assertEqual(manifest["outputs"], role_contract.contract_for(self.HANDOFF)["outputs"])
            # THE DECLARATION IS THE TEMPLATE'S UNION, none required, and
            # the role-instructions identity names the selected template.
            self.assertEqual(
                [one["name"] for one in manifest["outputs"]],
                ["proposal", "findings", "logs", "handoff", "response"])
            self.assertTrue(all(one["required"] is False
                                for one in manifest["outputs"]))
            # 06D: a provider worker (model and level named) is the provider schema.
            self.assertEqual(worker["deployment"]["schema"],
                             "baton.v12.single-worker-deployment/7")
            workers.append(worker)
        self.assertNotEqual(
            workers[0]["deployment"]["input_manifest"]["role_instructions_digest"],
            workers[1]["deployment"]["input_manifest"]["role_instructions_digest"])
        code, said = self.repeated(issued, workers, self.ROUTING)
        self.assertEqual(code, 0, said)
        self.assertIn("routing", said)
        self.assertEqual(
            [one["worker_id"] for one in self.configuration()["workers"]],
            ["impl-a", "review-a"])
        for worker in workers:
            self.assertTrue(os.path.isdir(
                worker["deployment"]["nominated_source"]))
        # THE ORDINARY CREATION, through the real command, selecting the
        # handoff-capable template and the one-continuation profile.
        held = self.answered(template=self.HANDOFF,
                             control_profile="native-handoff/1")
        self.assertEqual(held["template"]["version"], self.HANDOFF)
        # 084L4 (owner Round 12): any worker serves any role.
        self.assertEqual(held["servable"],
                         {"implementation": ["impl-a", "review-a"], "review": ["impl-a", "review-a"]})
        store, _creation = self.rows()
        self.assertTrue(native_handoffs.handoff_capable(store, held["job_id"]))
        self.assertEqual(native_handoffs.template_of(store, held["job_id"]),
                         self.HANDOFF)
        authority = self.authority()
        scope = authority.project_work(held["work_id"])["scope"]
        self.assertTrue(authority.holds_capability(
            self.ROUTING["reviewer"], messages.ANSWER_CAPABILITY, scope=scope))
        self.assertFalse(authority.holds_capability(
            self.ROUTING["reviewer"], "review", scope=scope))
        self.assertFalse(authority.holds_capability(
            self.ROUTING["decision_recipient"], messages.ANSWER_CAPABILITY,
            scope=scope))
        self.assertEqual(self.install_document()["native_handoff_routing"],
                         self.ROUTING)
        self.assertNotIn("native_handoff_routing", self.configuration())

    def default_lanes(self, issued):
        """Both workers composed for the legacy `/1` (the proven legacy
        declaration; 07U: named, there is no default) and configured by the repeat."""
        workers = []
        for worker_id, role, participant in (
                ("impl-a", "implementation", "baton.impl-a"),
                ("review-a", "review", "baton.reviewer")):
            code, said, into = self.composed_by_command(worker_id, role,
                                                        participant, "--template", "implementation-review/1")
            self.assertEqual(code, 0, said)
            worker = json.loads(Path(into).read_text())
            self.assertEqual(
                [one["name"] for one in
                 worker["deployment"]["input_manifest"]["outputs"]],
                ["proposal"])
            workers.append(worker)
        code, said = self.repeated(issued, workers, self.ROUTING)
        self.assertEqual(code, 0, said)
        return workers

    def test_084B2d_a_3_creation_over_legacy_declared_workers_is_created(self):
        """084B2d (owner: any worker serves any stage; supersedes the review 2026-11-20T23-15-20Z C1 refusal):
        default-declared workers (`proposal` alone) are given a `/3` Job -- the stage supplies its outputs when it
        is served (`job_task.with_outputs`) -- so the creation succeeds, every worker serves every stage, and the
        Job's own manifest declares the `/3` contract, never a worker's declaration."""
        from baton_v12.job_manager import creation, native_handoffs, role_contract
        issued = []
        self.installed_with_repositories(
            issued, native_handoff_routing=dict(self.ROUTING))
        self.default_lanes(issued)
        held = self.answered(template=self.HANDOFF, control_profile="native-handoff/1")
        self.assertEqual(held["template"]["version"], self.HANDOFF)
        self.assertEqual(held["servable"], {"implementation": ["impl-a", "review-a"],
                                            "review": ["impl-a", "review-a"]})
        store, _creation = self.rows()
        self.assertTrue(native_handoffs.handoff_capable(store, held["job_id"]))
        manifest = creation._snapshot_derived(store, held["job_id"])["input_manifest"]
        self.assertEqual(manifest["outputs"], [dict(one) for one in role_contract.contract_for(self.HANDOFF)["outputs"]])

    def test_084B2b_an_infeasible_template_is_refused_before_any_effect_naming_stage_tier_and_provider(self):
        """084B2b (proposal 2.7): creation asks 084T's one feasibility function over the instance's configured pool
        and tier map before any effect. Two claude workers and a map serving claude only at tier 0: implementation-
        review/1's stages run at the start tier (1), and a stage's tier is a floor (owner Round 13 decision 2) that no
        entry reaches -- refused naming each stage, its tier and the provider, with `pool set-tier` as data; then a
        tier-3 entry serves the tier-1 stages (at or above the floor), and the one remaining rule (the delivery review
        on a provider other than every producer's) refuses only under required diversity, naming it."""
        from tools import instance, pool_apply
        from tools.fresh_attempt_ports import BindingRefusal
        issued = []
        self.installed_with_repositories(issued, native_handoff_routing=dict(self.ROUTING))
        self.default_lanes(issued)
        selector = instance.layout(self.state)["instance"]
        said = io.StringIO()
        # 09Y: the fixture's tier-1 entry (`composed_by_command`) out, so the map serves claude only at tier 0.
        self.assertEqual(pool_apply.set_tier(selector, "claude", "1", None, None, remove=True, stream=said), 0,
                         said.getvalue())
        self.assertEqual(pool_apply.set_tier(selector, "claude", "0", "claude-opus-5-5@low", "claude-opus-5-5",
                                             remove=False, stream=said), 0, said.getvalue())
        configuration_before = Path(os.path.join(self.state, "deployment.json")).read_bytes()
        request_file = os.path.join(self.root, "request-infeasible.json")
        caught, _said = self.refused(expected=BindingRefusal, request_file=request_file)
        text = str(caught)
        # REVIEW r1 5: BEFORE EITHER EFFECT -- no operands retained, no Job identity reserved.
        self.assertFalse(os.path.exists(request_file))
        self.assertEqual(store_rows := self.creation_requests(), [], store_rows)
        self.assertIn("this instance's pool cannot run implementation-review/1: ", text)
        self.assertIn("stage implementation (Implementation) runs at tier 1, and no tier map entry serves it for claude",
                      text)
        self.assertIn("stage review (Review) runs at tier 1, and no tier map entry serves it for claude", text)
        self.assertIn("nothing was created or scheduled", text)
        self.assertTrue(any(one["command"][-9:] == ["pool", "set-tier", "claude", "1", "<model>@<level>",
                                                    "--reported-identity", "<identity>", "--instance", selector]
                            for one in caught.exits), caught.exits)
        # REVIEW r2 C-e/2/3/4: THE SAME PAIR, the same emitted instance, through `template check --instance` and
        # `template add` -- a team template whose stages are named `writer`/`critic` -- refused alike, nothing
        # installed.
        team = self.team_pair()
        for verb in ("check", "add"):
            code, out, err = self.template(verb, team, "--instance", selector)
            self.assertNotEqual(code, 0, (out, err))
            self.assertIn("this instance's pool cannot run team-pair/1: stage writer (Writer) runs at tier 1, and no "
                          "tier map entry serves it for claude", err)
            self.assertIn("pool set-tier claude 1 '<model>@<level>'", err)
        self.assertFalse((pool_apply.Instance(selector).config / "templates" / "team-pair-1.json").exists())
        store, _creation = self.rows()
        self.assertEqual(store._connection.execute("SELECT count(*) FROM template_jobs").fetchone()[0], 0)
        self.assertEqual(self.bindings(), {})
        self.assertEqual(Path(os.path.join(self.state, "deployment.json")).read_bytes(), configuration_before)
        self.assertEqual(pool_apply.set_tier(selector, "claude", "3", "claude-opus-5-5@high", "claude-opus-5-5",
                                             remove=False, stream=said), 0, said.getvalue())
        # Owner Round 13: the delivery review on another provider is preferred, and required only under
        # --provider-diversity required -- which two claude workers cannot meet; the fix is another worker.
        caught, _said = self.refused(expected=BindingRefusal, request_file=request_file, provider_diversity="required")
        self.assertIn("the delivery review review must run on a provider other than every producer's", str(caught))
        self.assertEqual([one["label"] for one in caught.exits], ["Worker"])
        self.assertFalse(os.path.exists(request_file))
        self.assertEqual(self.bindings(), {})
        # 084B2c (084B2b item 4): the team template the mapped pool runs is installed, and a Run of it is created from
        # it. 084B2d: no worker is held to the file's declaration -- these legacy workers declare `proposal` alone --
        # because every stage is served the Run's own outputs, the file's (`stage_roles.declared_outputs`).
        from baton_v12.job_manager import creation, role_contract, stage_roles, templates
        code, out, err = self.template("add", team, "--instance", selector)
        self.assertEqual(code, 0, (out, err))
        held = self.answered(request_file=request_file, template="team-pair/1")
        self.assertEqual(held["servable"], {"writer": ["impl-a", "review-a"], "critic": ["impl-a", "review-a"]})
        store, _creation = self.rows()
        manifest = creation._snapshot_derived(store, held["job_id"])["input_manifest"]
        installed = templates.installed_templates(self.state)["team-pair/1"]
        self.assertEqual(manifest["outputs"], role_contract.declared_outputs(templates.run_outputs(installed)))
        self.assertEqual(manifest["outputs"], stage_roles.job_outputs(store, held["job_id"]))

    def test_084B2c_a_run_of_an_installed_team_template_is_created_from_it(self):
        """084B2c (084B2b item 4): `template add` installs a team template, and `job create` creates a Run from it --
        resolved from the installed file, its stages keyed by the file's ids (`writer`, `critic`) with the file's
        records, each servable by any worker (owner Round 12), and native-handoff capable by its own declaration."""
        from baton_v12.job_manager import native_handoffs, stage_roles
        from tools import instance
        issued = []
        self.installed_with_repositories(issued, native_handoff_routing=dict(self.ROUTING))
        workers = []
        for worker_id, role, participant in (("impl-a", "implementation", "baton.impl-a"),
                                             ("review-a", "review", "baton.reviewer")):
            code, said, into = self.composed_by_command(worker_id, role, participant, "--template",
                                                        "implementation-review/4")
            self.assertEqual(code, 0, said)
            workers.append(json.loads(Path(into).read_text()))
        code, said = self.repeated(issued, workers, self.ROUTING)
        self.assertEqual(code, 0, said)
        code, out, err = self.template("add", self.team_pair(), "--instance", instance.layout(self.state)["instance"])
        self.assertEqual(code, 0, (out, err))
        held = self.answered(template="team-pair/1", control_profile="native-handoff/1")
        self.assertEqual(held["template"]["version"], "baton.v12.job-template.team-pair/1")
        self.assertEqual(held["servable"], {"writer": ["impl-a", "review-a"], "critic": ["impl-a", "review-a"]})
        store, _creation = self.rows()
        self.assertEqual([(one["key"], one["name"], one["kind"]) for one in stage_roles.job_stages(store, held["job_id"])],
                         [("writer", "Writer", "produce"), ("critic", "Critic", "review")])
        self.assertEqual([one["kind"] for one in self.submitted(held["job_id"])], ["writer", "critic"])
        self.assertTrue(native_handoffs.handoff_capable(store, held["job_id"]))

    def team_pair(self):
        """A team template of the pair under its own stage names (`writer`, `critic`), naming no tier or provider."""
        from tests.tools.test_template_command import WRITES
        place = os.path.join(self.root, "team-pair.json")
        Path(place).write_text(json.dumps({"schema": "baton.v12.job-template/1", "template": "team-pair/1", "stages": [
            {"id": "writer", "name": "Writer", "role": "writer", "kind": "produce", "depends_on": [], "consumes": [],
             "produces": WRITES["produce"]},
            {"id": "critic", "name": "Critic", "role": "critic", "kind": "review", "depends_on": ["writer"],
             "consumes": ["proposal"], "produces": WRITES["review"]}]}))
        return place

    def template(self, *argv):
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["template", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_084B2d_the_stage_supplies_its_outputs_at_dispatch(self):
        """The selector's own rule, from documents (084B2d, supersedes W385331's dispatch-time contract check): a `/3`
        Job's stage is served by a lane whatever its workers declare -- the contract's or the legacy single output --
        each served the Run's own OUTPUTS, under the Job input identity they name."""
        from baton_v12.contracts import digest, job_input_identity
        from baton_v12.job_manager import role_contract
        from tools import job_task, stage_execution

        issued = []
        self.installed_with_repositories(
            issued, native_handoff_routing=dict(self.ROUTING))
        workers = []
        for worker_id, role, participant in (
                ("impl-a", "implementation", "baton.impl-a"),
                ("review-a", "review", "baton.reviewer")):
            code, said, into = self.composed_by_command(
                worker_id, role, participant, "--template", self.HANDOFF)
            self.assertEqual(code, 0, said)
            workers.append(json.loads(Path(into).read_text()))
        code, said = self.repeated(issued, workers, self.ROUTING)
        self.assertEqual(code, 0, said)
        raw = self.configuration()
        given = stage_execution.held_configuration(raw)
        producer = given["workers"][0]["deployment"]
        outputs = [dict(one) for one in role_contract.contract_for(self.HANDOFF)["outputs"]]
        binding = {"job_id": "job-x", "job_work_id": self.work,
                   "review_work_id": self.work,
                   "line_declared_base": self.BASE,
                   "canonical_target_id": self.BASE,
                   "source_worker_id": "impl-a"}
        job = {"input_digest": job_input_identity(
                   job_task.with_outputs(producer["input_manifest"], outputs),
                   what="a configured worker's input"),
               "policy_digest": producer["policy_digest"]}

        def stage(kind, held):
            worker = [one for one in held["workers"] if one["role"] == kind][0]
            return {"kind": kind, "job_id": "job-x",
                    "stage_id": f"job-x/{kind}",
                    "profile_name": worker["deployment"]["profile_name"],
                    "profile_digest": worker["deployment"]["profile_digest"]}

        altered = json.loads(json.dumps(raw))
        for one in altered["workers"]:
            manifest = one["deployment"]["input_manifest"]
            manifest["outputs"] = manifest["outputs"][:1]
            manifest.pop("manifest_digest")
            manifest["manifest_digest"] = digest(manifest)
        legacy = stage_execution.held_configuration(altered)
        for label, held in (("the contract", given), ("the legacy single output", legacy)):
            for kind in ("implementation", "review"):
                with self.subTest(declared=label, kind=kind):
                    served = stage_execution.servable_workers(
                        held, binding, stage(kind, held), job, None, outputs=outputs)
                    self.assertEqual([one["worker_id"] for one in served],
                                     ["impl-a" if kind == "implementation" else "review-a"])
        # Without the Run's outputs a legacy lane serves its own declaration, which names another input.
        with self.assertRaises(ContractRefusal) as caught:
            stage_execution.servable_workers(legacy, binding, stage("implementation", legacy), job, None)
        self.assertIn("the submitted input", str(caught.exception))

    def test_an_unsupported_template_is_refused_by_the_command_and_nothing_changes(self):
        issued = []
        self.installed_with_repositories(
            issued, native_handoff_routing=dict(self.ROUTING))
        before = Path(os.path.join(self.state, "deployment.json")).read_bytes()
        code, said, into = self.composed_by_command(
            "impl-a", "implementation", "baton.impl-a",
            "--template", "baton.v12.job-template.implementation-review/9")
        self.assertEqual(code, 2, said)
        self.assertIn("refused:", said)
        self.assertIn("carries the job templates", said)
        self.assertFalse(os.path.lexists(into))
        self.assertEqual(
            Path(os.path.join(self.state, "deployment.json")).read_bytes(),
            before)

    def test_the_legacy_composition_is_what_it_always_was(self):
        """07U: a worker composed without `--template` is refused naming the flag (there is no default); one
        composed for `/1` declares exactly the legacy one output, and a `/1` creation still serves."""
        issued = []
        self.installed_with_repositories(issued)
        code, said, into = self.composed_by_command("impl-a", "implementation", "baton.impl-a")
        self.assertEqual(code, 2, said)
        self.assertIn("with --template, e.g. implementation-review/4", said)
        self.assertIn("--template '<template>'", said)
        self.assertFalse(os.path.lexists(into))
        workers = []
        for worker_id, role, participant in (
                ("impl-a", "implementation", "baton.impl-a"),
                ("review-a", "review", "baton.reviewer")):
            code, said, into = self.composed_by_command(worker_id, role,
                                                        participant, "--template", "implementation-review/1")
            self.assertEqual(code, 0, said)
            worker = json.loads(Path(into).read_text())
            self.assertEqual(
                [(one["name"], one["required"]) for one in
                 worker["deployment"]["input_manifest"]["outputs"]],
                [("proposal", True)])
            workers.append(worker)
        code, said = self.repeated(issued, workers, None)
        self.assertEqual(code, 0, said)
        held = self.answered()
        self.assertEqual(held["template"]["origin"], "request")
        self.assertIsNone(self.authority().native_routing())


class ThePackagedResourcesResolve(ConnectedCreationCase):
    """What the command reads that an operator did not supply.

    An ordinary creation resolves a TEMPLATE out of this build and validates
    documents against SCHEMAS the installer verified. Neither is an operand,
    which is the point of SCH-1a: the only packaged resource an operator can
    name is the template VERSION, and omitting even that resolves the
    configured default.

    WHAT THIS CASE DOES NOT CLAIM. The frozen one-folder bundle's own
    resources are `tests/tools/test_packaging.py`'s question, asked of the
    real bundle; the runtime here is `test_bootstrap`'s stand-in directory and
    nothing in this suite executes it. That suite carries one failure on this
    base -- `attempt-diagnostics` is not among the deployed command's
    subcommands -- which is pre-existing and unrelated to this Work.
    """

    def test_the_template_the_answer_names_is_the_one_this_build_carries(self):
        from baton_v12.job_manager import templates

        self.installed()
        held = self.answered()
        version = held["template"]["version"]
        # 084B2b: no default; these cases name implementation-review/1 (`argv`).
        self.assertEqual(version, templates.IMPLEMENTATION_REVIEW)
        carried = templates.template_document(version)
        self.assertEqual(carried["version"], version)
        # THE RESOLUTION IS OVER THAT DOCUMENT: the stages the Job was
        # submitted with are the template's roles, in its order.
        self.assertEqual([one["kind"] for one in carried["roles"].values()]
                         if isinstance(carried.get("roles"), dict)
                         else [one["kind"] for one in carried["roles"]],
                         ["implementation", "review"])
        self.assertEqual(sorted(held["servable"]),
                         ["implementation", "review"])

    def test_the_install_verified_the_runtime_it_recorded(self):
        """The selector the install emitted, read back off the instance.

        The installer digests the runtime it copied and refuses one that
        changed; the selector carries that identity and the schema assets the
        admission reported. This reads them back rather than trusting the
        install's own output.
        """
        self.installed()
        selector = json.loads(
            Path(os.path.join(self.state, "instance.json")).read_text())
        self.assertEqual(selector["authority_uuid"],
                         self.owned["authority_uuid"])
        self.assertIn("worker-control-1.0",
                      selector["identity"]["schema_assets"])
        self.assertEqual(len(selector["runtime"]["digest"]), 64)
        # AND THE COMMAND THE SELECTOR NAMES IS THE COPIED ONE, under this
        # destination rather than anywhere this fixture ran from.
        self.assertTrue(selector["command"].startswith(self.state))


class TheSameIntentConverges(ConnectedCreationCase):
    """Replay, and it is the operator running the same command twice."""

    def test_the_same_request_again_answers_the_same_job_once(self):
        self.installed()
        first = self.answered()
        before = json.dumps(self.configuration(), sort_keys=True)
        second = self.answered()
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(first["resolution_digest"],
                         second["resolution_digest"])
        # NOTHING WAS PUBLISHED TWICE.
        self.assertEqual(json.dumps(self.configuration(), sort_keys=True),
                         before)
        named = [one["job_id"] for one in self.install_document()["jobs"]]
        self.assertEqual(named, ["job-a", fixture_job_id("job-cli-first")])
        store, creation = self.rows()
        self.assertEqual(
            [one["job_id"] for one in creation.created_job_rows(store)],
            [fixture_job_id("job-cli-first")])

    def test_a_changed_intent_under_the_same_job_refuses(self):
        self.installed()
        self.answered()
        refusal, _said = self.refused(statement="A DIFFERENT statement.")
        self.assertIn(fixture_job_id("job-cli-first"), str(refusal))
        # AND THE FIRST CREATION IS UNTOUCHED.
        store, creation = self.rows()
        document = json.loads(creation.job_task_of(store, fixture_job_id("job-cli-first")))
        self.assertIn("The first CLI task.", document["instructions"])
        named = [one["job_id"] for one in self.install_document()["jobs"]]
        self.assertEqual(named, ["job-a", fixture_job_id("job-cli-first")])


class AnInterruptedPublicationIsRecoverable(ConnectedCreationCase):
    """The binding is two writes and a prepare, and a process can stop.

    `_create` publishes the install document FIRST and prepares it second,
    which is the direction its own comment calls harmless: an input naming a
    Job the configuration does not bind yet is finished by preparing the
    document it already describes. These cases stop the process at each of
    those points and then run the same command again.
    """

    def test_an_interruption_before_the_prepare_is_finished_by_a_rerun(self):
        self.installed()
        held = bootstrap.prepare

        def stopping(document, **named):
            raise RuntimeError("the fixture stopped the process")

        with mock.patch.object(bootstrap, "prepare", stopping):
            with self.assertRaisesRegex(RuntimeError, "stopped the process"):
                job_manager.main(self.argv(), stream=io.StringIO())
        # THE INSTALL DOCUMENT NAMES THE JOB AND THE CONFIGURATION DOES NOT:
        # the harmless direction, truthfully recorded.
        named = [one["job_id"] for one in self.install_document()["jobs"]]
        self.assertEqual(named, ["job-a", fixture_job_id("job-cli-first")])
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        # AND NOTHING WAS SUBMITTED: no Job runs because of a half-published
        # binding. The Job's own task document IS already written -- the
        # reservation cut writes it, which is what makes the operation
        # replayable -- so what absence means here is the SUBMISSION's: no
        # stage row, nothing a scheduler could offer.
        store, creation = self.rows()
        self.assertIsNotNone(creation.job_task_of(store, fixture_job_id("job-cli-first")))
        self.assertEqual(self.submitted(fixture_job_id("job-cli-first")), [])
        # THE SAME COMMAND AGAIN FINISHES IT, without a second entry.
        self.assertIs(bootstrap.prepare, held)
        answered = self.answered()
        self.assertEqual(answered["job_id"], fixture_job_id("job-cli-first"))
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a", fixture_job_id("job-cli-first")])
        self.assertIn(fixture_job_id("job-cli-first"), self.bindings())

    def test_an_interruption_after_the_binding_is_finished_by_a_rerun(self):
        self.installed()
        from baton_v12.job_manager import creation as operation

        held = operation.submission.submit

        def stopping(*arguments, **named):
            raise RuntimeError("the fixture stopped the process")

        with mock.patch.object(operation.submission, "submit", stopping):
            with self.assertRaisesRegex(RuntimeError, "stopped the process"):
                job_manager.main(self.argv(), stream=io.StringIO())
        # THE BINDING IS PUBLISHED AND NO SUBMISSION IS RECORDED.
        self.assertIn(fixture_job_id("job-cli-first"), self.bindings())
        store, creation = self.rows()
        self.assertEqual(self.submitted(fixture_job_id("job-cli-first")), [])
        operation.submission.submit = held
        # AND THE SAME COMMAND FINISHES IT, over the published binding.
        answered = self.answered()
        self.assertEqual(answered["job_id"], fixture_job_id("job-cli-first"))
        self.assertEqual(sorted(self.bindings()), sorted(["job-a", fixture_job_id("job-cli-first")]))
        self.assertEqual(
            [one["kind"] for one in self.submitted(fixture_job_id("job-cli-first"))],
            ["implementation", "review"])


class TheRefusalsAreTruthful(ConnectedCreationCase):
    """What a creation refuses, and that it leaves nothing behind."""

    def test_an_unsupported_source_selection_refuses(self):
        self.installed()
        refusal, _said = self.refused(source="somewhere-else")
        self.assertIn("source selection is one of 'installed'", str(refusal))
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a"])

    def test_a_template_this_build_does_not_carry_refuses(self):
        self.installed()
        refusal, _said = self.refused(
            template="baton.v12.job-template.nothing/9")
        self.assertIn("baton.v12.job-template.nothing/9", str(refusal))
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a"])

    def test_an_override_this_template_does_not_permit_refuses(self):
        """The permitted set is the template's, and it is named in the answer.

        `--provider-turn-seconds` IS permitted, so the refusal this reaches
        for is the value's: a ceiling nothing can mean.
        """
        self.installed()
        refusal, _said = self.refused(provider_turn_seconds=0)
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a"])
        del refusal

    def test_a_store_that_belongs_to_another_deployment_refuses(self):
        self.installed()
        elsewhere = os.path.join(self.root, "another-jobs.sqlite3")
        argv = self.argv()
        argv[argv.index("--store") + 1] = elsewhere
        said = io.StringIO()
        with self.assertRaises(ContractRefusal) as caught:
            job_manager.main(argv, stream=said)
        self.assertIn("another deployment", str(caught.exception))
        # AND THE STORE IT NAMED WAS NEVER CREATED: the agreement is asked
        # before anything is opened.
        self.assertFalse(os.path.exists(elsewhere))


class CreateTimeWorkLabelsThroughTheRealCommand(ConnectedCreationCase):
    """W29401: `manager create --label`, against a really installed instance.

    THE TWO DIRECTIONS THIS INSTALL MAKES REAL. The ordinary fixture's
    bootstrap already created this deployment's Work (for `job-a`), so an
    ordinary creation REUSES it -- which is the case that must refuse rather
    than relabel somebody else's Work. An install that names no Job has no
    Work yet, so the creation MAKES it, and that is where create-time labels
    are applied.

    AND THE TWO COMMANDS COMPOSE. The labels a reused Work is missing are
    added by `baton-v12-stack work label-work` against this instance's own
    Authority store -- the real command, the real deployment -- after which
    the same creation converges. That is the workflow the refusal's own
    sentence tells an operator to use.
    """

    # W386365: the Work under test is the created Job's own. `created_as` is the Job
    # identity the case creates under; `minted_under` moves it.
    created_as = fixture_job_id("job-cli-first")

    @property
    def minted(self):
        return self.job_work(self.created_as)

    def taken_by_another(self):
        """The Job's Work, already made by an act that is not this creation
        -- the one way an ordinary creation still meets a Work it did not
        make, now that it never shares the deployment's."""
        from tools.fresh_attempt_ports import ASSIGNMENT_CONTRACT

        self.authority(writable=True).create_work(
            self.minted, bootstrap.ROUTES["implementation"],
            operation_id="made-by-another", contract=ASSIGNMENT_CONTRACT)

    def labelled(self, *labels, **named):
        """One creation that also states Work labels, as argv."""
        argv = self.argv(**named)
        for one in labels:
            argv += ["--label", one]
        return argv

    def made(self, argv):
        """One creation this command performs, as its parsed answer.

        ITS OWN ENTRY RATHER THAN THE BASE HELPER'S, because `created`
        composes the argument list from keywords and `--label` is repeatable:
        a keyword cannot carry two of them.
        """
        said = io.StringIO()
        code = job_manager.main(argv, stream=said)
        self.assertEqual(code, 0, said.getvalue())
        return json.loads(said.getvalue())

    def stopped(self, argv):
        """One creation this command refuses, as the typed refusal it is.

        A `ContractRefusal` reaches the caller rather than becoming an exit
        code, which is this CLI's shape for every command -- see `refused` on
        the base case.
        """
        # Keep label recovery tests at the binding cut explicitly. New
        # project-source bindings now support the first Job of an empty
        # instance; its former accidental /1 binding failure is not a fixture.
        with mock.patch("tools.creation_ports.NewJobBinding.create_binding", return_value=None), self.assertRaises(ContractRefusal) as caught:
            job_manager.main(argv, stream=io.StringIO())
        return caught.exception

    def authority(self, *, writable=False):
        """This instance's OWN Authority, read the way a verb reads it."""
        from baton_v12.authority import Authority

        opener = Authority.open if writable else Authority.open_readonly
        held = opener(self.owned["authority_store"],
                      expected_authority_uuid=self.owned["authority_uuid"])
        self.addCleanup(held.dispose)
        return held

    def work_verb(self, *operands):
        """The installed `work` subcommand, over this instance's own
        Authority: the real command against the real deployment."""
        from tools import work_command

        said = io.StringIO()
        with mock.patch("sys.stdout", said):
            code = work_command.main(
                list(operands) + ["--authority-store",
                                  self.owned["authority_store"],
                                  "--authority-uuid",
                                  self.owned["authority_uuid"]])
        return code, said.getvalue()

    def test_an_unlabelled_creation_is_exactly_what_it_was(self):
        """THE PRESERVED PATH, and the additive member in the answer."""
        self.installed()
        held = self.made(self.argv())
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], [])
        self.assertEqual(self.authority().labels_of(self.minted), [])
        self.assertEqual(self.authority().work_label_events(self.minted), [])
        code, said = self.work_verb("labels", "--work", self.minted)
        self.assertEqual(code, 0, said)
        self.assertEqual(json.loads(said)["labels"], [])

    def test_a_creation_that_makes_the_work_applies_its_labels(self):
        """An install that names no Job has no Work, so this creation makes
        it -- and it is created carrying the normalized labels, in the act
        that made it.

        The fixture injects a missing binding answer after real Authority
        creation, preserving the incomplete-admission and label-recovery cut
        independently of whether this is the instance's first Job.
        """
        self.installed(jobs=[], line_declared_base="a" * 40,
                       canonical_target_id="target-1")
        refusal = self.stopped(self.labelled("Release-Foo", "V12"))
        self.assertIn("is RESERVED", str(refusal))
        authority = self.authority()
        self.assertEqual(authority.labels_of(self.minted),
                         ["release-foo", "v12"])
        # ONE INSTANT AND ONE ACT: every label event is the creation's own.
        self.assertEqual(
            [(one["label"], one["act"]) for one
             in authority.work_label_events(self.minted)],
            [("release-foo", "work-create"), ("v12", "work-create")])
        self.assertEqual(authority.works_with_labels(all_of=["v12"]),
                         [self.minted])
        # AND THE RECORD NAMES THIS CREATION (W385292): the Authority says
        # which creation minted the Work, which is what lets the same request
        # -- and only it -- reuse the Work with its labels.
        from baton_v12.job_manager import creation as creating
        self.assertEqual(
            authority.work_creation(self.minted)["operation_id"],
            creating.work_operation_id(fixture_job_id("job-cli-first"), self.minted))
        # AND THE SAME REQUEST AGAIN REACHES THE SAME PLACE rather than
        # refusing about labels the Work already carries.
        again = self.stopped(self.labelled("Release-Foo", "V12"))
        self.assertIn("is RESERVED", str(again))
        self.assertNotIn("job label", str(again))
        self.assertEqual(authority.labels_of(self.minted),
                         ["release-foo", "v12"])

    def test_a_creation_that_reuses_a_work_refuses_to_relabel_it(self):
        self.installed()
        self.taken_by_another()
        refusal = self.stopped(self.labelled("v12"))
        self.assertIn("would reuse the existing Work", str(refusal))
        self.assertIn("was not made by this creation", str(refusal))
        # AND WHOSE IT IS: the other act's own creation record, by name.
        self.assertIn("it was made by the operation `made-by-another`",
                      str(refusal))
        self.assertIn("baton-v12-stack job label", str(refusal))
        # AND NOTHING WAS RESERVED (W385292): the identity stays free for the
        # creation the guidance names.
        self.assertIn("Nothing was reserved by this request", str(refusal))
        self.assertNotIn("is RESERVED", str(refusal))
        # NOTHING WAS MUTATED ON THE SHARED WORK, and no Job was submitted.
        authority = self.authority()
        self.assertEqual(authority.labels_of(self.minted), [])
        self.assertEqual(authority.work_label_events(self.minted), [])
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(self.submitted(fixture_job_id("job-cli-first")), [])

    def test_the_work_verb_is_how_a_reused_works_labels_are_added(self):
        """The refusal's own guidance, carried out through the real command."""
        self.installed()
        self.taken_by_another()
        self.stopped(self.labelled("v12"))
        self.authority(writable=True).grant_capability(
            "baton.slaw", "manage-work-labels")
        code, said = self.work_verb(
            "label-work", "--participant", "baton.slaw",
            "--work", self.minted, "--request-id", "labels-1",
            "--label", "V12")
        self.assertEqual(code, 0, said)
        answer = json.loads(said)
        self.assertEqual(answer["changed"], ["v12"])
        self.assertEqual(answer["acts"][0]["decision"]["role"],
                         "manage-work-labels")
        # AND THE SAME LABELLED CREATION STILL REFUSES (W385292): the Work
        # now carries exactly what it asks for, and it is still not the Work
        # this creation made. Without --label it reuses the Work as always,
        # and the label the authorized act added is what `list` finds.
        again = self.stopped(self.labelled("v12"))
        self.assertIn("was not made by this creation", str(again))
        self.assertEqual(self.authority().labels_of(self.minted), ["v12"])
        changed = self.stopped(self.argv())
        self.assertIn("DIFFERENT intent", str(changed))
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        code, said = self.work_verb("list", "--label", "v12")
        self.assertEqual(json.loads(said)["work"], [self.minted])

    def minted_under(self, job_id, *labels):
        """A Job-less install and one creation under `job_id` that mints the
        Work and stops at its binding: the real command, the real Authority,
        and the Authority's own record of the minting act (W385292
        correction review R1). Each install is one instance, so each Job id
        under test is its own case."""
        from baton_v12.authority import identity as grammar
        from baton_v12.job_manager import creation as creating

        name, job_id = job_id, fixture_job_id(job_id)
        self.created_as = job_id
        self.installed(jobs=[], line_declared_base="a" * 40,
                       canonical_target_id="target-1")
        refusal = self.stopped(self.labelled(*labels, task=name, job_id=job_id))
        self.assertIn("is RESERVED", str(refusal))
        self.assertIn("reported no binding", str(refusal))
        authority = self.authority()
        self.assertEqual(authority.labels_of(self.minted), sorted(labels))
        record = authority.work_creation(self.minted)
        self.assertEqual(record["operation_id"],
                         creating.work_operation_id(job_id, self.minted))
        self.assertIsNone(grammar.opaque_id_fault(record["operation_id"]))
        store, module = self.rows()
        self.assertEqual([one["state"] for one
                          in module.created_job_rows(store)], ["intended"])
        # AND THE SAME REQUEST AGAIN REACHES THE SAME PLACE: the record names
        # this creation, however the Job is spelled.
        again = self.stopped(self.labelled(*labels, task=name, job_id=job_id))
        self.assertIn("reported no binding", str(again))
        self.assertNotIn("job label", str(again))
        self.assertEqual(authority.labels_of(self.minted), sorted(labels))
        return record

    def test_a_130_character_name_mints_the_work_with_labels(self):
        self.minted_under("j" * 130, "v12")

    def test_a_160_character_name_mints_the_work_without_labels(self):
        self.minted_under("j" * 160)

    def test_a_name_longer_than_the_opaque_limit_mints_the_work(self):
        self.minted_under("job-" + "x" * 300, "hot", "v12")

    def test_a_name_outside_the_opaque_grammar_mints_the_work(self):
        self.minted_under("job/segment", "v12")

    def test_a_name_with_a_space_mints_the_work_without_labels(self):
        self.minted_under("job with space")

    def test_distinct_job_ids_mint_under_distinct_identities(self):
        from baton_v12.job_manager import creation as creating

        record = self.minted_under("j" * 130, "v12")
        self.assertNotEqual(record["operation_id"],
                            creating.work_operation_id("j" * 131, self.minted))
        self.assertNotEqual(record["operation_id"],
                            creating.work_operation_id("j" * 130,
                                                       "0000000a-W2"))

    def test_the_minting_creations_work_relabelled_since_is_restored_by_the_named_act(
            self):
        """R2 through the real command and the real Authority: the own
        minted Work relabelled by an authorized act, the honest refusal, the
        no-label retry colliding as it warns, and the named act bringing the
        same request back to where it was interrupted."""
        self.installed(jobs=[], line_declared_base="a" * 40,
                       canonical_target_id="target-1")
        self.stopped(self.labelled("v12"))
        self.authority(writable=True).grant_capability(
            "baton.slaw", "manage-work-labels")
        code, said = self.work_verb(
            "label-work", "--participant", "baton.slaw",
            "--work", self.minted, "--request-id", "labels-1",
            "--label", "hot")
        self.assertEqual(code, 0, said)
        again = self.stopped(self.labelled("v12"))
        self.assertIn("this creation minted the Work", str(again))
        self.assertIn("carrying exactly 'v12'", str(again))
        self.assertIn("it now carries 'hot', 'v12'", str(again))
        self.assertIn(f"`baton-v12-stack job unlabel "
                      f"{self.minted} --label hot`", str(again))
        self.assertIn("is RESERVED", str(again))
        self.assertNotIn("was not made by this creation", str(again))
        self.assertNotIn("Nothing was reserved", str(again))
        self.assertNotIn("repeat this creation without --label", str(again))
        collided = self.stopped(self.argv())
        self.assertIn("DIFFERENT intent", str(collided))
        code, said = self.work_verb(
            "unlabel-work", "--participant", "baton.slaw",
            "--work", self.minted, "--request-id", "labels-2",
            "--label", "hot")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.authority().labels_of(self.minted), ["v12"])
        third = self.stopped(self.labelled("v12"))
        self.assertIn("reported no binding", str(third))
        self.assertNotIn("job label", str(third))
        self.assertNotIn("minted the Work", str(third))
        self.assertEqual(self.submitted(fixture_job_id("job-cli-first")), [])

    def test_the_restoring_acts_at_full_capacity_run_in_the_named_order(
            self):
        """R2 at the Authority's label capacity, through the real command
        and the real Authority (W385292 correction review of M385307): a
        minted set of the full MAX_LABELS lost one label and gained another
        by authorized acts, so it still holds MAX_LABELS. The refusal names
        the removing act BEFORE the adding act; the adding act alone is what
        the Authority refuses at capacity; following the named acts in the
        named order restores exactly the minted set, after which the same
        request is back at the fixture's binding boundary -- its original
        interruption, not a submission -- with nothing relabelled by the
        creation itself."""
        import re

        from baton_v12.authority.labels import MAX_LABELS

        minted = [f"label-{index:02}" for index in range(MAX_LABELS)]
        self.installed(jobs=[], line_declared_base="a" * 40,
                       canonical_target_id="target-1")
        first = self.stopped(self.labelled(*minted))
        self.assertIn("reported no binding", str(first))
        self.assertEqual(self.authority().labels_of(self.minted), minted)
        self.authority(writable=True).grant_capability(
            "baton.slaw", "manage-work-labels")

        def act(verb, operation_id, *labels):
            operands = [verb, "--participant", "baton.slaw",
                        "--work", self.minted, "--request-id", operation_id]
            for one in labels:
                operands += ["--label", one]
            return self.work_verb(*operands)

        code, said = act("unlabel-work", "drift-1", "label-00")
        self.assertEqual(code, 0, said)
        code, said = act("label-work", "drift-2", "extra")
        self.assertEqual(code, 0, said)
        drifted = sorted(minted[1:] + ["extra"])
        self.assertEqual(self.authority().labels_of(self.minted), drifted)
        self.assertEqual(len(drifted), MAX_LABELS)
        again = self.stopped(self.labelled(*minted))
        self.assertIn("this creation minted the Work", str(again))
        self.assertIn("is RESERVED", str(again))
        named = re.findall(r"`(baton-v12-stack job [^`]+)`", str(again))
        self.assertEqual(named, [
            f"baton-v12-stack job unlabel {self.minted} "
            f"--label extra",
            f"baton-v12-stack job label {self.minted} "
            f"--label label-00"])
        # THE OTHER ORDER IS WHAT THE AUTHORITY REFUSES: an addition to a
        # Work at capacity, leaving the set exactly as it was.
        code, said = act("label-work", "wrong-order", "label-00")
        self.assertEqual(code, 2, said)
        self.assertEqual(self.authority().labels_of(self.minted), drifted)
        # FOLLOWING THE NAMED ACTS, AS NAMED, IN ORDER, through the installed
        # router (01L S6d: the hint names `job label|unlabel J`).
        from tools import stack_command
        for index, command in enumerate(named):
            operands = command.split()[1:]
            said = io.StringIO()
            with mock.patch("sys.stdout", said):
                code = stack_command.main(operands + [
                    "--participant", "baton.slaw", "--request-id", f"restore-{index}",
                    "--authority-store", self.owned["authority_store"],
                    "--authority-uuid", self.owned["authority_uuid"]])
            self.assertEqual(code, 0, (command, said.getvalue()))
        self.assertEqual(self.authority().labels_of(self.minted), minted)
        third = self.stopped(self.labelled(*minted))
        self.assertIn("reported no binding", str(third))
        self.assertNotIn("minted the Work", str(third))
        self.assertNotIn("job label", str(third))
        self.assertEqual(self.authority().labels_of(self.minted), minted)
        self.assertEqual(self.submitted(fixture_job_id("job-cli-first")), [])
        record = self.authority().work_creation(self.minted)
        self.assertEqual(len(self.authority().work_label_events(self.minted)),
                         MAX_LABELS + 4)
        self.assertIsNotNone(record)

    def test_two_operands_that_are_one_key_refuse_before_any_effect(self):
        self.installed()
        refusal = self.stopped(self.labelled("v12", "V12"))
        self.assertIn("one label after normalization", str(refusal))
        # W386365: the Job's own Work was not made, which is the stronger
        # form of "carries no label".
        self.assertIsNone(self.authority().work_creation(self.minted))
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a"])

    def test_a_malformed_label_refuses_before_any_effect(self):
        self.installed()
        for bad in ("team=core", "v12,hot", "has space", "a" * 65):
            with self.subTest(bad=bad):
                refusal = self.stopped(self.labelled(bad))
                self.assertIn("a Job label is 1 to 64 characters",
                              str(refusal))
        self.assertNotIn(fixture_job_id("job-cli-first"), self.bindings())
        self.assertEqual(
            [one["job_id"] for one in self.install_document()["jobs"]],
            ["job-a"])


class AFreshInstallNeedsNoManualStep(ConnectedCreationCase):
    """Jobs 003 and 04F, joined: the documented fresh-install path under an
    ordinary operator umask of 0002, set in this process.

    `tools.bootstrap.main` installs the destination and the real catalog
    command registers a team and a project -- with no fixture-created store,
    no `ControlStore.open`/`JobStore.open` stand-in for a first start and no
    chmod. Then every path the install created is held to "no group/other
    write". The runtime stand-in and `_identity_of` are this suite's usual
    ones; nothing is built or executed.
    """

    def setUp(self):
        previous = os.umask(0o002)
        self.addCleanup(os.umask, previous)
        super().setUp()

    def fresh(self):
        document = self.document(owner_participant="baton.slaw")
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "operator-inputs.json")
        Path(inputs).write_text(json.dumps(document))
        runtime = self.stand_in_runtime()
        said = {"command": "baton-v12-stack", "frozen": True,
                "python": "3.13.7", "platform": "Linux", "machine": "x86_64",
                "schema_assets": {"agent-session-1.0": 10,
                                  "input-manifest-template": 30,
                                  "worker-control-1.0": 20},
                "native_rpds": str(Path(runtime) / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(bootstrap, "_identity_of",
                               lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(
                ["--inputs", inputs, *test_bootstrap.placing(self.state),
                 "--distro", runtime, "--no-repositories"], stream=out)
        return code, out.getvalue()

    def catalog(self, verb, *operands, expected=0):
        from tools import instance, project_catalog

        out = io.StringIO()
        selector = instance.layout(self.state)["instance"]
        code = project_catalog.main([verb, "--instance", selector, *operands],
                                    stream=out)
        self.assertEqual(code, expected, out.getvalue())
        return out.getvalue()

    def register_team(self, team, expected=0):
        return self.catalog("register-team", "--team", team, "--name", "Fresh",
                            "--request-id", "fresh-team-" + team,
                            expected=expected)

    def writable(self):
        offenders = []
        for directory, names, files in os.walk(self.state):
            for name in [directory] + [os.path.join(directory, one)
                                       for one in names + files]:
                info = os.lstat(name)
                if not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022:
                    offenders.append((name, oct(stat.S_IMODE(info.st_mode))))
        return offenders

    def test_bootstrap_then_owner_catalog_operations_need_no_manual_step(self):
        from tests.job_manager.project_fixture import PROJECT

        code, said = self.fresh()
        self.assertEqual(code, 0, said)
        self.assertEqual(os.umask(0o002), 0o002)
        self.owned = instance_identity(self.state)
        team = fixture_job_id("fresh-team")
        receipt = json.loads(self.register_team(team))
        self.assertEqual(json.loads(self.register_team(team)), receipt)
        source = [one for one in self.configuration()["workers"]
                  if one["role"] == "implementation"][0]
        self.catalog("register-project", "--project", PROJECT, "--name",
                     "Fresh project", "--team", team, "--source",
                     source["deployment"]["nominated_source"],
                     "--request-id", "fresh-project")
        self.assertIn(team, self.catalog("list-teams"))
        self.assertIn(PROJECT, self.catalog("list-projects"))
        # THE JOB STORE IS THE INSTALL'S, initialized by its owning opener.
        self.assertTrue(os.path.isfile(self.owned["job_store"]))
        store, _creation = self.rows()
        self.assertIsNotNone(store)
        # BOTH STORES THE INSTALL INITIALIZED carry the explicit owner mode.
        for name in ("control_store", "job_store"):
            self.assertEqual(stat.S_IMODE(os.lstat(self.owned[name]).st_mode), 0o644, name)
        self.assertEqual(self.writable(), [])

    def test_a_failed_control_store_open_surfaces_its_own_error(self):
        from baton_v12.worker_manager.store import ControlStore
        from tools import instance

        places = instance.layout(os.path.join(self.root, "never-installed"))
        with mock.patch.object(ControlStore, "open",
                               side_effect=OSError("the disk went away")):
            with self.assertRaises(bootstrap.BootstrapRefusal) as raised:
                bootstrap.initialize_control_store(
                    places, incarnation="bootstrap-test",
                    clock=lambda: "2026-09-02T00:00:00.000Z")
        said = str(raised.exception)
        self.assertIn("OSError: the disk went away", said)
        self.assertIn(places["control_store"], said)
        self.assertNotIsInstance(raised.exception.__context__, FileNotFoundError)
        self.assertFalse(os.path.lexists(places["control_store"]))

    def test_a_group_writable_destination_is_refused_before_install(self):
        # The fixture persisted this root's identity, so the destination
        # already exists; an operator made it group-writable.
        os.chmod(self.state, 0o775)
        code, said = self.fresh()
        self.assertEqual(code, 2, said)
        self.assertIn("chmod go-w " + self.state, said)
        self.assertFalse(os.path.lexists(os.path.join(self.state, "instance.json")))
        os.chmod(self.state, 0o755)
        code, said = self.fresh()
        self.assertEqual(code, 0, said)

    def test_a_group_writable_destination_is_refused_by_owner_commands(self):
        code, said = self.fresh()
        self.assertEqual(code, 0, said)
        os.chmod(self.state, 0o775)
        team = fixture_job_id("fresh-team")
        refused = self.register_team(team, expected=2)
        self.assertIn("destination at " + self.state, refused)
        self.assertIn("chmod go-w " + self.state, refused)
        self.assertEqual(json.loads(self.catalog("list-teams")), [])
        os.chmod(self.state, 0o755)
        self.register_team(team)

    def test_an_instance_installed_without_a_job_store_is_told_the_repeat(self):
        from tools import instance

        code, said = self.fresh()
        self.assertEqual(code, 0, said)
        places = instance.layout(self.state)
        os.unlink(places["job_store"])
        team = fixture_job_id("fresh-team")
        refused = self.register_team(team, expected=2)
        self.assertIn(places["job_store"] + " does not exist", refused)
        self.assertIn(" instance bootstrap --inputs " + places["install_inputs"], refused)
        out = io.StringIO()
        self.assertEqual(bootstrap.main(["--inputs", places["install_inputs"],
                                         "--no-repositories"], stream=out),
                         0, out.getvalue())
        self.assertIn(places["job_store"] + " (initialized)", out.getvalue())
        self.register_team(team)
        self.assertEqual(self.writable(), [])


if __name__ == "__main__":
    unittest.main()
