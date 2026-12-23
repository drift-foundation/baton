"""084A1 (DESIGN SCH-1c): the six built-in job templates are files, and one validator reads every template file.

The golden half proves each packaged file against the former hand-written table, held here as fixed expectations
(the declarations' canonical digests, as `test_proposal_output_limit` and `test_design_approval` pin three of
them) and against `role_contract`'s descriptors: stage graph, each stage's written outputs, the Run's output
declaration (their union: names, order and caps) and names. design-code/1's four-stage file is its one intended
difference. The refusal half drives every instance-free rule of SCH-1c's validation (084B2a: no `workers`; `produces`
is what the stage writes; optional `tier` and `provider`) through `templates.check_file` and the install identity rule
through `templates.installable`. Pure: files under this case's own temporary root, no store, engine or provider.
"""
import copy
import json
import os
import pathlib
import tempfile
import unittest

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import role_contract, templates
from tests.manager import disk_roots

MIB = 1048576
FULL = ["proposal", "findings", "logs", "handoff", "response"]

# THE FORMER TABLE'S DECLARATIONS, by canonical digest (taken from 12.14.2, before the table became files).
FORMER_DIGESTS = {
    "implementation-review/1": "83a737b83b7615981e1437895ceb0ddb5ba8a13fd47097366e817135a308c1eb",
    "implementation-review/2": "2388d55d0a469efec272bb0f67bfa3ec2b5c3d6c8c8afbd3d5f244117ae4e2fe",
    "implementation-review/3": "0589d8544907d5753688a234addfb879760691c41c687805c243a98b0cc3240b",
    "implementation-review/4": "53ddac5c23e3b8065ff1579f65e6240978e608b59b2c853418b514262d51ed35",
    "design-code/1": "2a0796003cc191f9c8c4af5710e387b7825efd5ec605274c5ad8902bd5caf3cc",
    "design-code/2": "92037274ae764fa5739761362559d83f1d5b83d19cfd0457c952eeca9bf50bde",
}
# AND ITS PHASE NAMES, keyed by version and stage key.
FORMER_NAMES = {
    "implementation-review/1": {"implementation": "Implementation", "review": "Review"},
    "implementation-review/2": {"implementation": "Implementation", "review": "Review"},
    "implementation-review/3": {"implementation": "Implementation", "review": "Review"},
    "implementation-review/4": {"implementation": "Implementation", "review": "Review"},
    "design-code/1": {"implementation": "Design and code", "review": "Review"},
    "design-code/2": {"design": "Design", "design-review": "Design review", "implementation": "Code implementation",
                      "review": "Code review"},
}
# PROPOSAL 2.10, as the files must say it: (id, role, kind, depends_on, name, approval) per stage, the Run's output
# declaration and the candidate cap.
PAIR = [("implementation", "implementation", "produce", [], "Implementation", False),
        ("review", "review", "review", ["implementation"], "Review", False)]
FILES = {
    "implementation-review/1": (PAIR, FULL[:3], MIB),
    "implementation-review/2": (PAIR, FULL[:3], MIB),
    "implementation-review/3": (PAIR, FULL, MIB),
    "implementation-review/4": (PAIR, FULL, 104857600),
    "design-code/1": ([("design", "implementation", "produce", [], "Design", False),
                       ("design-review", "review", "review", ["design"], "Design review", True),
                       ("implementation", "implementation", "produce", ["design-review"], "Implementation", False),
                       ("review", "review", "review", ["implementation"], "Review", False)], FULL, MIB),
    "design-code/2": ([("design", "design", "produce", [], "Design", False),
                       ("design-review", "review", "review", ["design"], "Design review", True),
                       ("implementation", "implementation", "produce", ["design-review"], "Code implementation", False),
                       ("review", "review", "review", ["implementation"], "Code review", False)], FULL, MIB),
}


