# My Watch List

Application Django de gestion de watchlist de séries, alimentée par l'API [TMDB](https://developer.themoviedb.org/docs/getting-started),
et pilotable par un agent IA grâce à un serveur [MCP](https://modelcontextprotocol.io/) publié sur `/mcp`.
Une seule watchlist, sans authentification.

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

## Installation

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
```

Créez un fichier `tmdb.env` à la racine (il n'est pas versionné) avec votre
« API Read Access Token » TMDB (Paramètres → API sur themoviedb.org) :

```
TMDB_API_TOKEN=eyJhbGciOi...
# optionnels
TMDB_REGION=FR
TMDB_LANGUAGE=fr-FR
```

Puis `python manage.py runserver`.

## Serveur MCP

Le paquet [django-mcp-server](https://github.com/gts360/django-mcp-server) publie un serveur MCP
(transport Streamable HTTP) servi par Django lui-même : **http://localhost:8000/mcp**.
Les outils sont déclarés dans `tasks/mcp.py` avec `@mcp.tool()` (la docstring devient la
description de l'outil) et utilisent la même base que l'interface web.

| Outil | Rôle |
| --- | --- |
| `search_series(query)` | cherche des séries sur TMDB par titre (10 résultats au plus) |
| `add_series(tmdb_id, title, first_air_date, overview, poster_path, vote_average)` | ajoute à la watchlist une série trouvée par `search_series` |
| `list_series()` | liste les séries de la watchlist (id, titre, vue ou non), dans l'ordre de la page web |
| `mark_series_watched(series_id)` | marque une série comme vue |
| `delete_series(series_id)` | supprime une série de la watchlist |

**« Ajoute Severance à ma watchlist »** = `search_series("Severance")`, puis `add_series` avec
le résultat choisi. Les clés d'un résultat de recherche sont exactement les paramètres
d'`add_series` : aucun identifiant à deviner, aucun second appel à TMDB. Le champ `in_watchlist`
indique si la série y est déjà ; la date et le résumé distinguent les homonymes. Un même
`tmdb_id` ne peut pas être ajouté deux fois. Les erreurs (série inconnue, TMDB injoignable…)
sont renvoyées à l'agent avec un message clair.

Vérifications :

```
python manage.py mcp_inspect                     # outils déclarés
python manage.py runserver
npx @modelcontextprotocol/inspector              # Transport « Streamable HTTP », URL http://localhost:8000/mcp
python scripts/demo_search_add.py "Severance"    # recherche puis ajout, via le CLI de MCP Inspector
```

**Claude Code** : le fichier `.mcp.json` à la racine déclare ce serveur (`watchlist`, transport
HTTP, `http://127.0.0.1:8000/mcp`). Avec le serveur lancé, ouvrir le projet dans Claude Code,
approuver le serveur, puis demander par exemple « ajoute Severance à ma watchlist ».
En ligne de commande : `claude mcp add --transport http watchlist http://127.0.0.1:8000/mcp`.

`mcp` est limité à `<2` dans `requirements.txt` : django-mcp-server 0.5.7 accepte `mcp>=1.8`
sans borne haute, mais importe `mcp.server.FastMCP`, qui n'existe plus dans la v2.

## Tests

```
python manage.py test
```
