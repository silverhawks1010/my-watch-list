# My Watch List

Application Django de gestion de watchlist de séries, alimentée par l'API [TMDB](https://developer.themoviedb.org/docs/getting-started).

## Fonctionnalités

- Watchlist : ajouter un titre à la main, marquer comme vu, retirer.
- 3 boutons qui appellent TMDB et ajoutent 10 séries populaires à la watchlist :
  Netflix, Amazon Prime Video, Apple TV (les séries déjà présentes sont ignorées).
- Pages « Explorer » et endpoints JSON :

| Endpoint | Contenu |
| --- | --- |
| `GET /api/series/action-adventure/` | 10 séries du genre « Action & Adventure » |
| `GET /api/series/top-netflix/` | 10 séries les mieux notées sur Netflix |
| `GET /api/series/top-amazon-prime/` | 10 séries les mieux notées sur Amazon Prime Video |
| `GET /api/series/top-apple-tv/` | 10 séries les mieux notées sur Apple TV |

La même liste est visible dans le navigateur sur `/explore/<catégorie>/`.

## Déploiement (Docker Compose)

Architecture : **nginx** (reverse proxy, load balancer, fichiers statiques) → **gunicorn**
(application Django, 1 à N instances) → **PostgreSQL**, avec **Redis** comme cache des réponses TMDB.

```
web (nginx:80, publié sur :8080) ──round robin──▶ app ×N (gunicorn:8000) ──▶ db (PostgreSQL)
                                                                         └──▶ cache (Redis) ──miss──▶ API TMDB
```

| Fichier | Rôle |
| --- | --- |
| `docker-compose.yml` | les services `db`, `cache` (Redis), `app`, `web` |
| `Dockerfile` | image `app` (Python 3.13 + gunicorn) et image `web` (nginx + fichiers statiques) |
| `docker/nginx.conf` | reverse proxy et load balancer vers les instances `app` |
| `docker/gunicorn.conf.py` | `(2 × cœurs) + 1` workers par instance, journaux d'accès |
| `docker/entrypoint.sh` | migrations au démarrage (verrou PostgreSQL : une seule instance migre) |
| `docker.env.example` | modèle des variables d'environnement (secrets compris) |

```
cp docker.env.example docker.env     # puis renseigner DJANGO_SECRET_KEY, POSTGRES_PASSWORD, TMDB_API_TOKEN…
docker compose up -d --build                    # 1 instance de l'app
docker compose up -d --build --scale app=3      # 3 instances derrière nginx
```

Le site est servi sur **http://localhost:8080**.

### Configuration et secrets

