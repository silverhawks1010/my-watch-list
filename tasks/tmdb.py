"""Connecteur pour l'API TMDB v3 (https://developer.themoviedb.org/docs/getting-started).

L'authentification se fait avec le "API Read Access Token" (header Bearer) via la
variable d'environnement TMDB_API_TOKEN, ou à défaut avec la clé v3 TMDB_API_KEY.

Résilience (TMDB est un fournisseur externe qui peut tomber) :
- timeout court par appel (TMDB_TIMEOUT) et budget total par opération (TMDB_TOTAL_TIMEOUT),
  bien en dessous du timeout de gunicorn : jamais de requête bloquée 30 s ;
- disjoncteur : après une panne (réseau, timeout, 429, 5xx), plus aucun appel à TMDB pendant
  TMDB_CIRCUIT_COOLDOWN secondes. L'état est dans le cache (Redis), donc partagé par toutes les
  instances ; à l'expiration, l'appel suivant reteste TMDB : l'application se rétablit seule ;
- les réponses déjà en cache restent servies pendant la panne ;
- les messages des exceptions s'adressent à l'utilisateur, le détail technique va dans les logs.
"""
import hashlib
import json
import logging
import time
from datetime import date
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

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
    """Erreur TMDB. Le message est destiné à l'utilisateur (les vues l'affichent tel quel)."""


class TMDBUnavailable(TMDBError):
    """TMDB injoignable, trop lent ou surchargé : panne temporaire, ouvre le disjoncteur."""

    def __init__(self, message=None):
        super().__init__(message or (
            "TMDB est momentanément indisponible : impossible de récupérer des séries pour "
            "l'instant. Ta watchlist reste accessible, réessaie dans quelques minutes."
        ))


# Disjoncteur (circuit breaker), état partagé par toutes les instances via le cache :
# - fermé : TMDB est appelé normalement ;
# - ouvert (CIRCUIT_KEY présente, pendant TMDB_CIRCUIT_COOLDOWN s) : aucun appel, erreur immédiate ;
# - semi-ouvert (délai écoulé, TRIPPED_KEY encore là) : une seule requête à la fois reteste TMDB
#   (PROBE_KEY), les autres échouent tout de suite. Succès : refermé. Échec : rouvert.
CIRCUIT_KEY = "tmdb:circuit-open"
TRIPPED_KEY = "tmdb:circuit-tripped"
PROBE_KEY = "tmdb:circuit-probe"


def circuit_allows_call():
    if not settings.TMDB_CIRCUIT_COOLDOWN:
        return True
    state = cache.get_many([CIRCUIT_KEY, TRIPPED_KEY])
    if CIRCUIT_KEY in state:
        return False
    if TRIPPED_KEY in state:
        # add() n'écrit que si la clé n'existe pas : une seule requête obtient le droit de tester.
        return cache.add(PROBE_KEY, 1, int(settings.TMDB_TIMEOUT) + 2)
    return True


def open_circuit(reason):
    if settings.TMDB_CIRCUIT_COOLDOWN:
        cache.set(CIRCUIT_KEY, reason, settings.TMDB_CIRCUIT_COOLDOWN)
        cache.set(TRIPPED_KEY, reason, settings.TMDB_CIRCUIT_COOLDOWN * 20)
        cache.delete(PROBE_KEY)
        logger.error(
            "TMDB indisponible (%s) : disjoncteur ouvert, aucun appel à TMDB pendant %d s",
            reason, settings.TMDB_CIRCUIT_COOLDOWN,
        )


