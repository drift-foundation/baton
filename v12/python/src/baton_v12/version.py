"""The one place this distribution's application version is written. W183883.

OWNER-VERSION-STAMP-20260916.md: *"introduce a version.py or similar file so
that baton --version can show it"*, with the application version as the
authority and the source commit as separate provenance.

07J (owner 2026-12-19): THE VERSION LIVES IN ONE PLACE, the plain text file
`v12/python/VERSION` (`12.<release>.<patch>`). A patch release changes that
file and nothing else. `pyproject.toml` reads it (`version = {file = ...}`),
`tools.build_stamp` embeds it in the stamp a bundle carries, and `stated` prints
the stamp's copy. No version literal is written here.

NOTHING HERE READS ANYTHING. Importing this module opens no file, runs no
command and needs no checkout: `--version` has to answer on a host where the
development tree and the repository tool are both absent.
"""

# What the command calls itself when it says its version. `stack_command.COMMAND`
# is the executable's NAME, which is a longer thing to read in a banner.
PROGRAM = "baton"


def stated(stamp=None):
    """The one-line version banner, with build provenance when there is any.

        baton 12.<release>.<patch> (3c0dd082, dirty)
        baton 12.<release>.<patch> (3c0dd082)
        baton 12.<release>.<patch> (source commit unknown)

    The version is the stamp's `version`: the VERSION file's content, embedded
    when the bundle was built (read live from source). A stamp without one
    says `version unknown` rather than inventing a number.

    THE THIRD FORM IS NOT AN ERROR AND IS NOT A CLEAN TREE. A build made where
    the repository tool could not answer says so; reporting it as clean would
    be inventing the one fact the stamp exists to carry.
    """
    said = str((stamp or {}).get("version") or "version unknown")
    if not stamp or not stamp.get("commit"):
        detail = "source commit unknown"
        if stamp and stamp.get("detail"):
            detail += ": " + str(stamp["detail"])
    else:
        detail = str(stamp["commit"])[:8]
        if stamp.get("dirty") is True:
            detail += ", dirty"
        elif stamp.get("dirty") is None:
            detail += ", cleanliness unknown"
    return "%s %s (%s)" % (PROGRAM, said, detail)
