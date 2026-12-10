"""Summary of a trivy JSON report for scripts/security-scan.sh.

Usage: security_scan_summary.py [--stamp <stamp file>] <report.json> ...   (one trivy report per image)

Counts every finding by severity, then prints a loud block with each CRITICAL/HIGH finding: fixable ones first (they
fail the run), then the ones without a released fix (warnings), then the accepted risks from .trivyignore.yaml.
Exit code 1 when a CRITICAL/HIGH finding has a fix (or, with SECURITY_SCAN_FAIL_ON_UNFIXED=true, when any
CRITICAL/HIGH is left). Stdlib only: it runs on the host's python3 or inside the scanned image.
"""

import json
import os
import sys
from collections import Counter, defaultdict

SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]
LOUD = {"CRITICAL", "HIGH"}
ORDER = {severity: index for index, severity in enumerate(SEVERITIES)}

COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
RED = "\033[1;31m" if COLOR else ""
YELLOW = "\033[1;33m" if COLOR else ""
GREEN = "\033[1;32m" if COLOR else ""
BOLD = "\033[1m" if COLOR else ""
RESET = "\033[0m" if COLOR else ""


def load_findings(report):
    """Return (findings, suppressed). Each finding is a dict with the fields the summary prints."""
    findings, suppressed = [], []
    for result in report.get("Results") or []:
        kind = "OS" if result.get("Class") == "os-pkgs" else result.get("Type") or result.get("Class", "")
        for vuln in result.get("Vulnerabilities") or []:
            findings.append(
                {
                    "severity": vuln.get("Severity", "UNKNOWN"),
                    "id": vuln.get("VulnerabilityID", "?"),
                    "package": vuln.get("PkgName", "?"),
                    "installed": vuln.get("InstalledVersion", "?"),
                    "fixed": vuln.get("FixedVersion", ""),
                    "kind": kind,
                }
            )
        for secret in result.get("Secrets") or []:
            # A secret baked into the image is always fixable: remove it and rotate it.
            findings.append(
                {
                    "severity": secret.get("Severity", "UNKNOWN"),
                    "id": f"secret:{secret.get('RuleID', '?')}",
                    "package": f"{result.get('Target', '?')}:{secret.get('StartLine', '?')}",
                    "installed": secret.get("Title", ""),
                    "fixed": "remove the secret from the image and rotate it",
                    "kind": "secret",
                }
            )
        for modified in result.get("ExperimentalModifiedFindings") or result.get("ModifiedFindings") or []:
            finding = modified.get("Finding") or {}
            suppressed.append(
                {
                    "severity": finding.get("Severity", "UNKNOWN"),
                    "id": finding.get("VulnerabilityID") or finding.get("RuleID", "?"),
                    "package": finding.get("PkgName", result.get("Target", "?")),
                    "statement": modified.get("Statement", ""),
                    "source": modified.get("Source", ""),
                }
            )
    unique_suppressed = list({(s["id"], s["package"], s["statement"]): s for s in suppressed}.values())
    return findings, unique_suppressed


def dedupe(findings):
    """The same package can sit in several places (e.g. pip in the base image and in the venv): show it once."""
    unique = {}
    for finding in findings:
        key = (finding["severity"], finding["id"], finding["package"], finding["installed"])
        unique.setdefault(key, {**finding, "copies": 0})["copies"] += 1
    return list(unique.values())


def banner(color, text):
    line = "#" * 100
    print(f"{color}{line}\n##  {text}\n{line}{RESET}")


