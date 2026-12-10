#!/bin/bash
# Scan what runs for known CVEs: builds the web image, then trivy scans it and every other image docker-compose.yml
# runs (postgres, redis, ... in all profiles) for vulnerable OS and Python packages and for secrets in image files.
# Prints trivy's full report per image, then a summary per image with every CRITICAL/HIGH finding and one verdict.
#
#   make security-scan                          (or ./scripts/security-scan.sh)
#   ./scripts/security-scan.sh --check-age      only warn if the last scan is old, failed or predates a dependency change
#
# Exit code: 1 when a CRITICAL/HIGH finding has a fix in any image (upgrade the package, or bump the image's tag and
# digest, or accept it in .trivyignore.yaml), 0 otherwise. CRITICAL/HIGH without a released fix are listed as
# warnings; SECURITY_SCAN_FAIL_ON_UNFIXED=true fails on them too.
#
# Uses a local `trivy` when installed, else the pinned trivy Docker image, so it needs nothing but Docker.
# trivy only refreshes its vulnerability DB a day after the DB was built, so a scan could miss a CVE published since:
# this script downloads the latest DB first when the cached one is older than SECURITY_SCAN_DB_MAX_AGE_HOURS, and
# prints the DB's age above the scan and in the summary.
# Environment:
#   TRIVY_IMAGE                    trivy image for machines without trivy (default: pinned below)
#   TRIVY_CACHE_DIR                vulnerability DB cache for the Docker image (default: ~/.cache/trivy-docker)
#   SECURITY_SCAN_SKIP_BUILD       true: scan the existing web image without rebuilding it
#   SECURITY_SCAN_IMAGES           space-separated images to scan instead of the compose images
#   SECURITY_SCAN_FAIL_ON_UNFIXED  true: also fail on CRITICAL/HIGH findings that have no fix yet
#   SECURITY_SCAN_MAX_AGE_DAYS     --check-age warns when the last scan is older than this (default 7)
#   SECURITY_SCAN_DB_MAX_AGE_HOURS refresh the vulnerability DB when it was built longer ago than this (default 6)
set -euo pipefail

cd "$(dirname "$0")/.."

# Pinned by digest: a moved tag cannot swap the scanner. Update both together.
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb}"
TRIVY_CACHE_DIR="${TRIVY_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/trivy-docker}"
STATE_DIR=".security-scan"
STAMP="$STATE_DIR/last-run"
IGNORE_FILE=".trivyignore.yaml"
MAX_AGE_DAYS="${SECURITY_SCAN_MAX_AGE_DAYS:-7}"
DB_MAX_AGE_HOURS="${SECURITY_SCAN_DB_MAX_AGE_HOURS:-6}"
COMPOSE="${COMPOSE:-docker-compose}"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  RED=$'\033[1;31m' YELLOW=$'\033[1;33m' RESET=$'\033[0m'
else
  RED="" YELLOW="" RESET=""
fi

check_age() {
  local reason=""
  if [ ! -f "$STAMP" ]; then
    reason="No security scan has run in this project yet."
  else
    local last now age_days result
    last=$(sed -n 's/^date=//p' "$STAMP")
    result=$(sed -n 's/^summary=//p' "$STAMP")
    now=$(date +%s)
    age_days=$(( (now - ${last:-0}) / 86400 ))
    if [ "$age_days" -ge "$MAX_AGE_DAYS" ]; then
      reason="The last security scan ran ${age_days} days ago."
    elif [ -n "$(find . -path ./venv -prune -o -path ./node_modules -prune -o -path '*/node_modules' -prune -o \
                  \( -name requirements.txt -o -name requirements.lock -o -name Dockerfile \
                     -o -name docker-compose.yml \) -newer "$STAMP" -print -quit)" ]; then
      reason="Dependencies, the Dockerfile or docker-compose.yml changed after the last security scan."
    elif ! grep -q '^status=passed' "$STAMP"; then
      reason="The last security scan failed: ${result}."
    fi
  fi
  if [ -n "$reason" ]; then
    echo "${YELLOW}!!! ${reason} Run: make security-scan${RESET}"
  fi
  return 0
}

