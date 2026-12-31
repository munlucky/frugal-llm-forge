"""Command line interface for Neutrino-2."""

import argparse
import json
import shutil
import sys

from . import lifecycle, service, setup_clients, sync_config


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description="Local Neutrino-2 agent kit")
    commands = parser.add_subparsers(required=True, dest="command")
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
    if argv[:1] == ["sync"]:
        sync_config.main(argv[1:])
        return 0
    commands.add_parser("status", help="Inspect server health without waking it")
    commands.add_parser("doctor", help="Check Fermion and Git availability")
    serve = commands.add_parser("serve", help="Manage the local server")
    serve.add_argument("action", choices=["start", "status", "stop"], nargs="?", default="start")
    commands.add_parser("proxy", help="Run the Responses API proxy")
    commands.add_parser("mcp", help="Run the stdio MCP server")
    if argv[:1] == ["proxy"]:
        from .responses_proxy import main as proxy_main

        return proxy_main(argv[1:])
    if argv[:1] == ["mcp"]:
        from .mcp_server import main as mcp_main

        mcp_main(argv[1:])
        return 0
    args = parser.parse_args(argv)
    if args.command == "setup":
        try:
            setup_clients.setup(args.client, args.write)
        except (ValueError, TypeError, OSError) as exc:
            parser.error(str(exc))
        return 0
    if args.command == "service":
        return service.service("print" if args.print else args.action, args.dry_run, args.reload)
    if args.command == "doctor":
        tools = {"fermion": shutil.which(lifecycle.FERMION_BIN), "git": shutil.which("git")}
        print(json.dumps(tools))
        return int(not all(tools.values()))
    if args.command == "serve" and args.action == "stop":
        print(json.dumps({"stopped": lifecycle.stop_server()}))
        return 0
    start = args.command == "serve" and args.action == "start"
    try:
        health = lifecycle.ensure_running() if start else lifecycle.get_health()
    except (OSError, RuntimeError) as exc:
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
