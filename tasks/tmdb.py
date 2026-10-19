"""Connecteur pour l'API TMDB v3 (https://developer.themoviedb.org/docs/getting-started).

L'authentification se fait avec le "API Read Access Token" (header Bearer) via la
variable d'environnement TMDB_API_TOKEN, ou à défaut avec la clé v3 TMDB_API_KEY.
"""
import json
from datetime import date
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings

BASE_URL = "https://api.themoviedb.org/3"

# Identifiants des plateformes de streaming côté TMDB (/watch/providers/tv).
# Amazon Prime Video existe sous deux ids selon les régions : "|" = OU logique.
PROVIDERS = {
    "netflix": {"id": "8", "name": "Netflix"},
    "amazon-prime": {"id": "9|119", "name": "Amazon Prime Video"},
    "apple-tv": {"id": "350", "name": "Apple TV"},
}

GENRE_ACTION_ADVENTURE = 10759

# Nombre de votes minimum pour qu'une note soit significative dans les classements.
MIN_VOTES_TOP_RATED = 200


class TMDBError(Exception):
    """Erreur de configuration ou de communication avec TMDB."""


class TMDBNotFound(TMDBError):
    """La ressource demandée n'existe pas sur TMDB (404)."""


def _parse_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def normalize_show(show):
    """Réduit une série TMDB aux champs utiles à la watchlist."""
    return {
        "tmdb_id": show["id"],
        "title": show.get("name") or show.get("original_name") or "",
        "overview": show.get("overview") or "",
        "poster_path": show.get("poster_path") or "",
        "vote_average": show.get("vote_average"),
        "first_air_date": _parse_date(show.get("first_air_date")),
    }


class TMDBClient:
    def __init__(self, token=None, api_key=None, language=None, region=None, timeout=10):
        self.token = token if token is not None else settings.TMDB_API_TOKEN
        self.api_key = api_key if api_key is not None else settings.TMDB_API_KEY
        self.language = language or settings.TMDB_LANGUAGE
        self.region = region or settings.TMDB_REGION
        self.timeout = timeout
        if not self.token and not self.api_key:
            raise TMDBError(
                "Aucun identifiant TMDB : définissez TMDB_API_TOKEN (ou TMDB_API_KEY)."
            )

    def _get(self, path, params=None):
        params = {"language": self.language, **(params or {})}
        headers = {"accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        else:
            params["api_key"] = self.api_key

        url = f"{BASE_URL}{path}?{urlencode(params)}"
        try:
            with urlopen(Request(url, headers=headers), timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as e:
            if e.code == 404:
                raise TMDBNotFound(f"TMDB a répondu 404 sur {path}") from e
            raise TMDBError(f"TMDB a répondu {e.code} sur {path}") from e
        except URLError as e:
            raise TMDBError(f"TMDB injoignable : {e.reason}") from e

    def discover_tv(self, filters, count=10, exclude_ids=(), max_pages=20):
        """Renvoie `count` séries de /discover/tv en ignorant `exclude_ids`."""
        seen = set(exclude_ids)
        results = []
        for page in range(1, max_pages + 1):
            data = self._get("/discover/tv", {**filters, "page": page})
            for show in data.get("results", []):
                if show["id"] in seen:
                    continue
                seen.add(show["id"])
                results.append(normalize_show(show))
                if len(results) >= count:
                    return results
            if page >= data.get("total_pages", 0):
                break
        return results

    def _provider_filters(self, provider):
        if provider not in PROVIDERS:
            raise TMDBError(f"Plateforme inconnue : {provider}")
        return {
            "with_watch_providers": PROVIDERS[provider]["id"],
            "watch_region": self.region,
            "with_watch_monetization_types": "flatrate",
        }

    def popular_on(self, provider, count=10, exclude_ids=()):
        filters = {**self._provider_filters(provider), "sort_by": "popularity.desc"}
        return self.discover_tv(filters, count, exclude_ids)

    def top_rated_on(self, provider, count=10):
        filters = {
            **self._provider_filters(provider),
            "sort_by": "vote_average.desc",
            "vote_count.gte": MIN_VOTES_TOP_RATED,
        }
        return self.discover_tv(filters, count)

    def by_genre(self, genre_id, count=10):
        filters = {"with_genres": genre_id, "sort_by": "popularity.desc"}
        return self.discover_tv(filters, count)

    def tv_details(self, tmdb_id):
        return normalize_show(self._get(f"/tv/{int(tmdb_id)}"))

    def search_tv(self, query, count=10):
        """Les `count` séries dont le titre correspond le mieux à `query` (une seule requête).

        Renvoie les résultats bruts de TMDB : l'appelant choisit les champs utiles
        (nombre de votes, popularité… qui ne vont pas dans la watchlist).
        """
        data = self._get("/search/tv", {"query": query, "include_adult": "false", "page": 1})
        return data.get("results", [])[:count]