if [ "${1:-}" = "--check-age" ]; then
  check_age
  exit 0
fi

rm -f "$STATE_DIR"/*.json "$STATE_DIR"/*.tmp
mkdir -p "$STATE_DIR"

if [ "${SECURITY_SCAN_SKIP_BUILD:-false}" != "true" ]; then
  echo "--- Building the web image"
  $COMPOSE build web
fi

# Every image of every service in every profile. Compose names images it builds <project>-<service> (no tag); of those
# only web is scanned, since the workers build from the same Dockerfile. Pulled images carry a tag and digest.
if [ -n "${SECURITY_SCAN_IMAGES:-}" ]; then
  read -r -a IMAGES <<< "$SECURITY_SCAN_IMAGES"
else
  IMAGES=()
  while read -r image; do
    case "$image" in
      *[:@]*) IMAGES+=("$image") ;;
      *-web) IMAGES=("$image" ${IMAGES[@]+"${IMAGES[@]}"}) ;;
    esac
  done < <($COMPOSE --profile '*' config --images | sort -u)
fi
[ ${#IMAGES[@]} -gt 0 ] || { echo "no images found in docker-compose.yml" >&2; exit 2; }

for image in "${IMAGES[@]}"; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    case "$image" in
      *[:@]*) echo "--- Pulling ${image}"; docker pull --quiet "$image" >/dev/null ;;
      *) echo "image '${image}' not found; run without SECURITY_SCAN_SKIP_BUILD" >&2; exit 2 ;;
    esac
  fi
done

IGNORE_ARGS=()
[ -f "$IGNORE_FILE" ] && IGNORE_ARGS=(--ignorefile "$IGNORE_FILE")

# trivy <args...>: the local binary, or the pinned image with the project mounted at the same relative paths.
trivy_run() {
  if command -v trivy >/dev/null 2>&1 && [ -z "${SECURITY_SCAN_USE_DOCKER:-}" ]; then
    trivy "$@"
  else
    mkdir -p "$TRIVY_CACHE_DIR"
    docker run --rm \
      -v /var/run/docker.sock:/var/run/docker.sock \
      -v "$TRIVY_CACHE_DIR:/root/.cache/trivy" \
      -v "$PWD:/project" -w /project \
      "$TRIVY_IMAGE" --cache-dir /root/.cache/trivy "$@"
  fi
}

# Epoch seconds of an ISO-8601 UTC time (2026-12-02T12:55:38Z), with GNU date (Linux) or BSD date (macOS).
to_epoch() {
  date -u -d "$1" +%s 2>/dev/null || date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "$1" +%s 2>/dev/null
}

# db_epoch <trivy version JSON> <UpdatedAt|DownloadedAt>: that time of the vulnerability DB, empty without a DB.
db_epoch() {
  local value
  value=$(printf '%s' "$1" | sed -n "s/.*\"VulnerabilityDB\":{[^}]*\"$2\":\"\([0-9T:-]*\)[^\"]*\".*/\1/p")
  if [ -n "$value" ]; then to_epoch "${value}Z" || true; fi
}

hours() { awk -v seconds="$1" 'BEGIN { printf "%.1f", seconds / 3600 }'; }

