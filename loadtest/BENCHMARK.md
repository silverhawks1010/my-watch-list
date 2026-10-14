# Tests de charge : baseline, multi-services, N instances, cache TMDB

Le même scénario Locust (`loadtest/locustfile.py`) est rejoué sur trois architectures :

| Campagne | Architecture | Résultats |
| --- | --- | --- |
| **Baseline** (exercice 1) | `runserver` + SQLite, `DEBUG = True` (comme au J1) | `results/baseline/` |
| **Multi-services** (exercice 2) | nginx → gunicorn (1 instance, 17 workers) → PostgreSQL, `DEBUG = False` | `results/compose-1/` |
| **3 instances** (exercice 3) | nginx (round robin) → 3 × gunicorn (17 workers chacune) → PostgreSQL | `results/compose-3/` |
| **TMDB** (exercice 4) | 3 instances + Redis, scénario avec clics « Ajouter 10 séries », sans puis avec cache | `results/tmdb-sans-cache/`, `results/tmdb-avec-cache/` |

## Protocole

- **Outil** : Locust 2.46, mode headless (`sh loadtest/run_benchmark.sh`).
- **Paliers** : 50, 100 puis 200 utilisateurs simultanés. Arrivée de 5 utilisateurs/s,
  3 min par palier, montée en charge comprise.
- **Données** : avant chaque campagne, `seed_loadtest --users 200` crée 200 comptes avec
  15 séries chacun, et les sessions sont vidées. Chaque utilisateur virtuel a son propre compte.
- **Cible** : `http://127.0.0.1:8080` (runserver pour la baseline, nginx pour Docker).
  Sous Windows, `localhost` ajoutait environ 0,2 s à chaque nouvelle connexion, ce qui aurait faussé les mesures.
- **Machine** : portable Intel Core i5-1135G7 (4 cœurs / 8 threads), 16 Go de RAM, Windows 11,
  Docker Desktop (WSL 2, 8 vCPU). Locust tourne sur la même machine que l'application.

### Scénario

Chaque utilisateur attend entre 1 et 5 s entre deux actions (`wait_time = between(1, 5)`).

| Action | Poids | Requêtes |
| --- | --- | --- |
| Connexion (au démarrage) | – | `GET` puis `POST /accounts/login/` |
| Consulter sa watchlist | 6 | `GET /` |
| Marquer une série vue / pas vue | 4 | `POST /toggle_watched/<id>/` (puis redirection vers `/`) |
| Ajouter un titre à la main puis le retirer | 1 | `POST /`, `GET` et `POST /delete_task/<id>/` |
| Se déconnecter puis se reconnecter | 1 | `POST /accounts/logout/`, puis connexion |

Aucune route qui appelle TMDB n'est sollicitée (`/explore/`, `/api/series/`, `/watchlist/add…`).
Un utilisateur renvoyé sur la page de login (session perdue) compte comme un échec, puis se reconnecte.

## Résultats

| Architecture | Utilisateurs | Débit (req/s) | Temps moyen | p95 | Taux d'erreur |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline (runserver + SQLite) | 50 | 18,9 | 380 ms | 2,2 s | 0,24 % |
| | 100 | 27,1 | 885 ms | 5,9 s | 0,84 % |
| | 200 | 7,9 | 15,5 s | 74 s | **41,6 %** |
| Multi-services (1 instance) | 50 | 20,2 | 217 ms | 860 ms | 0 % |
| | 100 | 38,4 | 290 ms | 1,7 s | 0 % |
| | 200 | 38,7 | 2,5 s | 7,8 s | 0 % |
| 3 instances | 50 | 20,9 | 178 ms | 700 ms | 0 % |
| | 100 | **41,2** | **143 ms** | **730 ms** | 0 % |
| | 200 | 39,9 | 2,3 s | 9,7 s | 0 % |

À 50 utilisateurs, le débit est limité par le scénario lui-même : 50 utilisateurs qui
attendent 3 s en moyenne entre deux actions produisent environ 20 req/s.
Les trois architectures y sont donc à égalité en débit, et on compare les temps de réponse.

### Détail par requête (temps moyen / p95)

| Requête | Baseline 100 | 1 instance 100 | 3 instances 100 | 1 instance 200 | 3 instances 200 |
| --- | --- | --- | --- | --- | --- |
| `GET /` (watchlist) | 103 ms / 320 ms | 110 ms / 280 ms | 36 ms / 100 ms | 1,5 s / 4,4 s | 1,2 s / 4,3 s |
| `POST /toggle_watched/` | 283 ms / 920 ms | 202 ms / 510 ms | 57 ms / 140 ms | 2,7 s / 8,0 s | 2,2 s / 6,3 s |
| `POST /accounts/login/` | 9,1 s / 18 s | 2,1 s / 5,4 s | 1,4 s / 5,7 s | 7,8 s / 19 s | 10,7 s / 19 s |

### Utilisation CPU pendant le palier à 200 utilisateurs (`docker stats`, 8 vCPU = 800 %)

