"""W2845 cut 5 — the portable catalog, compared against the frozen reference.

The boundary calls the 64 W151 design cases and the 75 frozen Node reference
tests a MIGRATION CHECKLIST.  A checklist nobody compares is a list, so this
file does the comparison: it reads the frozen sources and reports what this
Python suite carries.

2026-12-06: the Node prototype is retired and its frozen tests are no longer
carried, so the Node half of the checklist can no longer be re-measured.  What
stays is the W151 design model, preserved verbatim under
`tests/fixtures/design-reference/`, the named Python counterpart of each
retired Node file, and the obligation-area check.

WHAT IT DOES NOT DO, said plainly so nobody reads more into a green run:

  * It asserts no name-for-name equality.  The port is by OBLIGATION -- the same
    rule reads differently in a language without getters -- so an equality
    assertion would either be false or force a bad transliteration.
  * The area check below catches an obligation area DISAPPEARING from the suite.
    It says nothing about how well that area is covered; independent review and
    mutation runs are what measure that, and a word in a test name is not
    evidence of a guard.

What it does assert: the design reference is present and READ, its size is
re-measured rather than quoted, every retired frozen file still has a named
Python counterpart, and no obligation area has silently gone missing.
"""

import ast
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve()
DISTRIBUTION = HERE.parents[2]
SUITE = DISTRIBUTION / "tests" / "authority"
# The W151 design model's acceptance scenarios, byte for byte. Named without a
# `test` prefix so that discovery never runs it; it is read, not executed.
DESIGN_MODEL = (DISTRIBUTION / "tests" / "fixtures" / "design-reference"
                / "w151_assignment_state_scenarios.py")

# The retired Node reference files, by name only: the bytes are gone, and the
# counterpart map below is what still says where each one's obligations went.
FROZEN_FILES = ("authority_assignment.test.mjs", "authority_boundary.test.mjs",
                "authority_contract.test.mjs", "authority_operations.test.mjs",
                "authority_race.test.mjs", "authority_restart.test.mjs")

# Which Python file carries each frozen reference file's obligations.  Written
# out, because "somewhere in the suite" is not a mapping.
COUNTERPARTS = {
    "authority_assignment.test.mjs": "test_assignment.py",
    "authority_boundary.test.mjs": "test_boundary.py",
    "authority_contract.test.mjs": "test_contract.py",
    "authority_operations.test.mjs": "test_operations.py",
    "authority_race.test.mjs": "test_operations.py",
    "authority_restart.test.mjs": "test_operations.py",
}

# Each area lists the ALTERNATIVE fragments that would show it is still here.
# Alternatives rather than one word, because a single fragment fails for the
# wrong reason -- it fails when a case is RENAMED, which is not a defect, and
# writing `policy_generation` when the case reads "binds the generation it was
# granted under" measures my guess at the name rather than the coverage.
AREAS = {
    "the generation counter": ("generation",),
    "the deployment-wide slot": ("slot",),
    "every Handler-clear path": ("handler_clear",),
    "fencing": ("fence",),
    "typed gates": ("gate",),
    "the operation journal": ("journal", "replay"),
    "both kinds of refusal": ("durabl", "ordinary_refusal"),
    "retirement": ("retirement",),
    "settlement": ("settle",),
    "restart": ("restart", "reopen", "survive"),
    "real-process races": ("across_processes", "competing_claims"),
    "contract progression": ("contract",),
    "the proposal": ("proposal",),
    "the four receipts": ("receipt",),
    "configured capabilities": ("capabilit", "capability"),
    "the policy generation": ("granted_under", "policy_generation"),
    "authorized close": ("close",),
    "non-adopting create and open": ("requires_absence", "recognized_store",
                                     "adopt"),
    "exact built-in operands": ("built_ins", "exact_json"),
    "hostile values": ("runs_what_it_is_given", "never_runs_the_value"),
    "the two faces": ("faces", "bootstrap_face"),
    "the session binding": ("binding", "bound_to_one"),
}


