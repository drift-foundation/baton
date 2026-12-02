# The derived judgment checkout receives the wrong source identity

A focused comparison for Job a73 used base 81f018fd and the retained candidate 17cf0d1d. All twelve failures from the final candidate gate reproduced on the unmodified base. Each reached pending_judgments and observed zero judges where three were required. The original candidate gate ran 210 cases, with 198 passing.

A simulated manager probe on the base traced the first refusal to source ownership. judge_result clones the configured origin into a new source directory, then calls materialize with the new directory as both arguments. The clone records the original repository as origin. The ownership check therefore refuses. On a later sweep the directory exists, creation is skipped and rev-parse HEAD returns 128 because HEAD has no revision.

In a disposable copy of 17cf0d1d, changing only the first argument of that call from source to origin made all twelve cases pass. This experiment covers fresh creation. A production correction also needs recovery of a partial checkout, rejection of a foreign origin, and verification of the exact candidate, tree and clean workspace. The 210-test gate has not been rerun with the experimental change.

## Compared cases

All IDs below belong to tests.tools.test_execution_limits.TheComposedHostVerificationUsesTheJobsCeiling. Each failed with the same assertion on base and candidate and passed with the experimental change.

- test_a_post_import_hold_is_not_reachable_by_the_supported_recovery
- test_a_post_import_overrun_runs_once_and_defers
- test_a_post_import_restart_keeps_one_unchanged_queue_hold
- test_a_post_import_scratch_is_released_by_the_same_close
- test_a_post_import_start_failure_is_the_same_shape
- test_a_post_import_start_failures_scratch_is_released_too
- test_a_repeated_tick_after_that_runs_no_second_command
- test_the_composed_causal_owner_runs_under_the_jobs_ceiling
- test_the_failed_scratch_is_disposed_of
- test_the_post_import_verification_uses_the_jobs_ceiling
- test_the_retention_key_distinguishes_its_operands_at_the_unit
- test_this_deployment_can_admit_only_one_derived_result