| Conteneur | 1 instance | 3 instances |
| --- | ---: | ---: |
| app | 648 % (pics à 767 %) | 3 × ~230 % = **692 %** |
| db (PostgreSQL) | 24 % | 26 % |
| web (nginx) | 7 % | 6 % |

## Analyse

### Exercice 2 : baseline vs multi-services

- **Plus aucune erreur**, même à 200 utilisateurs (contre 41,6 % pour la baseline).
  PostgreSQL gère les écritures concurrentes : fini les `database is locked` de SQLite.
  gunicorn et nginx acceptent toutes les connexions : fini les refus de `runserver`.
- **Débit maximal × 1,4** (27 → 38 req/s), et il ne s'effondre plus au-delà de la saturation :
  à 200 utilisateurs, 38,7 req/s contre 7,9.
- **p95 divisé par 3 à 10** : à 100 utilisateurs, 1,7 s contre 5,9 s ;
  à 200 utilisateurs, p95 de 7,8 s contre 74 s.
- Il reste une saturation entre 100 et 200 utilisateurs : le débit plafonne (38,4 → 38,7 req/s),
  donc les requêtes font la queue. Le conteneur `app` utilise alors 650 à 770 % de CPU sur 800 %.

### Exercice 3 : 3 instances et nouveau goulot d'étranglement

- **Le round robin fonctionne** : les requêtes d'un même utilisateur se répartissent sur les
  3 instances (voir `results/check_sessions_3_instances.txt`).
- **Les sessions fonctionnent toujours.** Elles sont stockées en base (`django.contrib.sessions.backends.db`),
  donc dans PostgreSQL, partagé par toutes les instances. Toutes partagent aussi la même
  `SECRET_KEY`, qui signe les cookies, et le jeton CSRF est vérifié par n'importe quelle instance.
  Avec des sessions en mémoire locale ou en fichiers, chaque instance aurait les siennes, et
  l'utilisateur serait déconnecté à chaque changement d'instance.
- **Gain réel à 100 utilisateurs**, une charge que le CPU absorbe encore : temps moyen divisé
  par 2 (290 → 143 ms), p95 de 1,7 s → 730 ms.
- **Aucun gain à 200 utilisateurs** : le débit reste plafonné vers 40 req/s, avec un p95 de 9,7 s.

**Nouveau goulot d'étranglement : le CPU de la machine hôte, consommé en grande partie par le
hachage du mot de passe au login.**

- Les 3 instances tournent sur la même machine et se partagent les mêmes 8 vCPU.
  Ensemble, elles consomment 692 %, autant que l'instance unique. Ajouter des conteneurs sur un
  seul hôte n'ajoute pas de CPU : le scaling horizontal n'a de sens que sur plusieurs machines.
  Locust tourne lui aussi sur cette machine et prend sa part du CPU.
- La requête la plus coûteuse est le login. Django vérifie le mot de passe avec PBKDF2-SHA256 à
  **1 500 000 itérations**, soit **285 ms de CPU par login**, mesuré dans le conteneur.
  Le login reste la requête la plus lente (moyenne de 10,7 s, p95 de 19 s à 200 utilisateurs),
  et le scénario en fait environ 3 par seconde.
- La base de données n'est **pas** le goulot : PostgreSQL reste vers 26 % de CPU. nginx non
  plus : 6 %.

Pistes pour aller plus loin : répartir les instances sur plusieurs machines (ou nœuds),
mettre en cache les sessions (`cached_db` + Redis) pour soulager PostgreSQL quand il deviendra
le goulot, et limiter le débit des logins (rate limiting nginx). Le coût du hachage est
volontaire, c'est ce qui protège les mots de passe : on ne le réduit pas, on lui donne plus de CPU.

## Exercice 4 : TMDB, le goulot caché, et le cache Redis

Le scénario `loadtest/locustfile_tmdb.py` reprend le parcours précédent et y ajoute des clics
massifs sur **« Ajouter 10 séries »** (Netflix, Amazon Prime Video, Apple TV), soit un tiers
des actions. Chaque clic appelle `/discover/tv` sur TMDB, page après page, jusqu'à trouver
10 séries absentes de la watchlist. Un clic n'est compté comme réussi que si la page affiche
le message de succès : en cas d'erreur TMDB, la vue redirige quand même, avec un code 200.

Architecture de l'exercice 3 (nginx, 3 instances, PostgreSQL), plus un service Redis.
Paliers de 25 puis 50 utilisateurs, 2 min chacun, avec des charges volontairement modérées
puisque toute la salle partage la même IP auprès de TMDB.
Chaque appel réellement envoyé à TMDB est journalisé (`TMDB call …`, fichiers `tmdb_calls.log`).

### Mise en cache

