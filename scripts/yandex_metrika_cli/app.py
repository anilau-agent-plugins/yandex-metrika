"""Public JSON CLI."""

import argparse
import sys
from pathlib import Path

from . import __version__
from .api import MetrikaApi
from .artifacts import ArtifactStore
from .audit import baseline
from .auth import AuthService
from .context import create_context, suggest_goal_roles
from .contracts import validate
from .goal_changes import create_goal_plan
from .goal_updates import update_goal_plan
from .errors import AdvisorError, EXIT_OK, EXIT_USAGE
from .output import emit, envelope
from .mutation_apply import apply_plan, reconcile_receipt
from .mutation_contracts import CAPABILITIES, live_compatibility_status
from .mutation_plans import mutation_history, read_mutation_artifact
from .reports import compare_reports, create_report
from .runtime import detect, install_guide
from .site import inspect_local, inspect_public
from .transport import GetOnlyTransport


class Parser(argparse.ArgumentParser):
    def error(self, message): raise AdvisorError("CLI_USAGE", message, EXIT_USAGE)


def add_json(parser): parser.add_argument("--json", action="store_true")


def parser():
    root = Parser(prog="yandex-metrika", description="Yandex Metrica Advisor 1.0 read-only runtime")
    groups = root.add_subparsers(dest="group", required=True, parser_class=Parser)
    version = groups.add_parser("version"); add_json(version)
    runtime = groups.add_parser("runtime"); runtime_sub = runtime.add_subparsers(dest="command", required=True, parser_class=Parser)
    for name in ("detect", "install-guide"): add_json(runtime_sub.add_parser(name))
    doctor = groups.add_parser("doctor"); add_json(doctor)
    auth = groups.add_parser("auth"); auth_sub = auth.add_subparsers(dest="command", required=True, parser_class=Parser)
    preview = auth_sub.add_parser("consent-preview"); preview.add_argument("--organization", action="store_true"); add_json(preview)
    guide = auth_sub.add_parser("guide"); guide.add_argument("--client-id"); guide.add_argument("--organization", action="store_true"); add_json(guide)
    setup = auth_sub.add_parser("setup"); setup.add_argument("--profile", required=True); setup.add_argument("--client-id", required=True); setup.add_argument("--organization", action="store_true"); setup.add_argument("--interactive", action="store_true"); add_json(setup)
    profiles = auth_sub.add_parser("profiles"); profiles_sub = profiles.add_subparsers(dest="profiles_command", required=True, parser_class=Parser); add_json(profiles_sub.add_parser("list"))
    for name in ("status", "doctor"):
        item = auth_sub.add_parser(name); item.add_argument("--profile"); add_json(item)
    use = auth_sub.add_parser("use"); use.add_argument("--profile", required=True); add_json(use)
    revoke = auth_sub.add_parser("revoke"); revoke.add_argument("--profile", required=True); revoke.add_argument("--confirm-profile", required=True); add_json(revoke)
    forget = auth_sub.add_parser("forget-local"); forget.add_argument("--profile", required=True); forget.add_argument("--confirm-profile", required=True); add_json(forget)
    resources = groups.add_parser("resources"); resource_sub = resources.add_subparsers(dest="command", required=True, parser_class=Parser)
    counters = resource_sub.add_parser("counters"); counters.add_argument("--profile"); add_json(counters)
    for name in ("goals", "settings"):
        item = resource_sub.add_parser(name); item.add_argument("--profile"); item.add_argument("--counter", required=True); add_json(item)
    site = groups.add_parser("site"); site_sub = site.add_subparsers(dest="command", required=True, parser_class=Parser); inspect = site_sub.add_parser("inspect")
    source = inspect.add_mutually_exclusive_group(required=True); source.add_argument("--project-root", type=Path); source.add_argument("--url"); inspect.add_argument("--counter"); add_json(inspect)
    context = groups.add_parser("context"); context_sub = context.add_subparsers(dest="command", required=True, parser_class=Parser)
    create = context_sub.add_parser("create"); create.add_argument("--project-root", type=Path, required=True); create.add_argument("--input", type=Path, required=True); create.add_argument("--profile", required=True); create.add_argument("--counter", required=True); create.add_argument("--site-url"); add_json(create)
    goals = context_sub.add_parser("goals"); goals_sub = goals.add_subparsers(dest="goals_command", required=True, parser_class=Parser)
    suggest = goals_sub.add_parser("suggest"); suggest.add_argument("--profile", required=True); suggest.add_argument("--counter", required=True); add_json(suggest)
    show = context_sub.add_parser("show"); show.add_argument("--input", type=Path, required=True); add_json(show)
    audit = groups.add_parser("audit"); audit_sub = audit.add_subparsers(dest="command", required=True, parser_class=Parser)
    run = audit_sub.add_parser("baseline"); run.add_argument("--project-root", type=Path, required=True); run.add_argument("--profile", required=True); run.add_argument("--counter", required=True); run.add_argument("--context", type=Path); add_json(run)
    show = audit_sub.add_parser("show"); show.add_argument("--input", type=Path, required=True); add_json(show)
    report = groups.add_parser("report"); report_sub = report.add_subparsers(dest="command", required=True, parser_class=Parser)
    create = report_sub.add_parser("create"); create.add_argument("--project-root", type=Path, required=True); create.add_argument("--profile", required=True); create.add_argument("--counter", required=True); create.add_argument("--context", type=Path, required=True); create.add_argument("--baseline", type=Path); create.add_argument("--date1"); create.add_argument("--date2"); add_json(create)
    show = report_sub.add_parser("show"); show.add_argument("--input", type=Path, required=True); add_json(show)
    compare = report_sub.add_parser("compare"); compare.add_argument("--first", type=Path, required=True); compare.add_argument("--second", type=Path, required=True); add_json(compare)
    history = report_sub.add_parser("history"); history.add_argument("--project-root", type=Path, required=True); add_json(history)
    contracts = groups.add_parser("contracts"); contracts_sub = contracts.add_subparsers(dest="command", required=True, parser_class=Parser)
    check = contracts_sub.add_parser("validate"); check.add_argument("--schema", required=True); check.add_argument("--input", type=Path, required=True); add_json(check)
    capabilities = groups.add_parser("capabilities"); capabilities_sub = capabilities.add_subparsers(dest="command", required=True, parser_class=Parser); add_json(capabilities_sub.add_parser("status"))
    changes = groups.add_parser("changes"); changes_sub = changes.add_subparsers(dest="command", required=True, parser_class=Parser)
    history = changes_sub.add_parser("history"); history.add_argument("--project-root", type=Path, required=True); add_json(history)
    plan = changes_sub.add_parser("plan"); plan_sub = plan.add_subparsers(dest="plan_command", required=True, parser_class=Parser)
    show_plan = plan_sub.add_parser("show"); show_plan.add_argument("--input", type=Path, required=True); add_json(show_plan)
    goals = changes_sub.add_parser("goals"); goals_sub = goals.add_subparsers(dest="goals_command", required=True, parser_class=Parser)
    create_plan = goals_sub.add_parser("create-plan"); create_plan.add_argument("--project-root", type=Path, required=True); create_plan.add_argument("--profile", required=True); create_plan.add_argument("--counter", required=True); create_plan.add_argument("--input", type=Path, required=True); add_json(create_plan)
    update_plan = goals_sub.add_parser("update-plan"); update_plan.add_argument("--project-root", type=Path, required=True); update_plan.add_argument("--profile", required=True); update_plan.add_argument("--counter", required=True); update_plan.add_argument("--goal", required=True); update_plan.add_argument("--input", type=Path, required=True); update_plan.add_argument("--context", type=Path, required=True); add_json(update_plan)
    receipt = changes_sub.add_parser("receipt"); receipt_sub = receipt.add_subparsers(dest="receipt_command", required=True, parser_class=Parser)
    show_receipt = receipt_sub.add_parser("show"); show_receipt.add_argument("--input", type=Path, required=True); add_json(show_receipt)
    apply = changes_sub.add_parser("apply"); apply.add_argument("--project-root", type=Path, required=True); apply.add_argument("--plan", type=Path, required=True); apply.add_argument("--confirm", required=True); apply.add_argument("--context", type=Path); add_json(apply)
    reconcile = changes_sub.add_parser("reconcile"); reconcile.add_argument("--project-root", type=Path, required=True); reconcile.add_argument("--receipt", type=Path, required=True); add_json(reconcile)
    return root