class TheBuiltInsAreTheFormerTable(unittest.TestCase):
    def test_the_six_files_are_packaged_beside_their_module_and_named_for_their_template(self):
        here = pathlib.Path(templates.BUILTIN_DIRECTORY)
        self.assertEqual(sorted(one.name for one in here.iterdir()), sorted(templates.BUILTIN_FILES))
        self.assertEqual(sorted(templates.BUILTINS), sorted(FILES))
        for name in FILES:
            self.assertEqual(templates.builtin_bytes(name), (here / templates.file_name(name)).read_bytes())
        spec = (pathlib.Path(__file__).resolve().parents[2] / "packaging" / "stack.spec").read_text()
        self.assertIn('"job_manager", "templates", "*.json"', spec)
        self.assertIn('os.path.join("baton_v12", "job_manager", "templates")', spec)

    def test_each_file_says_what_proposal_2_10_says(self):
        for name, (stages, outputs, cap) in FILES.items():
            with self.subTest(template=name):
                held = templates.BUILTINS[name]
                document = json.loads(templates.builtin_bytes(name))
                self.assertEqual(document["schema"], templates.FILE_SCHEMA)
                self.assertEqual([(one["id"], one["role"], one["kind"], list(one["depends_on"]), one["name"],
                                   "approval" in one) for one in held["stages"]], stages)
                self.assertEqual(templates._detached(templates.run_outputs(held)),
                                 [[output, cap if output == "proposal" else MIB] for output in outputs])
                for one, written in zip(held["stages"], document["stages"]):
                    # EACH STAGE WRITES ITS OWN KIND'S OUTPUTS, and the file names no worker template.
                    self.assertNotIn("workers", written)
                    self.assertEqual(templates._detached(one["produces"]),
                                     [[output, cap if output == "proposal" else MIB] for output in outputs
                                      if output in role_contract.KIND_OUTPUTS[one["kind"]]])
                    self.assertEqual(list(one["consumes"]), ["proposal"] if one["kind"] == "review" else [])

    def test_the_declarations_every_reader_reads_are_byte_for_byte_the_former_ones(self):
        for name, checksum in FORMER_DIGESTS.items():
            with self.subTest(template=name):
                version = templates.TEMPLATE_PREFIX + name
                self.assertEqual(digest(templates.template_document(version)), "sha256:" + checksum)
                self.assertEqual(dict(templates.PHASE_NAMES[version]), FORMER_NAMES[name])
                self.assertEqual(templates.phase_names(version), FORMER_NAMES[name])

    def test_each_file_declares_its_role_contracts_outputs_order_and_caps(self):
        for name in FILES:
            version = templates.TEMPLATE_PREFIX + name
            contract = role_contract.contract_for(version)
            with self.subTest(template=name):
                if contract is None:
                    # `/1` is bound to no contract: its legacy outputs are the candidate and the two review
                    # outputs, each at the legacy cap (`template_candidate_cap`).
                    self.assertEqual(name, "implementation-review/1")
                    expected = [[one, role_contract.template_candidate_cap(version)] for one in FULL[:3]]
                else:
                    expected = [[one["name"], one["constraints"]["max_bytes"]] for one in contract["outputs"]]
                    self.assertEqual(role_contract.declared_caps(version), expected)
                self.assertEqual(templates._detached(templates.run_outputs(templates.BUILTINS[name])), expected)
                for stage in templates.BUILTINS[name]["stages"]:
                    if contract is not None:
                        # design-code/2's contract names its roles by stage key; the others by role.
                        [role] = ([one for one in contract["roles"] if one["role"] == stage["id"]]
                                  or [one for one in contract["roles"] if one["role"] == stage["role"]])
                        self.assertEqual(role["produces"], list(templates.written_outputs(stage)))

    def test_each_declaration_is_its_files_graph_except_design_code_1(self):
        """The derivation: a role per stage keyed by stage id, each producing its own kind's outputs; the rules
        name the delivery review and the last producer. design-code/1 is the ONE intended difference: its file is
        the approved four-stage target and its Runs keep implementation-review/3's graph until 084E/084A2."""
        for name, held in templates.BUILTINS.items():
            declared = templates.template_document(templates.TEMPLATE_PREFIX + name)
            graph = [(one["id"], one["id"], list(one["depends_on"]), list(one["consumes"]))
                     for one in held["stages"]]
            roles = [(one["role"], one["kind"], one["depends_on"], one["consumes"]) for one in declared["roles"]]
            with self.subTest(template=name):
                if name == "design-code/1":
                    self.assertEqual(len(held["stages"]), 4)
                    self.assertEqual(declared["roles"], templates.template_document(
                        templates.IMPLEMENTATION_REVIEW_3)["roles"])
                    self.assertNotEqual(roles, graph)
                    continue
                self.assertEqual(roles, graph)
                self.assertEqual(declared["completion"]["deciding_role"], held["stages"][-1]["id"])
                self.assertEqual(declared["correction"]["repeats"], ["implementation", "review"])


