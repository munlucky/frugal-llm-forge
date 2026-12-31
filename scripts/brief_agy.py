"""Measure AGY readiness alongside a local brief. Only --send submits a turn."""

import argparse
import json
import subprocess
import sys
import time


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agy", default="agy", help="Path to the Antigravity CLI")
    parser.add_argument("--send", action="store_true", help="Send question and excerpts to AGY once")
    parser.add_argument("-q", "--question", required=True)
    parser.add_argument("--symbol")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)
    cmd = ["neutrino2-kit", "brief", f"--question={args.question}"]
    if args.symbol is not None:
        cmd.append(f"--symbol={args.symbol}")
    cmd.extend(["--", *args.paths])
    client = [args.agy, "--no-server", "--input-format", "stream-json", "--output-format", "stream-json"]
    start = time.monotonic()
    with subprocess.Popen(
        client, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8"
    ) as agy:
        try:
            local = subprocess.run(
                cmd, check=False, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=60
            )
            if local.returncode:
                print(local.stdout or local.stderr, file=sys.stderr)
                return local.returncode
            brief = json.loads(local.stdout)
            if brief["gaps"] or not brief["evidence"] or brief["question"] != args.question:
                raise ValueError("Incomplete local evidence")
            # No message, not even a blank prompt, on the readiness-only path.
            if not args.send:
                print(local.stdout, end="")
                payload = ""
            else:
                turn = {"event": "user", "message": {"content": local.stdout}}
                payload = json.dumps(turn) + "\n"
            output, _ = agy.communicate(payload, timeout=120)
        finally:
            if agy.poll() is None:
                agy.kill()
                agy.wait()
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    if agy.returncode or not events or events[0].get("event") != "init":
        raise ValueError("AGY initialization or execution failed")
    if not args.send:
        if len(events) != 1:
            raise ValueError("Unexpected AGY event during readiness check")
        print(
            f"AGY initialized and closed without a turn in {time.monotonic() - start:.3f}s", file=sys.stderr
        )
        return 0
    results = [event["result"] for event in events if event.get("event") == "result"]
    if len(results) != 1:
        raise ValueError("Expected one AGY result")
    result = results[0]
    if (
        result.get("status") != "SUCCESS"
        or result.get("denied_actions")
        or not (result.get("response") or "").strip()
    ):
        raise ValueError(result.get("error") or "AGY did not complete the request")
    print(result["response"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
