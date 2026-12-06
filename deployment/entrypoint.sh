#!/bin/sh
set -eu

cmd="${1:-web}"

case "$cmd" in
  web)
    if [ "${ROUNDTABLE_AUTO_MIGRATE:-1}" = "1" ]; then
      python manage.py migrate --noinput
    fi
    python manage.py collectstatic --noinput --clear
    exec gunicorn config.wsgi:application \
      --bind 0.0.0.0:8000 \
      --workers "${GUNICORN_WORKERS:-3}" \
      --threads "${GUNICORN_THREADS:-2}" \
      --timeout "${GUNICORN_TIMEOUT:-60}" \
      --max-requests "${GUNICORN_MAX_REQUESTS:-1000}" \
      --max-requests-jitter 100 \
      --access-logfile - \
      --error-logfile -
    ;;
  worker)
    exec python -u manage.py run_team_worker \
      --poll-seconds "${ROUNDTABLE_WORKER_POLL_SECONDS:-2}"
    ;;
  migrate)
    exec python manage.py migrate --noinput
    ;;
  check)
    exec python manage.py check_release
    ;;
  *)
    exec "$@"
    ;;
esac
