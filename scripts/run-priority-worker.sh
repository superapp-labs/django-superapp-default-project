#!/bin/bash

set -e

# Beat (the periodic task scheduler) runs in run-worker.sh only: two schedulers would send every periodic task twice.

# Check the DEBUG environment variable
if [ "$DEBUG" = "true" ] || [ "$DEBUG" = "1" ] || [ "$DEBUG" = "t" ]; then
    # Restart on any .py change below the project. watchdog 7 matches the whole path relative to --directory (which
    # must be absolute), so "*.py" only caught top-level files; "**/*.py" works on watchdog 6 and 7.
    watchmedo auto-restart --directory="$PWD" --patterns="**/*.py" --recursive -- celery -A superapp worker --loglevel=INFO --concurrency=5 -Q priority
else
    # Run the celery worker
    celery -A superapp worker --loglevel=INFO --concurrency=5 -Q priority
fi