def close_circuit():
    if settings.TMDB_CIRCUIT_COOLDOWN and cache.get(TRIPPED_KEY) is not None:
        cache.delete_many([TRIPPED_KEY, PROBE_KEY])
        logger.info("TMDB répond de nouveau : disjoncteur refermé")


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
    def __init__(self, token=None, api_key=None, language=None, region=None, timeout=None):
        self.token = token if token is not None else settings.TMDB_API_TOKEN
        self.api_key = api_key if api_key is not None else settings.TMDB_API_KEY
        self.language = language or settings.TMDB_LANGUAGE
        self.region = region or settings.TMDB_REGION
        self.base_url = settings.TMDB_BASE_URL.rstrip("/")
        self.timeout = timeout or settings.TMDB_TIMEOUT
        if not self.token and not self.api_key:
            raise TMDBError(
                "Aucun identifiant TMDB : définissez TMDB_API_TOKEN (ou TMDB_API_KEY)."
            )

    def _get(self, path, params=None):
        """GET TMDB, mis en cache (Redis) pendant TMDB_CACHE_TTL secondes.

        La clé ne dépend que de la requête (chemin + paramètres : plateforme, genre, tri, page…),
        jamais de l'utilisateur : la réponse de TMDB est la même pour tout le monde. Le filtrage
        propre à chaque utilisateur (séries déjà dans sa watchlist) se fait après, dans discover_tv.
        Les erreurs ne sont pas mises en cache.
        """
        params = {"language": self.language, **(params or {})}
        if not settings.TMDB_CACHE_TTL:
            return self._fetch(path, params)
        query = urlencode(sorted(params.items()))
        cache_key = "tmdb:" + hashlib.sha256(f"{path}?{query}".encode()).hexdigest()

        data = cache.get(cache_key)
        if data is not None:
            logger.info("TMDB cache hit %s page=%s", path, params.get("page", "-"))
            return data
        data = self._fetch(path, params)
        cache.set(cache_key, data, settings.TMDB_CACHE_TTL)
        return data

    def _fetch(self, path, params):
        """Appel HTTP à TMDB. Une ligne de log par appel (succès, échec, ou évité)."""
        page = params.get("page", "-")
        if not circuit_allows_call():
            logger.warning("TMDB call %s page=%s -> évité (disjoncteur ouvert)", path, page)
            raise TMDBUnavailable()

        params = dict(params)
        headers = {"accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        else:
            params["api_key"] = self.api_key

        url = f"{self.base_url}{path}?{urlencode(params)}"
        start = time.monotonic()
        elapsed = lambda: (time.monotonic() - start) * 1000  # noqa: E731
        try:
            with urlopen(Request(url, headers=headers), timeout=self.timeout) as response:
                data = json.load(response)
        except HTTPError as e:
            if e.code == 429 or e.code >= 500:
                # Surcharge (rate limiting) ou panne côté TMDB : temporaire.
                logger.warning("TMDB call %s page=%s -> %s (%d ms)", path, page, e.code, elapsed())
                open_circuit(f"HTTP {e.code}")
                raise TMDBUnavailable() from e
            # 401, 404… : problème de configuration ou de requête, ça ne passera pas tout seul.
            logger.error("TMDB call %s page=%s -> %s (%d ms)", path, page, e.code, elapsed())
            raise TMDBError(f"TMDB a refusé la requête (code {e.code}).") from e
        except (OSError, ValueError) as e:
            # OSError : DNS, connexion refusée, timeout (URLError et TimeoutError en héritent).
            # ValueError : réponse coupée ou JSON illisible.
            reason = getattr(e, "reason", None) or e
            logger.warning("TMDB call %s page=%s -> injoignable : %s (%d ms)", path, page, reason, elapsed())
            open_circuit(f"injoignable : {reason}")
            raise TMDBUnavailable() from e
        logger.info("TMDB call %s page=%s -> 200 (%d ms)", path, page, elapsed())
        close_circuit()
        return data

    def discover_tv(self, filters, count=10, exclude_ids=(), max_pages=20):
        """Renvoie `count` séries de /discover/tv en ignorant `exclude_ids`.

        S'arrête au bout de TMDB_TOTAL_TIMEOUT secondes, même si TMDB répond lentement :
        renvoie alors les séries déjà trouvées (ou TMDBUnavailable s'il n'y en a aucune).
        """
        seen = set(exclude_ids)
        results = []
        deadline = time.monotonic() + settings.TMDB_TOTAL_TIMEOUT
        for page in range(1, max_pages + 1):
            if time.monotonic() > deadline:
                logger.warning(
                    "TMDB /discover/tv : budget de %s s dépassé à la page %d (%d séries trouvées)",
                    settings.TMDB_TOTAL_TIMEOUT, page, len(results),
                )
                if results:
                    return results
                raise TMDBUnavailable()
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