- Service `cache` (Redis 8) dans `docker-compose.yml`, backend [django-redis](https://django-redis.readthedocs.io/).
- Le cache est posé dans `TMDBClient._get()` (`tasks/tmdb.py`). La clé est un hash du chemin et des
  paramètres de la requête (plateforme, genre, tri, page, langue) : **une entrée par requête
  TMDB, partagée par tous les utilisateurs**. Le filtrage propre à chaque utilisateur (séries
  déjà dans sa watchlist) se fait après le cache.
- TTL de **5 min** (`TMDB_CACHE_TTL=300`, `0` pour désactiver). Les erreurs TMDB ne sont jamais mises en cache.
- `IGNORE_EXCEPTIONS` : si Redis tombe, le cache est simplement vide et l'application appelle
  TMDB directement, au lieu de renvoyer des erreurs 500. **Limite constatée** : avec le conteneur
  Redis arrêté, un clic « Ajouter » fonctionne mais prend **12,4 s**. Chaque accès au cache
  attend l'échec de la résolution DNS de `cache`, que `SOCKET_CONNECT_TIMEOUT` ne couvre pas.
  Une panne de Redis ne casse donc pas la fonctionnalité, mais la rend très lente : il faudrait
  un disjoncteur (circuit breaker) qui arrête de solliciter Redis pendant un moment après un échec.

### Résultats

| | Utilisateurs | Débit app (req/s) | Clic « Ajouter » : moyenne / p95 | Appels envoyés à TMDB | Erreurs |
| --- | ---: | ---: | --- | ---: | ---: |
| **Sans cache** | 25 | 9,7 | 163 ms / 530 ms | 2 519 au total | 0 % |
| | 50 | 17,7 | **500 ms / 2,7 s** | jusqu'à **19,9 req/s** | 0 % |
| **Avec cache Redis** | 25 | 9,3 | 87 ms / 220 ms | **23 au total** | 0 % |
| | 50 | **19,5** | **130 ms / 360 ms** | ≤ 0,1 req/s | 0 % |

(Moyenne des clics « Ajouter » : moyenne pondérée des trois plateformes. p95 : le plus élevé des trois.)

### Lecture

- **Sans cache, la charge sur TMDB grandit plus vite que le trafic.** Plus un utilisateur
  ajoute de séries, plus il faut de pages TMDB pour en trouver 10 nouvelles : jusqu'à 7 pages
  par clic, 2,8 appels par clic en moyenne. Le débit envoyé à TMDB passe de 4 à 20 req/s en
  quelques minutes, et le clic « Ajouter » atteint un p95 de 2,7 s.
- **Rate limiting : non observé à ces charges.** Les 2 519 appels ont tous reçu un 200.
  La limite de TMDB, d'environ 40 à 50 req/s par IP, n'a pas été atteinte. On s'en approchait
  (20 req/s à 50 utilisateurs, et en hausse), mais nous ne sommes pas montés plus haut pour ne pas
  pénaliser le reste de la salle, qui partage la même IP. Au-delà, les réponses 429 se transformeraient en messages
  « TMDB a répondu 429 » pour l'utilisateur. Le client TMDB ne refait jamais de tentative en
  cas d'erreur, ce qui évite d'aggraver la surcharge.
- **Avec cache, TMDB respire : −99 % d'appels** (2 519 → 23), avec 99,1 % de hits Redis
  (2 560 hits pour 23 misses). Les 23 entrées correspondent aux pages distinctes de `/discover/tv`
  (3 plateformes × quelques pages). Elles ont été demandées une fois puis servies à tout le monde.
- **L'application va plus vite** : à 50 utilisateurs, le clic « Ajouter » passe de 500 ms à
  130 ms en moyenne, et son p95 de 2,7 s à 360 ms. Le débit monte de 17,7 à 19,5 req/s ; à ces
  paliers, il reste plafonné par le temps de réflexion des utilisateurs, pas par l'application.
- Contrepartie : les listes TMDB peuvent avoir jusqu'à 5 min de retard, ce qui est sans
  conséquence pour des classements de séries.

## Reproduire

```
pip install locust

# Baseline (exercice 1) : runserver + SQLite + DEBUG
python manage.py seed_loadtest --users 200
python manage.py runserver localhost:8080
OUT=loadtest/results/baseline sh loadtest/run_benchmark.sh

# Multi-services (exercice 2)
docker compose up -d --build
docker compose exec app python manage.py seed_loadtest --users 200
OUT=loadtest/results/compose-1 sh loadtest/run_benchmark.sh

# 3 instances (exercice 3)
docker compose up -d --scale app=3
python loadtest/check_sessions.py http://127.0.0.1:8080
OUT=loadtest/results/compose-3 sh loadtest/run_benchmark.sh

# TMDB sans cache, puis avec cache (exercice 4) : charges modérées, l'IP est partagée
TMDB_CACHE_TTL=0 docker compose up -d --scale app=3
LOCUSTFILE=loadtest/locustfile_tmdb.py USERS_LIST="25 50" OUT=loadtest/results/tmdb-sans-cache sh loadtest/run_benchmark.sh http://127.0.0.1:8080 2m
docker compose up -d --scale app=3 && docker compose exec cache redis-cli flushall
docker compose exec app python manage.py seed_loadtest --users 200
LOCUSTFILE=loadtest/locustfile_tmdb.py USERS_LIST="25 50" OUT=loadtest/results/tmdb-avec-cache sh loadtest/run_benchmark.sh http://127.0.0.1:8080 2m
```