# Download the latest vulnerability DB when the cached one was built more than DB_MAX_AGE_HOURS ago (trivy itself
# keeps a DB for 24 hours). Not again within an hour of the last download: the newest published DB can be a few hours
# old too. Sets DB_INFO to the DB's build time and age.
refresh_db() {
  local info updated downloaded now
  info=$(trivy_run version --format json 2>/dev/null || true)
  updated=$(db_epoch "$info" UpdatedAt)
  downloaded=$(db_epoch "$info" DownloadedAt)
  now=$(date +%s)
  if [ -z "$updated" ]; then
    echo "--- Downloading the vulnerability DB"
  elif [ $((now - updated)) -gt $((DB_MAX_AGE_HOURS * 3600)) ] && [ $((now - ${downloaded:-0})) -gt 3600 ]; then
    echo "--- The vulnerability DB is $(hours $((now - updated))) h old (limit ${DB_MAX_AGE_HOURS} h): downloading" \
         "the latest"
    trivy_run clean --vuln-db >/dev/null 2>&1
  else
    updated_info "$updated" "$now"
    if [ $((now - updated)) -gt $((DB_MAX_AGE_HOURS * 3600)) ]; then
      DB_INFO="${DB_INFO} (downloaded within the hour: the newest published)"
    fi
    return
  fi
  if ! trivy_run image --download-db-only --quiet; then
    echo "${RED}!!! Could not download the trivy vulnerability DB; the scan needs it. Check the network.${RESET}" >&2
    exit 2
  fi
  info=$(trivy_run version --format json)
  updated=$(db_epoch "$info" UpdatedAt)
  updated_info "$updated" "$now"
  if [ $((now - updated)) -gt $((DB_MAX_AGE_HOURS * 3600)) ]; then
    DB_INFO="${DB_INFO} (the newest published)"
  fi
}

updated_info() {
  local when
  when=$(date -u -d "@$1" "+%Y-%m-%d %H:%M UTC" 2>/dev/null || date -u -r "$1" "+%Y-%m-%d %H:%M UTC")
  DB_INFO="vulnerability DB built ${when}, $(hours $(($2 - $1))) h ago"
  DB_UPDATED="$1"
}

refresh_db
echo "--- Scanning with the ${DB_INFO}"
export SECURITY_SCAN_DB_INFO="$DB_INFO"

REPORTS=()
n=0
for image in "${IMAGES[@]}"; do
  n=$((n + 1))
  report="$STATE_DIR/$n-$(echo "${image%%@*}" | tr -c 'A-Za-z0-9._-' '_').json"
  echo
  echo "--- Scanning ${image} (OS packages, language packages, secrets)"
  # The report goes through stdout so the file belongs to the user, not to root in the trivy container.
  trivy_run image --quiet --scanners vuln,secret --show-suppressed ${IGNORE_ARGS[@]+"${IGNORE_ARGS[@]}"} \
    --format json "$image" > "$report.tmp"
  mv "$report.tmp" "$report"
  echo "--- Full report for ${image} (all severities)"
  trivy_run convert --quiet --format table --show-suppressed "$report"
  REPORTS+=("$report")
done

# requirements.lock (make lock) must pin what the web image installs, or the scan sees versions the lock does not fix.
WEB_IMAGE="${IMAGES[0]}"
if [ -f requirements.lock ] && docker run --rm --entrypoint cat "$WEB_IMAGE" /opt/venv/requirements.lock \
     > "$STATE_DIR/image-requirements.lock" 2>/dev/null; then
  if ! diff -q <(sort -f requirements.lock) <(sort -f "$STATE_DIR/image-requirements.lock") >/dev/null; then
    echo
    echo "${YELLOW}!!! requirements.lock does not match the packages in ${WEB_IMAGE}. Run: make lock (and commit it)${RESET}"
    diff <(sort -f requirements.lock) <(sort -f "$STATE_DIR/image-requirements.lock") \
      | sed -n 's/^< /    lock only:  /p; s/^> /    image only: /p' | head -40 || true
  fi
fi

# The summary is plain Python: the host's python3, or the web image that was just scanned.
if command -v python3 >/dev/null 2>&1; then
  summary_cmd=(python3 scripts/security_scan_summary.py)
else
  summary_cmd=(docker run --rm -v "$PWD:/project" -w /project --user "$(id -u):$(id -g)" --entrypoint python
               "$WEB_IMAGE" scripts/security_scan_summary.py)
fi
set +e
"${summary_cmd[@]}" --stamp "$STAMP.tmp" "${REPORTS[@]}"
status=$?
set -e
if [ -f "$STAMP.tmp" ]; then
  echo "date=$(date +%s)" >> "$STAMP.tmp"
  echo "db_updated=${DB_UPDATED}" >> "$STAMP.tmp"
  mv "$STAMP.tmp" "$STAMP"
fi
exit "$status"
