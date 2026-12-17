"""Codex adapter for declared fresh implementation and review roles.

Arguments/version are grounded in retained inventory. Instruction and home
preparation use the shared provider policy. Completed invocation evidence is
grounded in a retained turn; actual contributors remain unknown. Native image
and live-provider qualification remain separate from this source capability.
"""
import json
import re

from claude_agent import ClaudeAgent, TaskRefusal, UNCLASSIFIED, MAX_PROVIDER_RECORD

from provider_policy.codex import CLI_BUILD, SUPPORTED_BUILDS
EXEC_COMMANDS = frozenset(("resume", "fork", "review", "help"))
ARGUMENTS = ("exec", "--dangerously-bypass-approvals-and-sandbox",
             "--ignore-user-config", "--ignore-rules", "--json")
SELECTED = object()


from provider_policy.codex import completed_turn, stream_outcome


def prompt_operand(prompt):
    """Refuse an operand the evidenced exec CLI could treat as a command."""
    if (type(prompt) is not str or not prompt.strip() or prompt.startswith("-")
            or prompt in EXEC_COMMANDS or "\0" in prompt):
        raise TaskRefusal("Codex requires a nonempty prompt operand, not an option or subcommand")
    return prompt


class CodexAgent(ClaudeAgent):
    provider_program = "codex"
    provider_arguments = ARGUMENTS
    # No filename is inferred from another build or from the host account.
    provider_home_state = None
    provider_credential = None

    def _provider_selection(self):
        seen = getattr(self, "_seen", None) or {}
        if (seen.get("schema") != "baton.worker-launch/6"
                or seen.get("provider_context") is not None):
            raise TaskRefusal("Codex requires a fresh provider-selected launch")
        selected = super()._provider_selection()
        # Host and worker consume the same bound context-label role list.
        import provider_policy
        try:
            provider_policy.validate_execution(selected["contract"]["adapter"], seen.get("role"), seen.get("provider_context"))
        except (ValueError, KeyError, TypeError) as failure:
            raise TaskRefusal("Codex requires its declared fresh execution role") from failure
        if selected["contract"]["selection"]["cli_build"] not in SUPPORTED_BUILDS:
            raise TaskRefusal("Codex requires its selected exact CLI build")
        return selected

    def provider_argv(self, prompt, *, model=None, service_tier=SELECTED, reasoning_level=SELECTED):
        prompt = prompt_operand(prompt)
        # A worker that has seen its launch takes the tier (and 05Q, the
        # reasoning level) from the validated selection and nowhere else. A
        # detached caller (the qualification launcher) names them explicitly;
        # None there means none.
        launched = model is None or getattr(self, "_seen", None) is not None
        if service_tier is not SELECTED and launched:
            raise TaskRefusal("Codex takes its service tier from the selection, not from an operand")
        if reasoning_level is not SELECTED and launched:
            raise TaskRefusal("Codex takes its reasoning level from the selection, not from an operand")
        if launched:
            # The shared runner first asks for argv without its model
            # argument. Resolve the same validated selection, never a default.
            chosen = self._provider_selection()["contract"]["selection"]
            model = chosen["requested_model"] if model is None else model
            service_tier = chosen.get("service_tier")
            reasoning_level = chosen.get("reasoning_level")
        else:
            service_tier = None if service_tier is SELECTED else service_tier
            reasoning_level = None if reasoning_level is SELECTED else reasoning_level
        if (type(model) is not str or not model or len(model) > 256
                or model.startswith("-") or any(ord(char) < 32 for char in model)):
            raise TaskRefusal("Codex requires an explicit bounded model selector")
        import provider_policy
        try:
            extra = provider_policy.service_tier_arguments(self.provider_program, chosen["cli_build"] if launched else CLI_BUILD, service_tier)
        except ValueError as failure:
            raise TaskRefusal("Codex has no realization for the selected service tier") from failure
        try:
            level = provider_policy.reasoning_level_arguments(self.provider_program, reasoning_level)
        except ValueError as failure:
            raise TaskRefusal("Codex has no realization for the selected reasoning level") from failure
        return [self.provider_program, *self.provider_arguments, "--model", model, *level, *extra, prompt]

    def invoke_provider(self, *, prompt, room, seen=None, outcomes=None):
        # R1 applies before even preparing a home, not just at argv creation.
        prompt_operand(prompt)
        return super().invoke_provider(prompt=prompt, room=room, seen=seen, outcomes=outcomes)

    def provider_terminal(self, status, record, *, partial):
        # ok permits verification/publication only. It is not a task verdict;
        # the independent reviewer judges the exact candidate and evidence.
        observed = getattr(self, "_turn_observation", None)
        if observed is None:
            observed = stream_outcome(record, partial=partial)
        if type(status) is int and status == 0 and observed == "complete":
            return {"ok": True, "status": 0, "failure_reason": None, "why": None}
        return {"ok": False, "status": status, "failure_reason": UNCLASSIFIED,
                "why": "Codex reported a model reroute" if observed == "rerouted" else
                    "Codex invocation observation is incomplete or records an execution fault"}

    def decode_provider_version(self, raw):
        try:
            match = re.fullmatch(r"codex-cli ([0-9]+\.[0-9]+\.[0-9]+)\n?", raw.decode("utf-8"))
            return match.group(1) if match else None
        except UnicodeError:
            return None

    def provider_version(self, environment, candidate):
        build = super().provider_version(environment, candidate)
        if build not in SUPPORTED_BUILDS or (getattr(self, "_seen", None) and build != self._provider_selection()["contract"]["selection"]["cli_build"]):
            raise TaskRefusal("Codex version probe did not establish the selected exact build")
        return build

    def provider_session_root(self, home):
        raise TaskRefusal("Codex session layout is not evidenced")
