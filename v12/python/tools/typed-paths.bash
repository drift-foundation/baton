# 06I (owner 2026-12-19): sourced by EVERY recipe of v12/justfile and v12/python/justfile at entry, as
#   . <this file> <the directory the command was typed in>
# Every path the owner typed into the environment -- and PY, python/justfile's override -- is resolved ONCE, here,
# from that directory with realpath (symlinks and `..` resolved physically), and exported as the full path, so no
# later step -- a `cd`, a nested `just`, a tool -- resolves it again or against another directory. `~` is never
# expanded: an unquoted one was your shell's, a quoted one is a directory called `~`.
baton_where="$1"

baton_full() {
	(cd "$baton_where" && realpath -m -- "$1")
}

# An interpreter keeps its own NAME: a virtual environment's bin/python is a link to another environment's
# interpreter, and following it would run without that environment. Its directory is resolved like any path. A
# bare name is a PATH lookup and stays one.
baton_interpreter() {
	case "$1" in
		*/*)
			local name
			name="$(basename -- "$1")"
			if [[ "$name" == . || "$name" == .. ]]; then baton_full "$1"; else printf '%s/%s\n' "$(baton_full "$(dirname -- "$1")")" "$name"; fi ;;
		*) printf '%s\n' "$1" ;;
	esac
}

# Every environment variable a recipe or the tools it runs read as a path.
for baton_name in BATON_V12_VENV BATON_V12_STACK_ROOT BATON_V12_STACK_DISTRO BATON_V12_STACK_TEST_ROOT \
		BATON_V12_TEST_SUMMARY BATON_V12_DISK_ROOT BATON_V12_JOB_STORE BATON_V12_CONTROL_STORE \
		BATON_V12_STAGE_EXECUTION_CONFIG BATON_V12_SINGLE_WORKER_CONFIG BATON_STATUS_HARDENING_EVIDENCE \
		BATON_RELEASE_ROOT BATON_INSTANCE BATON_CREDENTIAL_SOURCES BATON_BROKER_ROOT PROVIDER_CHECKS_CONFIG \
		XDG_STATE_HOME XDG_CONFIG_HOME XDG_CACHE_HOME; do
	if [[ -n "${!baton_name:-}" ]]; then export "$baton_name=$(baton_full "${!baton_name}")"; fi
done
# NOT HERE: BATON_INSTANCES_ROOT. 061 (owner 2026-12-17) rules a relative one -- `~/...` included -- REFUSED as it
# stands, with the `export` to fill in, and `tools.instance_name` walks an absolute one refusing any retired link on
# the way; resolving it here would bypass both. A refusal never resolves it against another directory either.
if [[ -n "${PY:-}" ]]; then export PY="$(baton_interpreter "$PY")"; fi
unset baton_name
