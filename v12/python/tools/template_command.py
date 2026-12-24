"""084A1 (DESIGN SCH-1c): `template add|check|list|show` -- a team's templates are files.

`check FILE` runs the one validator (`templates.check_file`) and installs nothing. `add FILE` checks the file the same way and installs its exact
bytes, immutable, as `<instance>/config/templates/NAME-N.json`: no image, worker or restart is needed. 084B2b: `check
--instance` and `add` also ask, before any effect, whether the instance's pool can run every stage
(`creation_ports.refuse_infeasible`, 084T's one feasibility function), refusing with the fixes as data. `list` and
`show` read the six built-ins and, with `--instance`, the installed ones. Every refusal says its fix in prose and
carries the command as data (`command_errors.exit_lines`).
"""
import argparse
import os
import sys

from baton_v12 import exits
from tools import command_errors

PROG = "baton-v12-stack template"
VERBS = {
    "add": "Check a template file and install it in an instance, unchanged and immutable.",
    "check": "Check a template file by every rule; installs nothing.",
    "list": "List the built-in templates and, with --instance, the installed ones.",
    "show": "Print one template's file exactly as installed or shipped.",
}


def parser():
    held = command_errors.ArgumentParser(
        prog=PROG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Job templates are JSON files (baton.v12.job-template/1). A team keeps its own in its repository "
                    "and installs each with `template add FILE --instance I`; the six built-ins ship with the "
                    "release. Put the verb first, then --help.")
    verbs = held.add_subparsers(dest="verb", required=True, metavar="VERB")
    for verb, purpose in VERBS.items():
        one = verbs.add_parser(verb, help=purpose, description=purpose)
        if verb in ("add", "check"):
            one.add_argument("file", metavar="FILE", help="the template file (JSON, at most 64 KiB)")
        if verb == "show":
            one.add_argument("template", metavar="NAME/N", help="the template, e.g. implementation-review/4")
        # 09K (owner 2026-12-23): every verb reads one instance -- installed, this command's own (the dispatcher
        # hands it over, `command_errors.own_instance`); a release's command names it or is refused.
        one.add_argument("--instance", required=True, metavar="I",
                         help="the instance's instance.json (default: this command's own instance)" + (
                             "" if verb == "add" else "; names it in the install command printed" if verb == "check"
                             else "; adds the templates installed there"))
    return held


def _shown(selector):
    from tools import stack_command
    return stack_command.typed(selector)


def _instance(selector):
    """(the instance, its installed templates) for `selector`."""
    from baton_v12.job_manager import templates
    from tools import pool_apply
    instance = pool_apply.Instance(selector)
    return instance, templates.installed_templates(instance.destination)


def _payload(path, again):
    from baton_v12.job_manager import templates
    try:
        with open(path, "rb") as reading:
            return reading.read(templates.MAX_FILE_BYTES + 1)
    except OSError as failure:
        refusal = command_errors.CommandRefusal(
            "cannot read the template file " + path + " (" + (failure.strerror or type(failure).__name__) + "). "
            "Name a readable file. Nothing was changed.")
        raise exits.attach(refusal, [exits.exit("again", command_errors.installed_argv(again),
                                                "rerun with a readable template file", ["<file>"])])


def _checked(place, payload, selector):
    """`payload`, the bytes read from `place`, checked; a refusal carries the command that rechecks it."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import templates
    tail = ["--instance", _shown(selector)] if selector else []
    try:
        return templates.check_file(templates.file_of_bytes(payload))
    except ContractRefusal as refusal:
        exits.attach(refusal, [exits.exit("check", command_errors.installed_argv(["template", "check", place, *tail]),
                                          "check the file again once it is edited as said")])
        raise


def _runnable(held, instance, again, effect):
    """Refuse before any effect when `instance` (`pool_apply.Instance`) cannot run every stage of the checked file
    `held` (`creation_ports.refuse_infeasible`, over the pool its own configuration freezes); the refusal carries its
    fixes and `again`, the same command."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import stage_roles
    from tools import creation_ports
    try:
        creation_ports.refuse_infeasible(creation_ports.instance_pool(instance.destination),
                                         stage_roles.file_stages(held), held["template"], _shown(instance.selector),
                                         effect=effect)
    except (creation_ports.BindingRefusal, ContractRefusal) as refusal:
        failure = command_errors.CommandRefusal(str(refusal))
        exits.attach(failure, [*exits.exits_of(refusal), again])
        raise failure from None


def _stages(held):
    """One line per stage: its id, name, role, kind, any tier and provider, and any approval after it."""
    width = max(len(one["id"]) for one in held["stages"])
    return ["  " + str(index) + ". " + one["id"].ljust(width) + "  " + repr(one["name"]) + "  role " + one["role"]
            + ", " + one["kind"] + (", tier " + str(one["tier"]) if "tier" in one else "")
            + (", provider " + one["provider"] if "provider" in one else "")
            + (", then owner approval" if "approval" in one else "")
            for index, one in enumerate(held["stages"], 1)]


