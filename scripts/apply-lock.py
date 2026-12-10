"""Apply requirements.lock to the unified requirements (stdin -> stdout) and write the pip constraints file.

Usage: generate-requirements.sh | python scripts/apply-lock.py <requirements.lock> <constraints out> > requirements

Lines `name==version` in the lock become constraints. pip rejects a URL constraint that differs from the URL in the
requirement (`name @ git+https://...@<commit>` vs `name[extra] @ git+https://...`), so a locked URL replaces the
requirement for that package instead, keeping its extras. Without a lock file the requirements pass through and the
constraints file is empty. Stdlib only: runs in the image build and on the host.
"""

import re
import sys
from pathlib import Path

NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?")


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def main():
    lock_path, constraints_path = Path(sys.argv[1]), Path(sys.argv[2])
    constraints, locked_urls = [], {}
    if lock_path.is_file():
        for line in lock_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if " @ " in line:
                name, url = line.split(" @ ", 1)
                locked_urls[normalize(name)] = url.strip()
            else:
                constraints.append(line)
    constraints_path.write_text("".join(f"{line}\n" for line in constraints))

    for line in sys.stdin:
        match = NAME.match(line)
        if match and " @ " in line and normalize(match.group(1)) in locked_urls:
            line = f"{match.group(1)}{match.group(2) or ''} @ {locked_urls[normalize(match.group(1))]}\n"
        sys.stdout.write(line)


if __name__ == "__main__":
    main()
