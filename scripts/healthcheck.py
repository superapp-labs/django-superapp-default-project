"""Container health checks with the standard library only (the runtime image has no curl or procps).

python scripts/healthcheck.py web      healthy when the app answers /readyz on :8080 with anything but 503
python scripts/healthcheck.py worker   alive when a Celery worker process runs in this container

With the health app, /readyz runs the critical checks (database, schema, cache, task broker) and answers 503 when one
fails, so `docker ps` shows web as unhealthy while it can't do its work. Without it /readyz is a 404, and any HTTP
answer counts as alive, as before.
"""

import sys
import urllib.error
import urllib.request
from pathlib import Path


def web():
    try:
        urllib.request.urlopen("http://127.0.0.1:8080/readyz", timeout=5)
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            print("web: not ready (/readyz: a critical health check fails; manage.py health says which)")
            return 1
        return 0  # any other status is still an answer (no health app: 404); a hung server times out instead
    except OSError as exc:
        print(f"web: no answer on :8080 ({exc})")
        return 1
    return 0


def is_celery_worker(args):
    """`celery -A superapp worker ...`, run directly or through its interpreter; a shell line that merely contains
    those words does not count."""
    if not any(Path(arg).name == "celery" for arg in args[:2]) or "worker" not in args:
        return False
    return any(arg == "-A" and value == "superapp" for arg, value in zip(args, args[1:], strict=False))


def worker():
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().decode(errors="replace").split("\0")
        except OSError:
            continue  # the process ended while we looked
        if is_celery_worker(args):
            return 0
    print("worker: no 'celery -A superapp worker' process")
    return 1


if __name__ == "__main__":
    checks = {"web": web, "worker": worker}
    if len(sys.argv) != 2 or sys.argv[1] not in checks:
        sys.exit(f"usage: {sys.argv[0]} {'|'.join(checks)}")
    sys.exit(checks[sys.argv[1]]())