def cmd_check(args, stream):
    from baton_v12.job_manager import templates
    # A SELECTOR THAT NAMES NO INSTANCE is refused, never echoed as valid.
    instance = _instance(args.instance)[0] if args.instance else None
    place = os.path.abspath(args.file)
    tail = ["--instance", _shown(args.instance)] if args.instance else []
    held = _checked(place, _payload(place, ["template", "check", "<file>", *tail]), args.instance)
    if instance is not None:
        _runnable(held, instance, exits.exit("check", command_errors.installed_argv(["template", "check", place, *tail]),
                                             "check the file again once the pool can run it"),
                  "the file is valid and nothing was installed")
    print(os.path.abspath(args.file) + ": " + held["template"] + " is valid (" + held["digest"] + ")", file=stream)
    for line in _stages(held):
        print(line, file=stream)
    # A built-in's name is never installed (`templates.installable`), so a checked copy of one names no install.
    if not templates.reserved_name(held["name"]):
        print("Install it: " + command_errors.shown(["template", "add", place, "--instance",
                                                     _shown(args.instance) if args.instance else "<instance.json>"]),
              file=stream)
    return 0


def cmd_add(args, stream):
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import templates
    selector = args.instance
    instance, installed = _instance(selector)
    place = os.path.abspath(args.file)
    # READ ONCE: the bytes checked are the bytes installed.
    payload = _payload(place, ["template", "add", "<file>", "--instance", _shown(selector)])
    held = _checked(place, payload, selector)
    again = exits.exit("add", command_errors.installed_argv(["template", "add", place, "--instance", _shown(selector)]),
                       "add the file again once it is edited as said")
    try:
        same = templates.installable(held, installed)
    except ContractRefusal as refusal:
        exits.attach(refusal, [again])
        raise
    # Asked of the same bytes too, so an installed template a later pool or tier-map change stranded is reported
    # here rather than called unchanged.
    _runnable(held, instance, again, "nothing was installed")
    target = instance.config / "templates" / templates.file_name(held["template"])
    if same:
        print(held["template"] + " (" + held["digest"] + ") is already installed at " + str(target)
              + " with these bytes; unchanged", file=stream)
        return 0
    from tools import request_file
    if not request_file.publish_new(target, payload, mode=0o444, directory_mode=0o700, prefix=".template-"):
        refusal = command_errors.CommandRefusal(
            str(target) + " appeared while this file was being installed; it was left exactly as it was. Rerun "
            "this command: the same bytes are then unchanged, other bytes are refused naming the next version.")
        raise exits.attach(refusal, [again])
    print("installed " + held["template"] + " (" + held["digest"] + ") at " + str(target), file=stream)
    for line in _stages(held):
        print(line, file=stream)
    return 0


def listed(installed):
    """THE TEMPLATES `template list` NAMES: (NAME/N, origin, the checked template) of each built-in, then of each
    template INSTALLED in the instance (`templates.installed_templates`; 09J: `job load --template` takes one)."""
    from baton_v12.job_manager import templates
    return ([(name, "built-in", held) for name, held in sorted(templates.BUILTINS.items())]
            + [(name, "installed", held) for name, held in sorted(installed.items())])


def cmd_list(args, stream):
    rows = listed(_instance(args.instance)[1] if args.instance else {})
    for name, origin, held in rows:
        print(name + "  " + origin + "  " + held["digest"] + "  " + " -> ".join(
            one["id"] + " (" + one["role"] + ", " + one["kind"] + ")" for one in held["stages"]), file=stream)
    if not args.instance:
        print("Templates installed in an instance: " + command_errors.shown(["template", "list", "--instance",
                                                                             "<instance.json>"]), file=stream)
    return 0


def cmd_show(args, stream):
    from baton_v12.job_manager import templates
    name = templates.short_name(args.template)
    if name in templates.BUILTINS:
        payload = templates.builtin_bytes(name)
    else:
        installed = _instance(args.instance)[1] if args.instance else {}
        if name not in installed:
            refusal = command_errors.CommandRefusal(
                repr(args.template) + " is not a built-in template" + (" or one installed in this instance"
                                                                      if args.instance else
                                                                      "; name --instance for installed ones")
                + ". List them, then show one by its NAME/N.")
            raise exits.attach(refusal, [exits.exit("list", command_errors.installed_argv(
                ["template", "list", "--instance", _shown(args.instance) if args.instance else "<instance.json>"]),
                "list the templates", None if args.instance else ["<instance.json>"])])
        with open(installed[name]["path"], "rb") as reading:
            payload = reading.read(templates.MAX_FILE_BYTES + 1)
    stream.write(payload.decode("utf-8"))
    return 0


def main(argv=None, *, stream=None):
    stream = stream or sys.stdout
    args = parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    return {"add": cmd_add, "check": cmd_check, "list": cmd_list, "show": cmd_show}[args.verb](args, stream)


if __name__ == "__main__":
    sys.exit(command_errors.run(main, sys.argv[1:]))
