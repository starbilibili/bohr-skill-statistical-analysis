"""Log a trusted read-only command. This is not a sandbox."""

from common import *


def main(a):
    cmd = a.command[1:] if a.command[0] == "--" else a.command
    for attempt in range(a.retries + 1):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=a.timeout, cwd=a.work)
        except subprocess.TimeoutExpired as e:
            r = subprocess.CompletedProcess(cmd, 124, e.stdout or b"", e.stderr or b"")
        if not r.returncode:
            break
    base = a.work / "logs" / str(time.time_ns())
    for k in ("stdout", "stderr"):
        write(base.with_suffix("." + k), getattr(r, k))
    return dict(
        command=cmd,
        log=str(base),
        attempts=attempt + 1,
        stdout_sha256=digest(r.stdout),
        stderr_sha256=digest(r.stderr),
        blocking_issues=[r.returncode] if r.returncode else [],
    )


if __name__ == "__main__":
    p = parser()
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument("--retries", type=int, default=1)
    p.add_argument("command", nargs=argparse.REMAINDER)
    cli("tool_runner", p, main)
