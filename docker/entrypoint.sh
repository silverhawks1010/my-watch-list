#!/bin/sh
set -e

# Toutes les instances démarrent en même temps (docker compose up --scale app=3) :
# migrate_locked prend un verrou PostgreSQL pour qu'une seule applique les migrations.
python manage.py migrate_locked --noinput

exec "$@"