def execute(args):
    if args.group == "version": return "version", "ready", {"version": __version__}
    if args.group == "runtime": return f"runtime {args.command}", "ready", detect() if args.command == "detect" else install_guide()
    if args.group == "doctor":
        result = detect(); result["readOnlyPolicy"] = {"allowedMethods": ["GET"], "mutationsAvailable": False}; result["protectedGoalMutationStage"] = {"maturity": "release-candidate", "operations": sorted(CAPABILITIES), "liveCompatibility": live_compatibility_status()}; return "doctor", "ready" if result["python"]["supported"] else "blocked", result
    if args.group == "capabilities":
        result = {"stage": 8, "maturity": "release-candidate", "operations": [{"operation": item.operation, "method": item.method, "singleAttempt": True} for item in CAPABILITIES.values()], "deletes": False, "bulk": False, "liveCompatibility": live_compatibility_status()}
        return "capabilities status", "ready", result
    if args.group == "contracts": return "contracts validate", "ready", validate(args.schema, args.input)
    if args.group == "site": return "site inspect", "ready", inspect_local(args.project_root, args.counter) if args.project_root else inspect_public(args.url, args.counter)
    if args.group == "context" and args.command == "show": return "context show", "ready", ArtifactStore.read(args.input, "project-profile")
    if args.group == "audit" and args.command == "show":
        result = ArtifactStore.read(args.input, "baseline-snapshot"); return "audit show", result.get("completeness", "ready"), result
    if args.group == "report" and args.command != "create":
        if args.command == "show": result = ArtifactStore.read(args.input, "business-report")
        elif args.command == "compare": result = compare_reports(args.first, args.second)
        else: result = ArtifactStore(args.project_root).history("business-report")
        return f"report {args.command}", "ready", result
    if args.group == "changes" and args.command in {"history", "plan", "receipt"}:
        if args.command == "history": result = mutation_history(args.project_root)
        elif args.command == "plan": result = read_mutation_artifact(args.input, "mutation-plan")
        else: result = read_mutation_artifact(args.input, "mutation-receipt")
        return f"changes {args.command}", "ready", result
    auth = AuthService(); transport = auth.transport; api = MetrikaApi(auth, transport)
    if args.group == "auth":
        if args.command == "consent-preview": result = auth.consent_preview(args.organization)
        elif args.command == "guide": result = auth.guide(args.client_id, args.organization)
        elif args.command == "setup": result = auth.setup(args.profile, args.client_id, args.organization, args.interactive)
        elif args.command == "profiles": result = auth.profiles()
        elif args.command == "status": result = auth.status(args.profile)
        elif args.command == "use": result = auth.use(args.profile)
        elif args.command == "doctor": result = auth.doctor(args.profile)
        elif args.command == "revoke":
            if args.confirm_profile != args.profile: raise AdvisorError("CONFIRMATION_MISMATCH", "Exact profile confirmation is required.")
            result = auth.revoke(args.profile)
        else: result = auth.forget(args.profile, args.confirm_profile)
        return f"auth {args.command}", "ready", result
    if args.group == "resources":
        result = api.counters(args.profile) if args.command == "counters" else getattr(api, args.command)(args.counter, args.profile)
        profile, _ = auth.resolve(args.profile); return f"resources {args.command}", "ready", {"selectedProfile": auth.public(profile), "selectedCounter": getattr(args, "counter", None), "providerData": result}
    if args.group == "context":
        if args.command == "create": result = create_context(args.project_root, args.input, counter=args.counter, profile=args.profile, site_url=args.site_url)
        elif args.command == "goals":
            profile, _ = auth.resolve(args.profile)
            result = {"selectedProfile": auth.public(profile), "selectedCounter": args.counter,
                      **suggest_goal_roles(api.goals(args.counter, args.profile))}
        return f"context {args.command}", "ready", result
    if args.group == "audit":
        result = baseline(api, args.project_root, profile=args.profile, counter=args.counter, context_artifact=args.context)
        return f"audit {args.command}", result.get("artifact", result).get("completeness", "ready"), result
    if args.group == "report":
        result = create_report(api, args.project_root, profile=args.profile, counter=args.counter, context_artifact=args.context, baseline_artifact=args.baseline, date1=args.date1, date2=args.date2)
        return f"report {args.command}", "ready", result
    if args.group == "changes":
        if args.command == "apply": result = apply_plan(api, auth, args.project_root, plan_path=args.plan, confirmation=args.confirm, context_path=args.context)
        elif args.command == "reconcile": result = reconcile_receipt(api, auth, args.project_root, receipt_path=args.receipt)
        elif args.goals_command == "create-plan": result = create_goal_plan(api, auth, args.project_root, profile_id=args.profile, counter=args.counter, spec_path=args.input)
        else: result = update_goal_plan(api, auth, args.project_root, profile_id=args.profile, counter=args.counter, goal=args.goal, spec_path=args.input, context_path=args.context)
        return f"changes {args.command}", "ready", result
    raise AdvisorError("CLI_USAGE", "Unsupported command.", EXIT_USAGE)


def main(argv=None):
    try:
        args = parser().parse_args(argv); operation, status, data = execute(args); emit(envelope(operation, status, data)); return EXIT_OK
    except AdvisorError as error:
        emit(envelope("failed", "error", error=error)); return error.exit_code
    except KeyboardInterrupt:
        error = AdvisorError("INTERRUPTED", "Operation was interrupted."); emit(envelope("failed", "error", error=error)); return error.exit_code


if __name__ == "__main__": sys.exit(main())