def python_case_names():
    names = set()
    for source in sorted(SUITE.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                names.add(node.name)
    return names


class TheMigrationChecklistIsRead(unittest.TestCase):
    """A checklist nobody compares is a list."""

    def test_the_design_reference_is_present_and_readable(self):
        # Standing rather than done once: a silently absent reference would
        # make every "carried forward" claim unverifiable.
        self.assertTrue(DESIGN_MODEL.is_file(), str(DESIGN_MODEL))

    def test_every_frozen_reference_file_has_a_named_counterpart(self):
        for frozen, counterpart in sorted(COUNTERPARTS.items()):
            with self.subTest(frozen=frozen):
                self.assertIn(frozen, FROZEN_FILES)
                self.assertTrue((SUITE / counterpart).is_file(), counterpart)

    def test_the_design_catalog_is_measured_rather_than_remembered(self):
        # A number in a document and a number in a tree are different facts.
        model = ast.parse(DESIGN_MODEL.read_text(encoding="utf-8"))
        design = sum(1 for node in ast.walk(model)
                     if isinstance(node, ast.FunctionDef)
                     and node.name.startswith("test_"))
        self.assertGreaterEqual(design, 64,
                                f"the design model now measures {design}")

    def test_no_obligation_area_has_vanished_from_the_suite(self):
        joined = " ".join(sorted(python_case_names()))
        for area, alternatives in sorted(AREAS.items()):
            with self.subTest(area=area):
                # An empty alternative list would pass vacuously, which is the
                # failure mode of every table-driven check.
                self.assertTrue(alternatives, area)
                self.assertTrue(any(fragment in joined
                                    for fragment in alternatives), area)

    def test_the_suite_is_one_gate_and_not_a_pile_of_files(self):
        # Every case lives under tests/authority, so `just gate` runs all of
        # them and nothing sits outside the gate claiming to cover something.
        files = sorted(path.name for path in SUITE.glob("test_*.py"))
        self.assertEqual(files, ["test_assignment.py", "test_boundary.py",
                                 "test_catalog.py",
                                 # W16823's closed claim result and the
                                 # schema-4 boundary it forced. No frozen Node
                                 # counterpart: the frozen host answers a bare
                                 # assignment and has no decision to carry.
                                 "test_claim_result.py",
                                 "test_contract.py",
                                 # W321688's canonical dossier binding. No
                                 # frozen Node counterpart either: the frozen
                                 # host had no record binding at all, which is
                                 # the gap the pilot assessment recorded.
                                 "test_dossier.py",
                                 "test_identity.py",
                                 # 01L S7 (02H): the owner's Job archive, its
                                 # journal receipts and its read. No frozen
                                 # Node counterpart: the frozen host has no
                                 # Job archive to port.
                                 "test_job_archive.py",
                                 "test_operations.py",
                                 # W16821's correction: the principal/scope
                                 # seam and the schema-2 initialization
                                 # boundary.  It carries no frozen Node
                                 # counterpart because the frozen host has no
                                 # principal to port -- which is the finding.
                                 "test_principal_scope.py",
                                 "test_project_catalog.py", "test_run_selection.py",
                                 "test_session.py", "test_store.py",
                                 # The stable compact operator-facing Work ID
                                 # and the thread/discussion/tag annotations a
                                 # Work carries from capture. No frozen Node
                                 # counterpart: the frozen host has no compact
                                 # spelling to port.
                                 "test_work_display.py",
                                 # W29400's Work-label authority model. Like
                                 # the principal seam, it carries no frozen
                                 # Node counterpart: the frozen host has no
                                 # Work labels to port.
                                 "test_work_label_exposure.py",
                                 "test_work_labels.py",
                                 # W385331: the durable attributed Work
                                 # message, its reply and its effect.
                                 "test_work_messages.py"])
        self.assertEqual([path.name for path in
                          DISTRIBUTION.glob("tests/test_*.py")], [])


if __name__ == "__main__":
    unittest.main()
