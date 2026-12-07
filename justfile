# Keep existing operator commands available from the repository root.
set working-directory := "v11"
import 'v11/justfile'

# Select an installed, timestamped v12 instance as current.
[positional-arguments]
promote timestamp:
    just --justfile "{{justfile_directory()}}/v12/justfile" promote "$1"