def written(kind):
    return [{"output": one} for one in role_contract.KIND_OUTPUTS.get(kind, ("proposal",))]


def stage(key, kind, depends=(), **more):
    held = {"id": key, "name": key.capitalize(), "role": "author" if kind == "produce" else "critic", "kind": kind,
            "depends_on": list(depends), "consumes": ["proposal"] if kind == "review" else [],
            "produces": written(kind)}
    held.update(more)
    return held


def document(*stages):
    return {"schema": templates.FILE_SCHEMA, "template": "team-flow/1",
            "stages": list(stages) or [stage("build", "produce"), stage("check", "review", ["build"])]}


class TheValidatorRefusesNamingTheFix(unittest.TestCase):
    def refused(self, held, *said):
        with self.assertRaises(ContractRefusal) as caught:
            templates.check_file(held)
        for one in said:
            self.assertIn(one, str(caught.exception))
        return caught.exception

    def test_a_valid_team_file_is_checked_and_normalized(self):
        held = templates.check_file(document())
        self.assertEqual(held["template"], "team-flow/1")
        self.assertEqual(held["version"], "baton.v12.job-template.team-flow/1")
        self.assertEqual(held["digest"], digest(document()))
        self.assertEqual(held["stages"][0]["produces"], [["proposal", MIB], ["handoff", MIB]])
        self.assertEqual(held["stages"][1]["produces"], [[one, MIB] for one in FULL[1:3] + FULL[4:]])
        self.assertEqual(templates.run_outputs(held), [[one, MIB] for one in FULL])

    def test_the_bytes_are_bounded_utf8_json_without_duplicate_keys(self):
        for payload, said in ((b" " * (templates.MAX_FILE_BYTES + 1), str(templates.MAX_FILE_BYTES)),
                              (b"\xff\xfe{}", "UTF-8"), (b"{not json", "readable JSON"),
                              (b'{"schema": "a", "schema": "b"}', "twice")):
            with self.subTest(said=said), self.assertRaises(ContractRefusal) as caught:
                templates.file_of_bytes(payload)
            self.assertIn(said, str(caught.exception))
        self.assertEqual(templates.file_of_bytes(json.dumps(document()).encode()), document())

    def test_malformed_or_unknown_members_and_names(self):
        held = document()
        held["extra"] = 1
        self.refused(held, "extra")
        held = document()
        held["stages"][0]["colour"] = "red"
        self.refused(held, "colour")
        # 084B2a: A STAGE NAMES NO WORKER TEMPLATE any more; `workers` is an unknown member.
        held = document()
        held["stages"][1]["workers"] = "team-flow/1"
        self.refused(held, "workers")
        self.refused(dict(document(), schema="baton.v12.job-template/2"), "Set \"schema\"")
        for name in ("Team/1", "t/1", "team/0", "team", "team--flow/1", "team/01", "a" * 49 + "/1"):
            with self.subTest(name=name):
                self.refused(dict(document(), template=name), "NAME/N", "Write it that way")
        self.refused(document(stage("Build", "produce"), stage("check", "review", ["Build"])), "slug", "Rename it")
        self.refused(document(stage("build", "make")), "kind is one of produce, review")
        self.refused(document(stage("build", "produce", approval="anyone"), stage("check", "review", ["build"])),
                     '"approval": "owner"')

    def test_stage_counts_ids_and_names(self):
        self.refused(document(*[]) | {"stages": []}, "1-8")
        many = [stage("s0", "produce")] + [stage("s" + str(i), "review", ["s" + str(i - 1)]) for i in range(1, 9)]
        self.refused(document(*many), "has 9 stages")
        self.refused(document(stage("build", "produce"), stage("build", "review", ["build"])),
                     "two stages with the id 'build'")
        self.refused(document(stage("build", "produce", name=" "), stage("check", "review", ["build"])),
                     "blank phase", "nonblank display name")
        # review r2 C-e: the EMPTY name takes the same remedy.
        self.refused(document(stage("build", "produce", name=""), stage("check", "review", ["build"])),
                     "blank phase", "nonblank display name")
        self.refused(document(stage("build", "produce", name="N" * 41), stage("check", "review", ["build"])),
                     "41-character phase", "shorten it to at most 40 characters")
        templates.check_file(document(stage("build", "produce", name="N" * 40), stage("check", "review", ["build"])))
        self.refused(document(stage("build", "produce", name="Same"), stage("check", "review", ["build"], name="Same")),
                     "never a name", "its own display name")

    def test_outputs_unknown_out_of_order_paired_bounded_owed_and_of_the_stages_kind(self):
        def produces(build, check=None):
            return document(stage("build", "produce", produces=build),
                            stage("check", "review", ["build"], produces=written("review") if check is None else check))
        self.refused(produces([{"output": "proposal"}, {"output": "notes"}]), "'notes'", "Baton's outputs")
        self.refused(produces([{"output": "handoff"}, {"output": "proposal"}]),
                     "out of Baton's order", "Reorder it as proposal, handoff")
        self.refused(produces([{"output": "proposal"}, {"output": "proposal"}]), "twice")
        for size in (0, 104857601, "1", True):
            with self.subTest(size=size):
                self.refused(produces([{"output": "proposal", "max_bytes": size}, {"output": "handoff"}]),
                             "max_bytes is an integer from 1 to 104857600")
        self.refused(produces([{"output": "proposal", "size": 1}]), "size")
        # OWED: a producer writes its proposal; a review its findings and logs.
        self.refused(produces([{"output": "handoff"}]), "does not produce proposal", "Add proposal")
        self.refused(produces(written("produce"), [{"output": "findings"}]), "does not produce logs")
        # 084B2a: A STAGE WRITING ANOTHER KIND'S OUTPUTS is refused, naming what each kind writes.
        self.refused(produces([{"output": "proposal"}, {"output": "findings"}, {"output": "logs"}]),
                     "produces findings, logs, which another kind writes", "Remove findings, logs")
        self.refused(produces(written("produce"), [{"output": "proposal"}] + written("review")),
                     "'check' is a review stage and produces proposal")
        # THE PAIR: producers write handoff exactly when reviews write response (all or none).
        self.refused(produces([{"output": "proposal"}]), "'build' do(es) not", "or remove both everywhere")
        self.refused(produces(written("produce"), [{"output": "findings"}, {"output": "logs"}]), "'check' do(es) not")
        templates.check_file(produces([{"output": "proposal"}], [{"output": "findings"}, {"output": "logs"}]))
        three = document(stage("build", "produce"), stage("check", "review", ["build"]),
                         stage("more", "produce", ["check"], produces=[{"output": "proposal"}]),
                         stage("final", "review", ["more"]))
        self.refused(three, "'more' do(es) not")

    def test_the_run_output_declaration_is_the_union_at_the_largest_cap(self):
        held = templates.check_file(document(
            stage("research", "produce", produces=[{"output": "proposal", "max_bytes": 4096}, {"output": "handoff"}]),
            stage("check", "review", ["research"]),
            stage("build", "produce", ["check"], produces=[{"output": "proposal", "max_bytes": 104857600},
                                                           {"output": "handoff"}]),
            stage("final", "review", ["build"])))
        self.assertEqual(held["stages"][0]["produces"], [["proposal", 4096], ["handoff", MIB]])
        self.assertEqual(templates.run_outputs(held),
                         [["proposal", 104857600]] + [[one, MIB] for one in FULL[1:]])

    def test_dependencies_known_earlier_never_itself_and_serial(self):
        self.refused(document(stage("build", "produce", ["check"]), stage("check", "review", ["build"])),
                     "'check', which is no earlier stage")
        self.refused(document(stage("build", "produce", ["build"]), stage("check", "review", ["build"])),
                     "depends on itself")
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build", "build"])), "twice")
        # TWO STAGES THAT COULD RUN AT ONCE: polish does not follow check.
        parallel = document(stage("build", "produce"), stage("check", "review", ["build"]),
                            stage("polish", "produce", ["build"], role="author"),
                            stage("final", "review", ["polish"]))
        self.refused(parallel, "'polish' does not depend on 'check'", "Add 'check' to its depends_on")
        self.refused(document(stage("build", "produce", consumes=["findings"]), stage("check", "review", ["build"])),
                     "no stage it depends on writes")
        # review r1 #10: A DEPENDENCY THAT IS NOT AN ID is refused by name, never a TypeError.
        for bad in ({"id": "build"}, ["build"], 7, None):
            with self.subTest(dependency=bad):
                self.refused(document(stage("build", "produce"), stage("check", "review", [bad])),
                             "lists stage ids", "Write the id of an earlier stage as a string")

    def test_a_stage_consumes_only_what_its_dependency_kind_writes(self):
        """review r1 C-a: a produce stage writes only its proposal and handoff, a review only its findings, logs and
        response, so that is all a dependency makes available."""
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build"],
                                                                consumes=["proposal", "findings"])),
                     "consumes 'findings', which no stage it depends on writes")
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build"]),
                              stage("more", "produce", ["check"], consumes=["proposal"], role="author"),
                              stage("final", "review", ["more"])),
                     "consumes 'proposal', which no stage it depends on writes")
        templates.check_file(document(stage("build", "produce"), stage("check", "review", ["build"]),
                                      stage("more", "produce", ["check"], consumes=["findings", "logs", "response"]),
                                      stage("final", "review", ["more"])))
        templates.check_file(document(stage("build", "produce"), stage("check", "review", ["build"]),
                                      stage("more", "produce", ["check"], consumes=["proposal"], depends_on=["build", "check"]),
                                      stage("final", "review", ["more"])))

    def test_each_review_judges_one_producer_and_a_producer_has_one_review(self):
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build"], consumes=[])),
                     "must consume 'proposal' from exactly one producer")
        two = document(stage("build", "produce"), stage("more", "produce", ["build"]),
                       stage("check", "review", ["build", "more"]))
        self.refused(two, "depends on 2 producer(s)")
        qa = document(stage("build", "produce"), stage("check", "review", ["build"]),
                      stage("qa", "review", ["build", "check"], role="critic"))
        self.refused(qa, "has two reviews", "(S2)")

    def test_the_last_stage_is_the_delivery_review(self):
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build"]),
                              stage("more", "produce", ["check"])), "is not the delivery review")
        self.refused(document(stage("build", "produce")), "is not the delivery review")
        earlier = document(stage("first", "produce"), stage("second", "produce", ["first"]),
                           stage("check2", "review", ["second"]),
                           stage("check1", "review", ["first", "check2"]))
        self.refused(earlier, "'check1' is not the delivery review", "the last producer ('second')")

    def test_one_approval_never_on_the_last_stage(self):
        self.refused(document(stage("build", "produce", approval="owner"), stage("check", "review", ["build"]),
                              stage("more", "produce", ["check"], approval="owner"),
                              stage("final", "review", ["more"])), "at most one approval")
        self.refused(document(stage("build", "produce"), stage("check", "review", ["build"], approval="owner")),
                     "after its last stage")
        templates.check_file(document(stage("build", "produce", approval="owner"), stage("check", "review", ["build"])))

    def test_a_role_is_the_teams_word_and_chooses_nothing(self):
        """084B2a: no worker template, so a role carries no kind or output rule: one role word may name a producer
        and a review, and two stages of one role may write different outputs."""
        templates.check_file(document(stage("build", "produce", role="team"), stage("check", "review", ["build"],
                                                                                    role="team")))
        templates.check_file(document(
            stage("build", "produce", produces=[{"output": "proposal", "max_bytes": 4096}, {"output": "handoff"}]),
            stage("check", "review", ["build"]), stage("more", "produce", ["check"]),
            stage("final", "review", ["more"])))

    def test_instructions_and_resource_limits_are_bounded(self):
        self.refused(document(stage("build", "produce", instructions="x" * 4097), stage("check", "review", ["build"])),
                     "at most 4096 UTF-8 bytes")
        templates.check_file(document(stage("build", "produce", instructions="é" * 2048),
                                      stage("check", "review", ["build"])))
        with self.assertRaises(ContractRefusal):
            templates.check_file(document(stage("build", "produce", resource_limits={"cpu_millis": "lots"}),
                                          stage("check", "review", ["build"])))

    def test_a_stage_may_name_its_tier(self):
        held = templates.check_file(document(stage("build", "produce", tier=2), stage("check", "review", ["build"],
                                                                                     tier=0)))
        self.assertEqual([one.get("tier") for one in held["stages"]], [2, 0])
        self.assertNotIn("tier", templates.check_file(document())["stages"][0])
        for bad in (-1, 1.5, "2", True, None, [1]):
            with self.subTest(tier=bad):
                self.refused(document(stage("build", "produce", tier=bad), stage("check", "review", ["build"])),
                             "'build''s tier is a non-negative integer", "remove it to run at the Job's default tier")

    def test_a_stage_may_name_any_provider_slug_and_nothing_lists_providers(self):
        held = templates.check_file(document(stage("build", "produce", provider="gemini"),
                                             stage("check", "review", ["build"], provider="claude")))
        self.assertEqual([one.get("provider") for one in held["stages"]], ["gemini", "claude"])
        for bad in ("Claude", "open ai", "", 7, None, "a" * 49):
            with self.subTest(provider=bad):
                self.refused(document(stage("build", "produce", provider=bad), stage("check", "review", ["build"])),
                             "'build''s provider is a slug", "Rename it")

    def test_the_delivery_review_may_name_a_producers_provider(self):
        # 084L2 (owner Round 13 decision 1): another provider is preferred, required only by the Run's
        # `--provider-diversity required` (the binding sets), never by the file.
        held = templates.check_file(document(stage("build", "produce", provider="claude"),
                                             stage("check", "review", ["build"], provider="claude")))
        self.assertEqual([one.get("provider") for one in held["stages"]], ["claude", "claude"])
        # AN EARLIER REVIEW MAY: only the delivery review is held to it; and a stage without one uses the Run's
        # default worker for its kind, which binding keeps independent.
        templates.check_file(document(stage("research", "produce", provider="codex"),
                                      stage("look", "review", ["research"], provider="codex"),
                                      stage("build", "produce", ["look"]),
                                      stage("check", "review", ["build"], provider="claude")))
        templates.check_file(document(stage("build", "produce", provider="claude"), stage("check", "review", ["build"])))


