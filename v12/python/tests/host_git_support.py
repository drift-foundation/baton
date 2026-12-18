"""07C: the tests' real Git runners. A `host_git.Command` runs only through
host_git (it carries its own pins, environment and directory); any other argv
-- a test's own fixture command, or a not-yet-routed module's -- runs as before.
"""
import subprocess

from baton_v12 import host_git


def spawn(argv, **options):
    if isinstance(argv, host_git.Command):
        for one in ("env", "cwd"):
            options.pop(one, None)
        return host_git.run(argv, **options)
    return subprocess.run(list(argv), **options)


def words(argv):
    """The words of a host_git Command (read-only), or of a raw argv."""
    return argv.argv if isinstance(argv, host_git.Command) else tuple(argv)
