"""Command line interface for LLM."""

import sys

from .lazy import Lazy

argparse, json, shutil = map(Lazy, ("argparse", "json", "shutil"))
lifecycle, service, setup_clients, sync_config = (
    Lazy("frugal_llm_forge." + name) for name in ("lifecycle", "service", "setup_clients", "sync_config")
)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # These commands parse their own arguments and must not pay for the others.
    if argv[:1] == ["brief"]:
        from .brief import main as brief_main

        return brief_main(argv[1:])
    if argv[:1] == ["sync"]:
        sync_config.main(argv[1:])
        return 0
    if argv[:1] == ["proxy"]:
        from .responses_proxy import main as proxy_main

        return proxy_main(argv[1:])
    if argv[:1] == ["mcp"]:
        from .mcp_server import main as mcp_main

        mcp_main(argv[1:])
        return 0
    parser = argparse.ArgumentParser(description="Local LLM agent kit")
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("brief", help="Prepare source evidence before a host turn")
    setup = commands.add_parser("setup", help="Print or merge client configuration")
    setup.add_argument("client", choices=setup_clients.CLIENTS)
    mode = setup.add_mutually_exclusive_group()
    mode.add_argument("--print", action="store_true")
    mode.add_argument("--write", "--apply", action="store_true")
    svc = commands.add_parser("service", help="Manage the macOS LaunchAgent")
    svc.add_argument("action", choices=service.ACTIONS, nargs="?", default="print")
    svc.add_argument("--dry-run", action="store_true")
    svc.add_argument("--print", action="store_true")
    svc.add_argument("--reload", action="store_true")
    commands.add_parser("sync", help="Sync isolated Codex configuration")
    commands.add_parser("status", help="Inspect server health without waking it")
    commands.add_parser("doctor", help="Check backend and Git availability")
    serve = commands.add_parser("serve", help="Manage the local server")
    profiles = commands.add_parser("profiles", help="List or inspect hardware profiles")
    profiles.add_argument("action", choices=["list", "show"], nargs="?", default="list")
    profiles.add_argument("identifier", nargs="?")
    serve.add_argument("--profile")
    serve.add_argument("action", choices=["start", "status", "stop"], nargs="?", default="start")
    commands.add_parser("proxy", help="Run the Responses API proxy")
    commands.add_parser("mcp", help="Run the stdio MCP server")
    args = parser.parse_args(argv)
    if args.command == "profiles":
        from .profiles import list_profiles, load_profile
        if args.action == "list" and not args.identifier:
            print("\n".join(list_profiles()))
        elif args.action == "show" and args.identifier:
            try:
                print(json.dumps(load_profile(args.identifier), indent=2))
            except (ValueError, OSError) as exc:
                parser.error(str(exc))
        else:
            parser.error("Use profiles list or profiles show <id>")
        return 0
    if args.command == "serve" and args.profile:
        import os
        os.environ["FRUGAL_LLM_PROFILE"] = args.profile
    if args.command in ("serve", "doctor", "status", "service"):
        try:
            backend = lifecycle.BACKEND
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    if args.command == "setup":
        try:
            setup_clients.setup(args.client, args.write)
        except (ValueError, TypeError, OSError) as exc:
            parser.error(str(exc))
        return 0
    if args.command == "service":
        return service.service("print" if args.print else args.action, args.dry_run, args.reload)
    if args.command == "doctor":
        tools = {backend.name: backend.doctor_check() if lifecycle.MANAGED else "external", "git": shutil.which("git")}
        print(json.dumps(tools))
        return int(not all(tools.values()))
    if args.command == "serve" and args.action == "stop":
        print(json.dumps({"stopped": lifecycle.stop_server()}))
        return 0
    start = args.command == "serve" and args.action == "start"
    try:
        health = lifecycle.ensure_running() if start else lifecycle.get_health()
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    result = {"idle_stop_sec": lifecycle.IDLE_STOP_SEC, "status": "sleeping"}
    if health:
        result.update(
            status="ready" if start else "running",
            pid=health.get("pid"),
            resident_gb=health.get("resident_gb"),
        )
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
