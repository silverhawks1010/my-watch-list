#!/usr/bin/env sh
# Coupe ou rétablit l'accès à TMDB depuis toutes les instances de l'app, à chaud (sans redémarrage).
# api.themoviedb.org est redirigé vers une IP non routable dans /etc/hosts des conteneurs :
# les connexions restent sans réponse jusqu'au timeout, comme lors d'une vraie panne réseau.
#
# Usage : sh loadtest/simulate_tmdb_outage.sh down|up
# (Autre façon de simuler une panne, avec redémarrage : TMDB_BASE_URL=https://tmdb.invalid/3 docker compose up -d)
set -e
MARK="# panne-tmdb-simulee"

for container in $(docker compose ps -q app); do
	case "$1" in
	down)
		docker exec -u root "$container" sh -c "grep -q '$MARK' /etc/hosts || echo '10.255.255.1 api.themoviedb.org $MARK' >> /etc/hosts"
		;;
	up)
		# /etc/hosts est monté par Docker : on réécrit son contenu au lieu de le remplacer (sed -i).
		docker exec -u root "$container" sh -c "grep -v '$MARK' /etc/hosts > /tmp/hosts && cat /tmp/hosts > /etc/hosts"
		;;
	*)
		echo "usage: $0 down|up" >&2
		exit 1
		;;
	esac
done
echo "TMDB $1 sur $(docker compose ps -q app | wc -l) instance(s)"
