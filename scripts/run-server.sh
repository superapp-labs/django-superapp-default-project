#!/bin/bash
set -e;

# Check the DEBUG environment variable
if [ "$DEBUG" = "true" ] || [ "$DEBUG" = "1" ] || [ "$DEBUG" = "t" ]; then
  # Polling file watcher: inotify events do not reach containers through Docker bind mounts on macOS.
  export WATCHFILES_FORCE_POLLING=true
  uvicorn superapp.asgi:application --host 0.0.0.0 --port 8080 --reload --reload-dir /app/superapp
else
  uvicorn superapp.asgi:application --host 0.0.0.0 --port 8080 --workers "${WEB_CONCURRENCY:-2}"
fi