def summarize_image(report_path, fail_on_unfixed):
    """Print one image's summary; return (image, fixable CRITICAL/HIGH, unfixed CRITICAL/HIGH)."""
    with open(report_path) as fh:
        report = json.load(fh)
    image = report.get("ArtifactName", "?")
    findings, suppressed = load_findings(report)
    findings = dedupe(findings)

    counts = Counter((f["severity"], bool(f["fixed"])) for f in findings)
    print()
    print(f"{BOLD}=== Security scan summary: {image}{RESET}")
    print(f"{'severity':<10} {'total':>6} {'with fix':>9} {'no fix':>7}")
    for severity in SEVERITIES:
        fixable, unfixed = counts[(severity, True)], counts[(severity, False)]
        color = RED if severity in LOUD and fixable + unfixed else ""
        print(f"{color}{severity:<10} {fixable + unfixed:>6} {fixable:>9} {unfixed:>7}{RESET}")
    if suppressed:
        print(f"accepted in .trivyignore.yaml (not counted above): {len(suppressed)}")
    print()

    loud = [f for f in findings if f["severity"] in LOUD]
    fixable = sorted((f for f in loud if f["fixed"]), key=lambda f: (ORDER[f["severity"]], f["package"], f["id"]))
    unfixed = [f for f in loud if not f["fixed"]]

    if fixable:
        banner(RED, f"{image}: {len(fixable)} CRITICAL/HIGH FINDING(S) WITH A FIX - THIS SCAN FAILS")
        print(f"{RED}Upgrade each package below (for a pulled image: bump its tag and digest in docker-compose.yml),")
        print(f"or accept it in .trivyignore.yaml with a reason and an expiry.{RESET}")
        for f in fixable:
            where = f"  ({f['copies']} copies in the image)" if f["copies"] > 1 else ""
            print(
                f"{RED}  {f['severity']:<8} {f['kind']:<10} {f['package']:<28} {f['installed']} -> {f['fixed']}"
                f"  {f['id']}{where}{RESET}"
            )
        print()

    if unfixed:
        verdict = "FAILS (SECURITY_SCAN_FAIL_ON_UNFIXED=true)" if fail_on_unfixed else "WARNING, does not fail"
        banner(YELLOW, f"{image}: {len(unfixed)} CRITICAL/HIGH FINDING(S) WITHOUT A RELEASED FIX - {verdict}")
        print(f"{YELLOW}No upstream fix yet: re-run after base image updates, drop the package if the app can.{RESET}")
        print_unfixed(unfixed)
        print()

    if suppressed:
        print(f"{BOLD}Accepted risks (.trivyignore.yaml):{RESET}")
        by_statement = defaultdict(list)
        for s in suppressed:
            by_statement[s["statement"]].append(s)
        for statement, items in by_statement.items():
            per_severity = Counter(s["severity"] for s in items)
            label = ", ".join(f"{per_severity[sev]} {sev}" for sev in SEVERITIES if per_severity[sev])
            ids = " ".join(sorted({s["id"] for s in items}))
            packages = ", ".join(sorted({s["package"] for s in items}))
            print(f"  {label} ({packages}): {statement or RED + 'NO REASON GIVEN - add a statement' + RESET}")
            print(f"      {ids}")
        print()
    return image, len(fixable), len(unfixed)


def print_unfixed(unfixed):
    # Debian splits one source package into many binaries (util-linux: libmount1, mount, ...) that share the same
    # CVEs: one line per kind of package and set of CVEs.
    ids_by_package = defaultdict(dict)
    for f in unfixed:
        per_id = ids_by_package[(f["kind"], f["package"], f["installed"])]
        per_id[f["id"]] = min(per_id.get(f["id"], "UNKNOWN"), f["severity"], key=ORDER.get)
    groups = defaultdict(list)
    for (kind, package, installed), per_id in ids_by_package.items():
        groups[(kind, tuple(sorted(per_id.items())))].append(f"{package} {installed}")
    for (kind, id_items), packages in sorted(
        groups.items(), key=lambda item: (min(ORDER[sev] for _, sev in item[0][1]), item[0][0], sorted(item[1]))
    ):
        per_severity = Counter(sev for _, sev in id_items)
        label = ", ".join(f"{per_severity[s]} {s}" for s in SEVERITIES if per_severity[s])
        ids = " ".join(i for i, _ in sorted(id_items, key=lambda item: (ORDER[item[1]], item[0])))
        packages = sorted(packages)
        if len(packages) > 3:
            packages = [*packages[:2], f"+{len(packages) - 2} more"]
        print(f"{YELLOW}  {kind:<4} {', '.join(packages)}: {label}: {ids}{RESET}")


def main():
    args = sys.argv[1:]
    stamp_path = None
    if args[:1] == ["--stamp"]:
        stamp_path, args = args[1], args[2:]
    fail_on_unfixed = os.environ.get("SECURITY_SCAN_FAIL_ON_UNFIXED", "false") == "true"
    results = [summarize_image(path, fail_on_unfixed) for path in args]

    total_fixable = sum(fixable for _, fixable, _ in results)
    total_unfixed = sum(unfixed for _, _, unfixed in results)
    failed = bool(total_fixable) or (fail_on_unfixed and bool(total_unfixed))
    db_info = os.environ.get("SECURITY_SCAN_DB_INFO")
    print(f"{BOLD}=== Overall: {len(results)} image(s){f', {db_info}' if db_info else ''}{RESET}")
    for image, fixable, unfixed in results:
        color = RED if fixable or (fail_on_unfixed and unfixed) else YELLOW if unfixed else GREEN
        print(f"{color}  {image}: {fixable} fixable, {unfixed} unfixed CRITICAL/HIGH{RESET}")
    if failed:
        summary = f"{total_fixable} fixable and {total_unfixed} unfixed CRITICAL/HIGH in {len(results)} image(s)"
        banner(RED, f"SECURITY SCAN FAILED: {summary}")
    elif total_unfixed:
        summary = f"no fixable CRITICAL/HIGH, {total_unfixed} without a fix in {len(results)} image(s)"
        banner(YELLOW, f"SECURITY SCAN PASSED WITH WARNINGS: {summary}")
    else:
        summary = f"no CRITICAL/HIGH findings in {len(results)} image(s)"
        print(f"{GREEN}SECURITY SCAN PASSED: {summary}{RESET}")

    if stamp_path:
        with open(stamp_path, "w") as fh:
            fh.write(f"status={'failed' if failed else 'passed'}\nsummary={summary}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
