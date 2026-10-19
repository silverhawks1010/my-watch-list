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

### Outils exposés

| Outil | Rôle | Renvoie |
| --- | --- | --- |
| `search_tmdb_series(title)` | cherche des séries par titre dans le catalogue TMDB (10 résultats au plus) | `tmdb_id`, titre, année, résumé, note, `vote_count`, `in_watchlist` / `watchlist_id` ; un `hint` si aucun résultat |
| `add_series_to_watchlist(tmdb_id)` | ajoute la série TMDB choisie (les détails sont récupérés sur TMDB) | l'entrée créée et la taille de la watchlist |
| `list_watchlist()` | liste la watchlist dans l'ordre de la page web (non vues d'abord, puis les plus récentes) | `count`, `unwatched_count` et les séries avec leur `watchlist_id` |
| `mark_series_as_watched(watchlist_id)` | marque **une** série comme vue | l'entrée à jour et un message |
| `remove_series_from_watchlist(watchlist_id)` | retire **une** série, définitivement | la série retirée et le nombre restant |
| `get_server_instructions()` | ajouté par django-mcp-server : renvoie les instructions du serveur | le texte de `DJANGO_MCP_GLOBAL_SERVER_CONFIG` (`todo/settings.py`) |

**« Ajoute Severance à ma watchlist »** = `search_tmdb_series("Severance")`, puis
`add_series_to_watchlist(95396)`. Deux identifiants qu'on ne peut pas confondre : `tmdb_id`
(catalogue TMDB) et `watchlist_id` (entrée de la watchlist). Les erreurs (série déjà présente,
`tmdb_id` inconnu, TMDB injoignable…) reviennent au modèle sous forme de phrase qui dit quoi faire
ensuite, jamais de traceback.

### Avant / après : la description d'un outil

Le modèle ne lit que le nom, la description (la docstring) et les paramètres d'un outil.
Exemple avec l'outil de suppression.

**Avant** : `delete_series(series_id: int)`

```
Supprime de la watchlist la série dont l'id (celui de list_series) est donné.
Renvoie la série supprimée.
```

**Après** : `remove_series_from_watchlist(watchlist_id: int)`

```
Retire définitivement UNE série de la watchlist, désignée par son watchlist_id
(donné par list_watchlist, à ne pas confondre avec le tmdb_id).

Action irréversible : si l'utilisateur demande d'en retirer plusieurs ou de « tout
supprimer », liste d'abord les séries concernées et attends sa confirmation explicite
avant le premier appel. Renvoie la série retirée et le nombre de séries restantes.
```

Ce qui a changé :

- **Le nom** dit l'action et où elle porte : *retirer de la watchlist*, et non *supprimer une
  série* (qui pourrait viser le catalogue).
- **Le paramètre** `watchlist_id` remplace un `series_id` ambigu : avant, le modèle pouvait lui
  passer un `tmdb_id` trouvé par la recherche.
- **« UNE » et « définitivement »** signalent qu'il faut un appel par série et qu'on ne peut pas
  annuler.
- **La règle de confirmation** pour les suppressions multiples est écrite là où le modèle la
  lit, au moment d'appeler l'outil.
- **Le retour** (`remaining_count`) permet de répondre sans rappeler `list_watchlist`.

Les autres outils suivent le même principe. Par exemple, `add_series` demandait six champs
recopiés depuis la recherche ; `add_series_to_watchlist` ne demande plus que le `tmdb_id` et
précise « n'en invente jamais un ».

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
