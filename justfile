# Keep existing operator commands available from the repository root.
set working-directory := "v11"
import 'v11/justfile'

# Retired (061, owner 2026-12-15): v12 instances are named by project; the refusal names the commands.
[positional-arguments]
promote *ARGS:
    cd {{quote(invocation_directory())}} && just --justfile {{quote(justfile_directory() / "v12" / "justfile")}} promote "$@"
