#!/usr/bin/env sh
# Lance les 3 paliers du benchmark (50, 100, 200 utilisateurs) en mode headless.
# Prérequis : serveur lancé (python manage.py runserver localhost:8080)
#             et comptes créés (python manage.py seed_loadtest --users 200).
# Usage : sh loadtest/run_benchmark.sh [host] [durée par palier]
#         USERS_LIST="200" sh loadtest/run_benchmark.sh   (un seul palier)
#         OUT=loadtest/results/compose sh loadtest/run_benchmark.sh   (dossier des résultats)
#         LOCUSTFILE=loadtest/locustfile_tmdb.py USERS_LIST="25 50" sh loadtest/run_benchmark.sh
# Pas de set -e : locust sort en code 1 dès qu'une requête échoue, ce qui est attendu ici.
HOST=${1:-http://127.0.0.1:8080}
DURATION=${2:-3m}
LOCUST=${LOCUST:-locust}
LOCUSTFILE=${LOCUSTFILE:-loadtest/locustfile.py}
OUT=${OUT:-loadtest/results}
mkdir -p "$OUT"

for USERS in ${USERS_LIST:-50 100 200}; do
	echo "=== $USERS utilisateurs ($DURATION) ==="
	"$LOCUST" -f "$LOCUSTFILE" --host "$HOST" --headless \
		-u "$USERS" -r 5 -t "$DURATION" \
		--csv "$OUT/u$USERS" --html "$OUT/u$USERS.html" --only-summary
	sleep 10
done