Aucun secret n'est dans le code. Tout passe par des variables d'environnement, lues avec
[django-environ](https://django-environ.readthedocs.io/) : `DJANGO_SECRET_KEY`, `DATABASE_URL`,
`TMDB_API_TOKEN`, `FC_CLIENT_SECRET`, `GOOGLE_CLIENT_SECRET`… Avec Docker, elles viennent de
`docker.env`, qui n'est pas versionné. La liste complète est dans `docker.env.example`.

### Checklist de déploiement Django

- `DEBUG = False` (variable `DJANGO_DEBUG`, `False` par défaut), `ALLOWED_HOSTS` et
  `CSRF_TRUSTED_ORIGINS` renseignés, `SECRET_KEY` en variable d'environnement.
- PostgreSQL avec connexions persistantes (`CONN_MAX_AGE`, `CONN_HEALTH_CHECKS`).
- Fichiers statiques : `collectstatic` au build, servis directement par nginx.
- Pages d'erreur `404.html` / `500.html`, journaux sur la sortie standard (`docker compose logs`).
- En-têtes de sécurité : `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`.
  Version de nginx masquée. L'app tourne sous un utilisateur non-root dans son conteneur.
- HTTPS : `DJANGO_HTTPS=True` active `SECURE_SSL_REDIRECT`, les cookies `Secure` et HSTS.
  nginx transmet `X-Forwarded-Proto`. Le compose local reste en HTTP, car l'URL de retour
  déclarée chez FranceConnect est `http://localhost:8080`.

Résultat de `python manage.py check --deploy` dans le conteneur :
- avec `DJANGO_HTTPS=True` : **aucun problème** ;
- en HTTP local : seulement les 4 avertissements HTTPS (W004, W008, W012, W016).

## Développement local (sans Docker)

```
python -m venv .env
.env\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver localhost:8080
```

Sans `DATABASE_URL`, l'application utilise SQLite. Les variables d'environnement peuvent être
placées dans des fichiers non versionnés à la racine : `django.env`, `tmdb.env`, `franceconnect.env`,
`google.env`. Par exemple, `django.env` :

```
DJANGO_SECRET_KEY=une-cle-de-dev
DJANGO_DEBUG=True
TMDB_API_TOKEN=eyJhbGciOi...
```

## Connexion avec FranceConnect

La page de login propose « Se connecter avec FranceConnect » (sandbox FranceConnect v2),
implémenté avec [mozilla-django-oidc](https://github.com/mozilla/mozilla-django-oidc) et un
backend dédié (`franceconnect/auth.py`). À la première connexion, un compte local est créé
automatiquement et lié à l'identifiant FranceConnect de l'usager (`sub`).

Les URLs de retour déclarées chez FranceConnect sont `http://localhost:8080/callback` et
`http://localhost:8080/logout-callback`. Il faut donc lancer le serveur ainsi et naviguer sur
**http://localhost:8080** (pas 127.0.0.1, sinon le cookie de session est perdu au retour).
C'est le port publié par nginx avec Docker, et celui à donner à `runserver` en local.

Les clés se lisent dans `FC_CLIENT_ID` / `FC_CLIENT_SECRET`. `docker.env.example` propose les
clés de test de l'exemple officiel (`france-connect/service-provider-example`). Pour utiliser
vos propres clés du bac à sable (espace partenaires FranceConnect), renseignez-les dans
`docker.env`, ou dans un fichier `franceconnect.env` en local :

```
FC_CLIENT_ID=...
FC_CLIENT_SECRET=...
```

Les URLs de retour sont calculées depuis l'adresse du site (`<site>/callback` et
`<site>/logout-callback`) : elles doivent être déclarées à l'identique chez FranceConnect.

Comptes de test : https://github.com/france-connect/sources/blob/main/docker/volumes/fcp-low/mocks/idp/databases/citizen/base.csv

## Connexion avec Google

Le bouton « Se connecter avec Google » apparaît sur la page de login dès que des clés sont
configurées. Comme pour FranceConnect, le compte est créé à la première connexion et lié à
l'identifiant Google (`sub`), jamais à l'email.

1. Sur https://console.cloud.google.com/apis/credentials : « Créer des identifiants » →
   « ID client OAuth » → type « Application Web » (configurer l'écran de consentement si
   demandé, en mode Test, en ajoutant votre adresse Gmail comme utilisateur test).
2. URI de redirection autorisée : `http://localhost:8080/google/callback/`
3. Créez un fichier `google.env` à la racine (non versionné) :

```
GOOGLE_CLIENT_ID=xxxx.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

## Tests

```
python manage.py test tasks
```

## Résilience : TMDB en panne (exercice 5)

TMDB est un fournisseur externe : l'application doit survivre à sa panne. Les réglages sont dans
`docker-compose.yml` et `todo/settings.py`, le code dans `tasks/tmdb.py`.

| Protection | Réglage | Effet |
| --- | --- | --- |
| URL de base paramétrable | `TMDB_BASE_URL` | permet de simuler une panne (`https://tmdb.invalid/3`) |
| Timeout par appel | `TMDB_TIMEOUT=3` s | connexion ou lecture bloquée, abandon au bout de 3 s |
| Budget par clic | `TMDB_TOTAL_TIMEOUT=8` s | un clic qui enchaîne les pages s'arrête à 8 s, toujours sous les 30 s de gunicorn |
| Disjoncteur | `TMDB_CIRCUIT_COOLDOWN=30` s | après une panne (réseau, timeout, 429, 5xx), plus aucun appel à TMDB pendant 30 s |
| Rétablissement automatique | semi-ouvert | après le délai, **une seule** requête reteste TMDB ; si elle réussit, le disjoncteur se referme |
| Cache | Redis, TTL 5 min | les pages déjà en cache restent servies pendant la panne |
| Messages clairs | `TMDBUnavailable` | « TMDB est momentanément indisponible… Ta watchlist reste accessible » ; l'API renvoie `503` + `Retry-After` |

L'état du disjoncteur est stocké dans Redis : il est **partagé par toutes les instances**. Quand
une instance détecte la panne, les autres cessent aussitôt d'appeler TMDB. Les erreurs de
configuration (401, 404) n'ouvrent pas le disjoncteur et sont journalisées en `ERROR`.

### Vérifications (`loadtest/check_tmdb_outage.py`, résultats dans `loadtest/results/outage-*.txt`)

| Situation | Watchlist | Clic « Ajouter 10 séries » | `/api/series/…` |
| --- | --- | --- | --- |
| TMDB normal | 200, 219 ms | succès, 0,6 s | 200 |
| Hôte inexistant (`TMDB_BASE_URL=https://tmdb.invalid/3`) | 200, 292 ms | **message clair, 0,5 s** | 503, `Retry-After: 30` |
| TMDB muet, timeouts (IP non routable) : 1re requête | 200, 241 ms | message clair, **3,5 s** (timeout de 3 s) | 503 |
| TMDB muet, requêtes suivantes (disjoncteur ouvert) | 200, 207 ms | message clair, **0,3 s** | 503 |
| TMDB revenu, sans aucune action | 200 | **succès, environ 30 s après la panne** | 200 |

Rétablissement à chaud (`loadtest/simulate_tmdb_outage.sh down|up` redirige `api.themoviedb.org`
vers une IP non routable dans les conteneurs, sans les redémarrer) :

```
10:51:02  coupure : 1re requête -> message clair en 3,5 s, disjoncteur ouvert
10:51:09  TMDB revient
10:51:16 … 10:51:36  disjoncteur encore ouvert : message d'indisponibilité en ~300 ms
10:51:43  « 10 séries Netflix ajoutées » : rétabli tout seul
```

**Sous charge** (25 utilisateurs, 1 min 30, TMDB coupé, `loadtest/results/tmdb-panne/`) :
0 erreur sur la watchlist et sur « marquer vu », **0 réponse 5xx**. Tous les clics « Ajouter »
(202) reçoivent le message d'indisponibilité, en environ 300 ms en moyenne. Seules **5 requêtes**
ont réellement tenté de joindre TMDB (environ une toutes les 30 s), les 199 autres ont été
écartées par le disjoncteur.

Avant ces protections : timeout de 10 s par page, jusqu'à 20 pages par clic, aucun disjoncteur.
Chaque clic attendait donc au moins 10 s, et pouvait dépasser les 30 s de gunicorn (worker tué,
erreur 502). Le message affiché était technique (« TMDB injoignable : [Errno -2]… »).

Limite connue : si **Redis** tombe (et non TMDB), l'application fonctionne, mais chaque accès au
cache attend l'échec de la résolution DNS de `cache` (un clic mesuré à 12,4 s, voir l'exercice 4).

