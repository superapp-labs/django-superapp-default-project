#!/bin/bash

set -e

# Check the DEBUG environment variable
if [ "$DEBUG" = "true" ] || [ "$DEBUG" = "1" ] || [ "$DEBUG" = "t" ]; then
    # Restart on any .py change below the project. watchdog 7 matches the whole path relative to --directory (which
    # must be absolute), so "*.py" only caught top-level files; "**/*.py" works on watchdog 6 and 7.
    watchmedo auto-restart --directory="$PWD" --patterns="**/*.py" --recursive -- celery -A superapp worker --loglevel=INFO --beat --scheduler django_celery_beat.schedulers:DatabaseScheduler --concurrency=5
else
    # Run the celery worker
    celery -A superapp worker --loglevel=INFO --beat --scheduler django_celery_beat.schedulers:DatabaseScheduler --concurrency=5
fi

