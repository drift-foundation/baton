"""The deterministic test tree, and the one thing it may never do.

W194457, operational finding: a wiring attempt in claim 195045 reached
`single_worker._engine_run` -- `subprocess.run` on a real `docker run` argv --
and HUNG until the test process was killed. Whether a container actually
started is not knowable after the fact. The design that reached the engine has
since been superseded by the owner's trusted-configuration decision, so nothing
in the product tries to start a container from a composition any more. THE
GUARD STAYS ANYWAY: it costs one environment lookup, it is not about that
design, and a tree that can hang on an unintended `docker run` is one that can
hang again for a reason nobody has thought of yet.

WHY IT FAILS FAST RATHER THAN RECORDING. A hang is the worst possible shape for
this mistake: it produces no traceback, no named resource and no bound on what
was created. Raising on the FIRST unintended call gives the exact stack that
reached the boundary, before any container exists, and the suite fails in
milliseconds instead of hanging.

WHY IT IS NOT `subprocess.run`. Plenty of deterministic cases legitimately run
local processes. The guarded boundary is the single place this package starts
CONTAINERS, so the guard says exactly what it means.

THE ENGINE SUITES ARE UNAFFECTED. `tests/manager/test_*_engine.py` drive a real
engine through their own `subprocess.run` and their own skip conditions; they
never went through this boundary. A deterministic case that genuinely wants the
real runner asks for it out loud with `allowed_live_engine()`.
"""
from .git_isolation import preflight as _git_fixture_preflight

_git_fixture_preflight()

import contextlib
import os


ALLOW = "BATON_V12_ALLOW_LIVE_ENGINE"


class UnintendedLiveEngine(RuntimeError):
    """A deterministic test reached the real container runner."""


@contextlib.contextmanager
def allowed_live_engine():
    """Opt one block into the real runner, out loud and bounded."""
    before = os.environ.get(ALLOW)
    os.environ[ALLOW] = "1"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(ALLOW, None)
        else:
            os.environ[ALLOW] = before


def _install_live_engine_guard():
    from tools import single_worker

    real = single_worker._engine_run
    if getattr(real, "_baton_v12_guarded", False):
        return real

    def guarded(argv, *, seconds=None):
        if os.environ.get(ALLOW) == "1":
            return real(argv, seconds=seconds)
        raise UnintendedLiveEngine(
            "a deterministic test reached the REAL container engine runner "
            "with argv " + repr(list(argv)[:6]) + "; nothing in this tree may "
            "start a container. Inject an engine port into the composition "
            "under test, or wrap the call in tests.allowed_live_engine() if "
            "a real engine is genuinely the subject.")

    guarded._baton_v12_guarded = True
    single_worker._engine_run = guarded
    return guarded


_install_live_engine_guard()



def _install_worker_temp_space():
    """05J: in-process adapter harnesses stand in for a container, and a
    container always has the manager's temp-space delivery. Whenever this
    process imports the adapter, `tests.manager.worker_temp.process_default`
    installs one emulated delivery (LABELLED SIMULATED MOUNTS). The import
    itself is untouched: no search path is added and nothing is imported
    early, so a process that never imports the adapter pays nothing."""
    import importlib.abc
    import sys

    class AfterAdapter(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name != "claude_agent":
                return None
            for finder in sys.meta_path:
                if finder is self or not hasattr(finder, "find_spec"):
                    continue
                spec = finder.find_spec(name, path, target)
                if spec is not None:
                    break
            else:
                return None
            loaded = spec.loader.exec_module

            def exec_module(module):
                loaded(module)
                from tests.manager import worker_temp
                worker_temp.process_default()

            spec.loader.exec_module = exec_module
            return spec

    if not any(type(one).__name__ == "AfterAdapter" for one in sys.meta_path):
        sys.meta_path.insert(0, AfterAdapter())


_install_worker_temp_space()


def _install_fixture_temp_space_floor():
    """05J: every deployment a test composes reserves the setting's floor.
    Its stores live in a throwaway directory on this developer's one disk,
    and many simulated workers each reserving the 20 GiB default (a fixture
    that is not an installed instance, or an installed-layout one that never
    set it) would test this host's free space, not the code under test. The
    command each answers is unchanged. The real resolution (the instance's
    setting, the default, the command) is driven through
    `temp_space_source._baton_05j_original`, and a case that wants a specific
    setting patches `temp_space_source` itself."""
    from baton_v12.worker_manager import temp_space
    from tools import single_worker

    real = single_worker.temp_space_source
    if getattr(real, "_baton_05j_original", None) is not None:
        return

    def floored(job_store):
        _size, command = real(job_store)
        return temp_space.MIN_BYTES, command

    floored._baton_05j_original = real
    single_worker.temp_space_source = floored


_install_fixture_temp_space_floor()
