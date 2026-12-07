# Regression traces

`scheduler-stress-trace-160959-composed.json`: the composed deterministic
scheduler-stress trace 160959 from the retired deterministic-scheduler-stress
record, kept byte for byte.
`tests.tools.test_correction_restart` pins its sha256 (`5a3ead46…`) and checks
that every one of its 18 schedules still validates under today's
`scheduler_trace` rules.
