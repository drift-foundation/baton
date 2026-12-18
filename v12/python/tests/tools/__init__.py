"""Regressions for the repository tooling under `v12/python/tools/`."""


# 06Q (owner rule: no live calls). A fixture once let `account add` reach the
# REAL `codex login --device-auth`, which asked the provider for a device code and
# hung. Modules that can reach a provider login install this guard as their
# `setUpModule`: stand-in `claude` and `codex` that refuse (exit 97) go first on
# PATH for every test in the module, so a missing fake fails in milliseconds
# instead of reaching a provider. A test's own fake CLI still wins where that test
# puts its fake first, as it must.
PROVIDER_CLI_REFUSED = 97


def install_provider_cli_guard():
    """Put refusing stand-ins for `claude` and `codex` first on PATH until the module ends."""
    import os
    import shutil
    import tempfile
    import unittest

    stubs = tempfile.mkdtemp(prefix="no-live-provider-cli-")
    for name in ("claude", "codex"):
        path = os.path.join(stubs, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\necho 'a test reached the real " + name + " CLI; refused (06Q guard)' >&2\n"
                         "exit " + str(PROVIDER_CLI_REFUSED) + "\n")
        os.chmod(path, 0o755)
    before = os.environ.get("PATH", "")
    os.environ["PATH"] = stubs + os.pathsep + before

    def restore():
        os.environ["PATH"] = before
        shutil.rmtree(stubs, ignore_errors=True)

    unittest.addModuleCleanup(restore)


def assert_provider_cli_guarded(case):
    """The guard is in force: each provider CLI on PATH is the refusing stand-in."""
    import shutil
    import subprocess

    for name in ("claude", "codex"):
        found = shutil.which(name)
        case.assertIsNotNone(found, name)
        case.assertIn("no-live-provider-cli-", found)
        case.assertEqual(subprocess.run([found], capture_output=True, timeout=10).returncode, PROVIDER_CLI_REFUSED)
