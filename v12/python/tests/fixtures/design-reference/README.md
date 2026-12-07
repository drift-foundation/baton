# Design reference

`w151_assignment_state_scenarios.py`: the W151 assignment-state design model's
executable acceptance scenarios, byte for byte (originally
`evidence/test_assignment_state_model.py` in the assignment-state-machine
record). `tests.authority.test_catalog` parses it and re-measures its scenario
count. It is read, never run: the name has no `test` prefix so discovery skips
it, and the model module it imports is not carried.