class TheInstallIdentity(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="template-files-", dir=disk_roots.disk_backed_root()))
        self.addCleanup(disk_roots.remove_owned_root, str(self.root))

    def install(self, held, name=None):
        place = self.root / templates.INSTALLED_DIRECTORY
        place.mkdir(parents=True, exist_ok=True)
        (place / (name or templates.file_name(held["template"]))).write_text(json.dumps(held))

    def test_a_built_in_name_is_refused_and_same_bytes_are_a_no_op_and_other_bytes_name_the_next(self):
        with self.assertRaises(ContractRefusal) as caught:
            templates.installable(templates.check_file(dict(document(), template="design-code/9")), {})
        self.assertIn("built-in template name", str(caught.exception))
        first = templates.check_file(document())
        self.assertFalse(templates.installable(first, {}))
        self.install(document())
        installed = templates.installed_templates(self.root)
        self.assertEqual(list(installed), ["team-flow/1"])
        self.assertTrue(templates.installable(first, installed))
        changed = copy.deepcopy(document())
        changed["stages"][0]["name"] = "Author"
        self.install(dict(changed, template="team-flow/4"))
        with self.assertRaises(ContractRefusal) as caught:
            templates.installable(templates.check_file(changed), templates.installed_templates(self.root))
        # review r1 EDGE: the next FREE version after the conflicting one, not after the highest installed.
        self.assertIn("'team-flow/2'", str(caught.exception))
        self.install(dict(changed, template="team-flow/2"))
        with self.assertRaises(ContractRefusal) as caught:
            templates.installable(templates.check_file(changed), templates.installed_templates(self.root))
        self.assertIn("'team-flow/3'", str(caught.exception))

    def test_installed_files_are_read_checked_and_named_for_their_template(self):
        self.assertEqual(templates.installed_templates(self.root), {})
        self.install(document())
        (self.root / templates.INSTALLED_DIRECTORY / ".template-x.new").write_text("partial")
        held = templates.installed_templates(self.root)["team-flow/1"]
        self.assertEqual(held["path"], os.path.join(str(self.root), templates.INSTALLED_DIRECTORY, "team-flow-1.json"))
        self.install(document(), name="misnamed-1.json")
        with self.assertRaises(ContractRefusal) as caught:
            templates.installed_templates(self.root)
        self.assertIn("Move it out of", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