## Logs et traçabilité (exercice 6)

Tous les services écrivent sur leur sortie standard, lisible avec `docker compose logs <service>`.

| Service | Contenu |
| --- | --- |
| `web` (nginx) | une ligne par requête : `rid`, statut, temps total (`rt`), instance qui a répondu (`upstream`), temps de l'app (`urt`) |
| `app` (gunicorn) | ligne d'accès par requête : `rid`, statut, temps de traitement dans l'instance |
| `app` (Django) | `date NIVEAU rid=… logger: message` : appels TMDB, hits de cache, disjoncteur, erreurs 4xx/5xx avec traceback |
| `db` (PostgreSQL) | horodatage, PID, `utilisateur@base` ; requêtes de plus de 200 ms et attentes de verrou |
| `cache` (Redis) | démarrage, avertissements |

**Niveaux** : `INFO` pour le fonctionnement normal (appel TMDB réussi, hit de cache, disjoncteur
refermé) ; `WARNING` pour un incident géré (appel TMDB en échec ou évité, réponse 4xx) ;
`ERROR` pour ce qui demande une action (disjoncteur ouvert, erreur 500 avec traceback, TMDB qui
refuse la requête, réponse 5xx).

**Identifiant de requête** : nginx génère `$request_id` et le transmet à l'app dans `X-Request-ID`.
Le middleware `todo/request_id.py` le place dans une `ContextVar`, et un filtre de logging l'ajoute
à chaque ligne. Il est aussi renvoyé au client dans l'en-tête `X-Request-ID`. Pour suivre une requête :

```
$ curl -sI http://localhost:8080/api/series/action-adventure/ | grep X-Request-ID
$ docker compose logs web app | grep 71629bb41560d2b3f1a7d38b8723ceea
app-3  | 2026-10-14 11:00:31,588 WARNING rid=71629bb4… tasks.tmdb: TMDB call /discover/tv page=1 -> injoignable : timed out (3014 ms)
app-3  | 2026-10-14 11:00:31,590 ERROR rid=71629bb4… tasks.tmdb: TMDB indisponible (injoignable : timed out) : disjoncteur ouvert, aucun appel à TMDB pendant 30 s
app-3  | 2026-10-14 11:00:31,593 ERROR rid=71629bb4… django.request: Service Unavailable: /api/series/action-adventure/
app-3  | rid=71629bb4… "GET /api/series/action-adventure/ HTTP/1.1" 503 189 3025ms
web-1  | rid=71629bb4… 172.20.0.1 "GET /api/series/action-adventure/ HTTP/1.1" 503 189 rt=3.026 upstream=172.20.0.4:8000 urt=3.027
```

D'autres traces complètes sont dans `loadtest/results/trace-request-id*.txt`.

## Tests de charge (Locust)

Scénario `loadtest/locustfile.py` : connexion, consultation de la watchlist, séries marquées
vues / pas vues, ajout puis retrait d'un titre, déconnexion / reconnexion, avec 1 à 5 s de
réflexion entre deux clics. Aucune route qui appelle TMDB n'est sollicitée. Paliers de 50, 100
et 200 utilisateurs simultanés, 3 min chacun.
Protocole et analyse détaillée : [`loadtest/BENCHMARK.md`](loadtest/BENCHMARK.md).

| Architecture | Utilisateurs | Débit (req/s) | Temps moyen | p95 | Taux d'erreur |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Baseline** : runserver + SQLite + `DEBUG` | 50 | 18,9 | 380 ms | 2,2 s | 0,24 % |
| | 100 | 27,1 | 885 ms | 5,9 s | 0,84 % |
| | 200 | 7,9 | 15,5 s | 74 s | **41,6 %** |
| **Multi-services** : nginx + gunicorn + PostgreSQL | 50 | 20,2 | 217 ms | 860 ms | 0 % |
| | 100 | 38,4 | 290 ms | 1,7 s | 0 % |
| | 200 | 38,7 | 2,5 s | 7,8 s | 0 % |
| **3 instances** : nginx round robin → 3 × gunicorn | 50 | 20,9 | 178 ms | 700 ms | 0 % |
| | 100 | 41,2 | 143 ms | 730 ms | 0 % |
| | 200 | 39,9 | 2,3 s | 9,7 s | 0 % |

- **Baseline** : SQLite verrouille la base à chaque écriture (`database is locked`) et `runserver`
  refuse des connexions. L'application s'effondre à 200 utilisateurs.
- **Multi-services** : plus aucune erreur, débit maximal × 1,4, p95 divisé par 3 à 10.
  Le débit plafonne vers 38 req/s, avec le conteneur `app` à environ 700 % CPU sur 8 vCPU.
- **3 instances** : les sessions fonctionnent toujours, car elles sont stockées dans PostgreSQL,
  partagé par toutes les instances (`loadtest/check_sessions.py`). Le temps de réponse est divisé
  par 2 à 100 utilisateurs, mais le débit reste plafonné à 200.
  **Nouveau goulot d'étranglement : le CPU de la machine hôte.** Les 3 instances se partagent
  les mêmes 8 vCPU (692 % à elles trois). Le hachage PBKDF2 du mot de passe au login (1,5 million
  d'itérations, 285 ms de CPU par login) est la requête la plus coûteuse. PostgreSQL (26 %) et
  nginx (6 %) ne sont pas saturés.

### Exercice 4 : TMDB et cache Redis

Scénario `loadtest/locustfile_tmdb.py` : le même parcours, avec des clics massifs sur
« Ajouter 10 séries » (un tiers des actions). Architecture à 3 instances, plus Redis.
Paliers de 25 et 50 utilisateurs, 2 min chacun : charges modérées, car l'IP est partagée avec la salle.

| | Utilisateurs | Débit app (req/s) | Clic « Ajouter » : moyenne / p95 | Appels envoyés à TMDB | Erreurs |
| --- | ---: | ---: | --- | ---: | ---: |
| **Sans cache** | 25 | 9,7 | 163 ms / 530 ms | 2 519 au total | 0 % |
| | 50 | 17,7 | 500 ms / 2,7 s | jusqu'à 19,9 req/s | 0 % |
| **Avec cache Redis (TTL 5 min)** | 25 | 9,3 | 87 ms / 220 ms | 23 au total | 0 % |
| | 50 | 19,5 | 130 ms / 360 ms | ≤ 0,1 req/s | 0 % |

- Cache dans `TMDBClient._get()` : **une entrée par requête TMDB** (plateforme, genre, tri, page),
  partagée par tous les utilisateurs. Le filtrage par watchlist se fait après. Les erreurs ne sont pas mises en cache.
- **−99 % d'appels TMDB** (2 519 → 23), avec 99,1 % de hits Redis. Clic « Ajouter » 4 fois plus
  rapide, et p95 de 2,7 s → 360 ms.
- Sans cache, le débit envoyé à TMDB grimpait vers 20 req/s, et augmentait avec la taille des
  watchlists (jusqu'à 7 pages par clic). Aucun 429 n'a été observé à ces charges : la limite
  de TMDB (environ 40 à 50 req/s par IP) n'a pas été dépassée, et nous ne sommes pas montés plus haut pour épargner la salle.

```
pip install locust
docker compose up -d --build --scale app=3
docker compose exec app python manage.py seed_loadtest --users 200   # comptes loadtest_000 … 199
python loadtest/check_sessions.py http://127.0.0.1:8080              # round robin + sessions
OUT=loadtest/results/compose-3 sh loadtest/run_benchmark.sh          # paliers 50, 100, 200
LOCUSTFILE=loadtest/locustfile_tmdb.py USERS_LIST="25 50" sh loadtest/run_benchmark.sh http://127.0.0.1:8080 2m   # avec TMDB
# ou en interactif : locust -f loadtest/locustfile.py --host http://127.0.0.1:8080
```
