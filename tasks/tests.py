import json
from datetime import date
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from tasks.forms import TaskForm
from tasks.models import Task
from tasks.tmdb import CIRCUIT_KEY, PROBE_KEY, TMDBClient, TMDBError, TMDBUnavailable, normalize_show
from todo.request_id import RequestIdFilter, get_request_id


class LoggedInTestCase(TestCase):
    """Chaque test démarre avec un utilisateur connecté (self.user)."""

    def setUp(self):
        self.user = User.objects.create_user("alice", password="motdepasse-solide-42")
        self.client.force_login(self.user)

    def add(self, **fields):
        return Task.objects.create(user=self.user, **fields)


def fake_show(i, **extra):
    return {
        "tmdb_id": i,
        "title": f"Série {i}",
        "overview": "",
        "poster_path": f"/p{i}.jpg",
        "vote_average": 8.0,
        "first_air_date": date(2020, 1, 1),
        **extra,
    }


class TaskModelTest(LoggedInTestCase):
    """Tests liés au modèle Task (entrée de watchlist)"""

    def test_task_creation_defaults(self):
        task = self.add(title="Test série")

        self.assertEqual(task.title, "Test série")
        self.assertFalse(task.complete)
        self.assertIsNotNone(task.created)
        self.assertEqual(task.poster_url, "")

    def test_task_str_representation(self):
        task = self.add(title="Ma série")
        self.assertEqual(str(task), "Ma série")

    def test_poster_url(self):
        task = self.add(title="X", poster_path="/abc.jpg")
        self.assertEqual(task.poster_url, "https://image.tmdb.org/t/p/w342/abc.jpg")


class TaskFormTest(LoggedInTestCase):
    """Tests du formulaire TaskForm"""

    def test_task_form_valid(self):
        form = TaskForm(data={"title": "Nouvelle série"}, user=self.user)
        self.assertTrue(form.is_valid())

    def test_task_form_invalid_without_title(self):
        form = TaskForm(data={}, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)


@override_settings(TMDB_CACHE_TTL=0)
class TMDBClientTest(TestCase):
    """Tests du connecteur TMDB (appels HTTP simulés, cache désactivé)"""

    def _response(self, payload):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(payload).encode()
        return response

    def test_requires_credentials(self):
        with self.assertRaises(TMDBError):
            TMDBClient(token="", api_key="")

    def test_normalize_show(self):
        show = normalize_show({"id": 1, "name": "Dark", "first_air_date": "2017-12-01", "vote_average": 8.4})
        self.assertEqual(show["tmdb_id"], 1)
        self.assertEqual(show["title"], "Dark")
        self.assertEqual(show["first_air_date"], date(2017, 12, 1))
        self.assertEqual(normalize_show({"id": 2, "first_air_date": ""})["first_air_date"], None)

    @patch("tasks.tmdb.urlopen")
    def test_popular_on_netflix_sends_provider_filters(self, urlopen):
        urlopen.return_value = self._response({
            "total_pages": 1,
            "results": [{"id": i, "name": f"S{i}"} for i in range(15)],
        })
        client = TMDBClient(token="tok", region="FR")

        shows = client.popular_on("netflix", count=10, exclude_ids=[0, 1])

        self.assertEqual([s["tmdb_id"] for s in shows], list(range(2, 12)))
        request = urlopen.call_args.args[0]
        self.assertIn("with_watch_providers=8", request.full_url)
        self.assertIn("watch_region=FR", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer tok")

    @patch("tasks.tmdb.urlopen")
    def test_top_rated_sorts_by_vote(self, urlopen):
        urlopen.return_value = self._response({"total_pages": 1, "results": []})
        TMDBClient(token="tok").top_rated_on("apple-tv")

        url = urlopen.call_args.args[0].full_url
        self.assertIn("sort_by=vote_average.desc", url)
        self.assertIn("with_watch_providers=350", url)

    @patch("tasks.tmdb.urlopen")
    def test_by_genre_uses_api_key_fallback(self, urlopen):
        urlopen.return_value = self._response({"total_pages": 1, "results": []})
        TMDBClient(token="", api_key="key").by_genre(10759)

        url = urlopen.call_args.args[0].full_url
        self.assertIn("with_genres=10759", url)
        self.assertIn("api_key=key", url)

    def test_unknown_provider(self):
        with self.assertRaises(TMDBError):
            TMDBClient(token="tok").popular_on("disney")


@override_settings(TMDB_CACHE_TTL=60, TMDB_CIRCUIT_COOLDOWN=0)
class TMDBCacheTest(TestCase):
    """Les réponses TMDB sont mises en cache par requête, partagées entre utilisateurs."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def _response(self, ids, total_pages=1):
        return TMDBClientTest._response(self, {"total_pages": total_pages, "results": [{"id": i} for i in ids]})

    @patch("tasks.tmdb.urlopen")
    def test_same_request_hits_tmdb_once(self, urlopen):
        urlopen.side_effect = lambda *a, **kw: self._response(range(20))

        first = TMDBClient(token="tok").popular_on("netflix")
        second = TMDBClient(token="tok").popular_on("netflix")

        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(first, second)

    @patch("tasks.tmdb.urlopen")
    def test_cache_is_per_request_not_per_user(self, urlopen):
        """Deux utilisateurs aux watchlists différentes partagent la page en cache."""
        urlopen.side_effect = lambda *a, **kw: self._response(range(20))

        alice = TMDBClient(token="tok").popular_on("netflix", exclude_ids=[])
        bob = TMDBClient(token="tok").popular_on("netflix", exclude_ids=range(5))

        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual([s["tmdb_id"] for s in alice], list(range(10)))
        self.assertEqual([s["tmdb_id"] for s in bob], list(range(5, 15)))

    @patch("tasks.tmdb.urlopen", side_effect=lambda *a, **kw: fake_tmdb_urlopen(*a, **kw))
    def test_platforms_and_pages_are_cached_separately(self, urlopen):

        TMDBClient(token="tok").popular_on("netflix")
        TMDBClient(token="tok").popular_on("apple-tv")
        TMDBClient(token="tok").popular_on("netflix", exclude_ids=range(20))  # page 2

        self.assertEqual(urlopen.call_count, 3)

    @patch("tasks.tmdb.urlopen")
    def test_errors_are_not_cached(self, urlopen):
        urlopen.side_effect = HTTPError("https://api.themoviedb.org", 429, "Too Many Requests", {}, None)
        with self.assertRaises(TMDBError):
            TMDBClient(token="tok").popular_on("netflix")

        urlopen.side_effect = lambda *a, **kw: self._response(range(20))
        self.assertEqual(len(TMDBClient(token="tok").popular_on("netflix")), 10)
        self.assertEqual(urlopen.call_count, 2)


def tmdb_ok(*args, **kwargs):
    return fake_tmdb_urlopen(*args, **kwargs)


@override_settings(TMDB_CACHE_TTL=0, TMDB_CIRCUIT_COOLDOWN=30)
class TMDBResilienceTest(TestCase):
    """TMDB en panne : erreur claire et rapide, disjoncteur, rétablissement automatique."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @patch("tasks.tmdb.urlopen", side_effect=URLError("Name or service not known"))
    def test_unreachable_raises_clear_error_and_opens_circuit(self, urlopen):
        with self.assertRaises(TMDBUnavailable) as ctx:
            TMDBClient(token="tok").popular_on("netflix")

        self.assertIn("momentanément indisponible", str(ctx.exception))
        self.assertIsNotNone(cache.get(CIRCUIT_KEY))

    @patch("tasks.tmdb.urlopen", side_effect=TimeoutError("timed out"))
    def test_timeout_is_unavailable(self, urlopen):
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("netflix")

    @patch("tasks.tmdb.urlopen")
    def test_open_circuit_skips_tmdb_then_recovers(self, urlopen):
        urlopen.side_effect = URLError("down")
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("netflix")

        # Disjoncteur ouvert : TMDB n'est plus appelé du tout.
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("apple-tv")
        self.assertEqual(urlopen.call_count, 1)

        # Fin du délai (expiration de la clé) et TMDB revenu : ça remarche tout seul.
        cache.delete(CIRCUIT_KEY)
        urlopen.side_effect = tmdb_ok
        self.assertEqual(len(TMDBClient(token="tok").popular_on("netflix")), 10)

    @patch("tasks.tmdb.urlopen")
    def test_half_open_lets_a_single_request_probe_tmdb(self, urlopen):
        urlopen.side_effect = URLError("down")
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("netflix")
        cache.delete(CIRCUIT_KEY)  # fin du délai : semi-ouvert

        # Une autre requête est déjà en train de tester TMDB : celle-ci échoue sans appeler TMDB.
        cache.add(PROBE_KEY, 1, 5)
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("netflix")
        self.assertEqual(urlopen.call_count, 1)

        # La sonde a fini (clé expirée) : la requête suivante teste TMDB, revenu, et referme le disjoncteur.
        cache.delete(PROBE_KEY)
        urlopen.side_effect = tmdb_ok
        with self.assertLogs("tasks.tmdb", "INFO") as logs:
            TMDBClient(token="tok").popular_on("netflix")
            TMDBClient(token="tok").popular_on("apple-tv")
        self.assertIn("disjoncteur refermé", " ".join(logs.output))
        self.assertEqual(urlopen.call_count, 3)

    @patch("tasks.tmdb.urlopen")
    def test_rate_limit_and_server_errors_open_circuit(self, urlopen):
        for code in (429, 503):
            cache.clear()
            urlopen.side_effect = HTTPError("https://api.themoviedb.org", code, "err", {}, None)
            with self.assertRaises(TMDBUnavailable):
                TMDBClient(token="tok").popular_on("netflix")
            self.assertIsNotNone(cache.get(CIRCUIT_KEY))

    @patch("tasks.tmdb.urlopen", side_effect=HTTPError("https://api.themoviedb.org", 401, "err", {}, None))
    def test_client_error_does_not_open_circuit(self, urlopen):
        with self.assertRaises(TMDBError) as ctx:
            TMDBClient(token="tok").popular_on("netflix")

        self.assertNotIsInstance(ctx.exception, TMDBUnavailable)
        self.assertIsNone(cache.get(CIRCUIT_KEY))

    @override_settings(TMDB_BASE_URL="https://tmdb.example.test/3/")
    @patch("tasks.tmdb.urlopen", side_effect=tmdb_ok)
    def test_base_url_is_configurable(self, urlopen):
        TMDBClient(token="tok").popular_on("netflix")
        self.assertTrue(urlopen.call_args.args[0].full_url.startswith("https://tmdb.example.test/3/discover/tv?"))

    @override_settings(TMDB_TIMEOUT=2)
    @patch("tasks.tmdb.urlopen", side_effect=tmdb_ok)
    def test_every_call_has_a_timeout(self, urlopen):
        TMDBClient(token="tok").popular_on("netflix")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 2)

    @override_settings(TMDB_TOTAL_TIMEOUT=0)
    @patch("tasks.tmdb.urlopen", side_effect=tmdb_ok)
    def test_total_budget_exceeded(self, urlopen):
        with self.assertRaises(TMDBUnavailable):
            TMDBClient(token="tok").popular_on("netflix")
        urlopen.assert_not_called()

    @override_settings(TMDB_CACHE_TTL=60)
    @patch("tasks.tmdb.urlopen", side_effect=tmdb_ok)
    def test_cached_pages_still_served_while_tmdb_is_down(self, urlopen):
        TMDBClient(token="tok").popular_on("netflix")
        urlopen.side_effect = URLError("down")

        self.assertEqual(len(TMDBClient(token="tok").popular_on("netflix")), 10)


@override_settings(TMDB_API_TOKEN="tok", TMDB_CACHE_TTL=0, TMDB_CIRCUIT_COOLDOWN=30)
@patch("tasks.tmdb.urlopen", side_effect=URLError("Name or service not known"))
class TMDBOutageViewsTest(LoggedInTestCase):
    """TMDB en panne : l'application reste utilisable."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.add(title="Série déjà là")

    def test_watchlist_still_works(self, urlopen):
        response = self.client.get(reverse("list"))
        self.assertContains(response, "Série déjà là")
        urlopen.assert_not_called()

    def test_add_button_shows_clear_message(self, urlopen):
        response = self.client.post(reverse("add_from_provider", args=["netflix"]), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "momentanément indisponible")
        self.assertContains(response, "Série déjà là")
        self.assertEqual(Task.objects.count(), 1)

    def test_api_returns_503_with_retry_after(self, urlopen):
        response = self.client.get(reverse("api_series", args=["top-netflix"]))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "30")
        self.assertIn("indisponible", response.json()["error"])


class RequestIdTest(LoggedInTestCase):
    """L'identifiant de requête de nginx (X-Request-ID) se retrouve dans les logs de l'app."""

    @override_settings(TMDB_API_TOKEN="tok", TMDB_CACHE_TTL=0)
    @patch("tasks.tmdb.urlopen", side_effect=lambda *a, **kw: fake_tmdb_urlopen(*a, **kw))
    def test_request_id_from_nginx_is_logged_and_returned(self, urlopen):
        filter_ = RequestIdFilter()
        seen = []
        with patch("tasks.tmdb.logger.info", side_effect=lambda *args: seen.append(get_request_id())):
            response = self.client.post(
                reverse("add_from_provider", args=["netflix"]), headers={"X-Request-ID": "abc123"}
            )

        self.assertEqual(response["X-Request-ID"], "abc123")
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"abc123"})
        # Hors requête, plus d'identifiant.
        record = MagicMock()
        filter_.filter(record)
        self.assertEqual(record.request_id, "-")

    def test_invalid_request_id_is_replaced(self):
        response = self.client.get(reverse("list"), headers={"X-Request-ID": "x y injecté"})
        self.assertRegex(response["X-Request-ID"], r"^[0-9a-f]{32}$")


class TaskViewsTest(LoggedInTestCase):
    """Tests des vues"""

    def setUp(self):
        super().setUp()
        self.task = self.add(title="Série initiale")

    def test_index_view_lists_watchlist_and_buttons(self):
        response = self.client.get(reverse("list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Série initiale")
        self.assertContains(response, "Ajouter 10 séries Netflix à ma watchlist")
        self.assertContains(response, "Ajouter 10 séries Amazon Prime Video à ma watchlist")
        self.assertContains(response, "Ajouter 10 séries Apple TV à ma watchlist")

    def test_create_task_via_post(self):
        response = self.client.post("/", {"title": "Série POST"})

        self.assertEqual(Task.objects.count(), 2)
        self.assertRedirects(response, "/")

    def test_toggle_watched(self):
        response = self.client.post(reverse("toggle_watched", args=[self.task.id]))

        self.task.refresh_from_db()
        self.assertTrue(self.task.complete)
        self.assertRedirects(response, "/")

    def test_delete_task_get(self):
        response = self.client.get(reverse("delete", args=[self.task.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Série initiale")

    def test_delete_task_post(self):
        response = self.client.post(reverse("delete", args=[self.task.id]))

        self.assertEqual(Task.objects.count(), 0)
        self.assertRedirects(response, "/")

    def test_delete_unknown_task_returns_404(self):
        response = self.client.get(reverse("delete", args=[999]))
        self.assertEqual(response.status_code, 404)


@patch("tasks.views.TMDBClient")
class TMDBViewsTest(LoggedInTestCase):
    """Tests des vues qui appellent TMDB (client simulé)"""

    def test_add_10_netflix_series(self, client_cls):
        client_cls.return_value.popular_on.return_value = [fake_show(i) for i in range(10)]

        response = self.client.post(reverse("add_from_provider", args=["netflix"]))

        self.assertRedirects(response, "/")
        self.assertEqual(Task.objects.filter(provider="Netflix").count(), 10)
        client_cls.return_value.popular_on.assert_called_once()
        self.assertEqual(client_cls.return_value.popular_on.call_args.args[0], "netflix")

    def test_add_excludes_series_already_in_watchlist(self, client_cls):
        self.add(title="Déjà là", tmdb_id=42)
        client_cls.return_value.popular_on.return_value = []

        self.client.post(reverse("add_from_provider", args=["amazon-prime"]))

        kwargs = client_cls.return_value.popular_on.call_args.kwargs
        self.assertIn(42, list(kwargs["exclude_ids"]))

    def test_add_from_provider_requires_post(self, client_cls):
        response = self.client.get(reverse("add_from_provider", args=["apple-tv"]))
        self.assertEqual(response.status_code, 405)

    def test_add_from_unknown_provider(self, client_cls):
        response = self.client.post(reverse("add_from_provider", args=["disney"]))
        self.assertEqual(response.status_code, 404)

    def test_add_from_provider_tmdb_error(self, client_cls):
        client_cls.return_value.popular_on.side_effect = TMDBError("boom")

        response = self.client.post(reverse("add_from_provider", args=["netflix"]), follow=True)

        self.assertContains(response, "boom")
        self.assertEqual(Task.objects.count(), 0)

    def test_add_single_series(self, client_cls):
        client_cls.return_value.tv_details.return_value = fake_show(7)

        self.client.post(reverse("add_series", args=[7]))
        self.client.post(reverse("add_series", args=[7]))

        self.assertEqual(Task.objects.filter(tmdb_id=7).count(), 1)
        client_cls.return_value.tv_details.assert_called_once_with(7)

    def test_api_action_adventure(self, client_cls):
        client_cls.return_value.by_genre.return_value = [fake_show(i) for i in range(10)]

        response = self.client.get(reverse("api_series", args=["action-adventure"]))

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["count"], 10)
        self.assertEqual(data["category"], "Action & Adventure")
        client_cls.return_value.by_genre.assert_called_once_with(10759)

    def test_api_top_rated_each_provider(self, client_cls):
        client_cls.return_value.top_rated_on.return_value = [fake_show(1)]
        for slug, provider in [
            ("top-netflix", "netflix"),
            ("top-amazon-prime", "amazon-prime"),
            ("top-apple-tv", "apple-tv"),
        ]:
            response = self.client.get(reverse("api_series", args=[slug]))
            self.assertEqual(response.status_code, 200)
            client_cls.return_value.top_rated_on.assert_called_with(provider)

    def test_api_unknown_category(self, client_cls):
        response = self.client.get(reverse("api_series", args=["nope"]))
        self.assertEqual(response.status_code, 404)

    def test_api_tmdb_error(self, client_cls):
        client_cls.return_value.by_genre.side_effect = TMDBError("boom")
        response = self.client.get(reverse("api_series", args=["action-adventure"]))
        self.assertEqual(response.status_code, 502)

    def test_explore_page(self, client_cls):
        self.add(title="Série 1", tmdb_id=1)
        client_cls.return_value.top_rated_on.return_value = [fake_show(1), fake_show(2)]

        response = self.client.get(reverse("explore", args=["top-netflix"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Série 2")
        self.assertContains(response, "Déjà dans la watchlist")


def fake_tmdb_urlopen(request, timeout=None):
    """Simule /discover/tv : 5 pages de 20 séries, IDs 0 à 99 triés par popularité."""
    from urllib.parse import parse_qs, urlparse

    page = int(parse_qs(urlparse(request.full_url).query)["page"][0])
    ids = range((page - 1) * 20, page * 20)
    payload = {"page": page, "total_pages": 5, "results": [{"id": i, "name": f"Série {i}"} for i in ids]}
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(payload).encode()
    return response


@override_settings(TMDB_API_TOKEN="tok", TMDB_CACHE_TTL=0)
@patch("tasks.tmdb.urlopen", side_effect=fake_tmdb_urlopen)
class DuplicatesTest(LoggedInTestCase):
    """Une même série (même ID TMDB) ne doit jamais être créée deux fois."""

    def click(self, provider):
        return self.client.post(reverse("add_from_provider", args=[provider]))

    def test_two_clicks_give_20_different_series(self, urlopen):
        self.click("netflix")
        self.click("netflix")

        self.assertEqual(Task.objects.count(), 20)
        ids = list(Task.objects.values_list("tmdb_id", flat=True))
        self.assertEqual(len(set(ids)), 20)

    def test_series_already_added_from_another_provider_is_skipped(self, urlopen):
        self.click("amazon-prime")
        self.click("netflix")

        self.assertEqual(Task.objects.count(), 20)
        self.assertEqual(Task.objects.values("tmdb_id").distinct().count(), 20)

    def test_warns_when_tmdb_runs_out_of_series(self, urlopen):
        for _ in range(10):
            self.click("apple-tv")
        response = self.client.post(reverse("add_from_provider", args=["apple-tv"]), follow=True)

        self.assertEqual(Task.objects.count(), 100)
        self.assertContains(response, "Seulement 0 nouvelles séries")

    def test_same_series_allowed_for_two_users(self, urlopen):
        bob = User.objects.create_user("bob", password="motdepasse-solide-42")
        self.add(title="A", tmdb_id=1)
        Task.objects.create(user=bob, title="A", tmdb_id=1)
        self.assertEqual(Task.objects.filter(tmdb_id=1).count(), 2)

    def test_database_rejects_duplicate_tmdb_id(self, urlopen):
        self.add(title="A", tmdb_id=1)
        with self.assertRaises(IntegrityError):
            self.add(title="B", tmdb_id=1)

    def test_manual_title_duplicate_is_rejected(self, urlopen):
        self.add(title="Dark")
        response = self.client.post("/", {"title": "  dark "}, follow=True)

        self.assertEqual(Task.objects.count(), 1)
        self.assertContains(response, "déjà dans la watchlist")


class AuthTest(TestCase):
    """Connexion, déconnexion, création de compte"""

    PASSWORD = "motdepasse-solide-42"

    def test_anonymous_is_redirected_to_login(self):
        for url in [
            reverse("list"),
            reverse("explore", args=["top-netflix"]),
            reverse("api_series", args=["action-adventure"]),
            reverse("delete", args=[1]),
        ]:
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('login')}?next={url}", fetch_redirect_response=False)

    def test_anonymous_post_is_redirected_to_login(self):
        response = self.client.post(reverse("add_from_provider", args=["netflix"]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))
        self.assertEqual(Task.objects.count(), 0)

    def test_login_page(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Créer un compte")

    def test_login_then_redirect_to_watchlist(self):
        User.objects.create_user("alice", password=self.PASSWORD)
        response = self.client.post(reverse("login"), {"username": "alice", "password": self.PASSWORD})
        self.assertRedirects(response, reverse("list"))

    def test_login_wrong_password(self):
        User.objects.create_user("alice", password=self.PASSWORD)
        response = self.client.post(reverse("login"), {"username": "alice", "password": "faux"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout(self):
        user = User.objects.create_user("alice", password=self.PASSWORD)
        self.client.force_login(user)

        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.get(reverse("list")).status_code, 302)

    def test_signup_creates_account_and_logs_in(self):
        response = self.client.post(reverse("signup"), {
            "username": "nouveau",
            "password1": self.PASSWORD,
            "password2": self.PASSWORD,
        })

        self.assertRedirects(response, reverse("list"))
        user = User.objects.get(username="nouveau")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.id)

    def test_signup_rejects_mismatched_passwords(self):
        response = self.client.post(reverse("signup"), {
            "username": "nouveau",
            "password1": self.PASSWORD,
            "password2": "autre-chose-99",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="nouveau").exists())


class WatchlistIsolationTest(LoggedInTestCase):
    """Chaque utilisateur ne voit et ne modifie que sa propre watchlist"""

    def setUp(self):
        super().setUp()
        self.bob = User.objects.create_user("bob", password="motdepasse-solide-42")
        self.bob_task = Task.objects.create(user=self.bob, title="Série de Bob", tmdb_id=5)
        self.add(title="Série d'Alice")

    def test_index_only_shows_own_watchlist(self):
        response = self.client.get(reverse("list"))
        self.assertContains(response, "Série d&#x27;Alice")
        self.assertNotContains(response, "Série de Bob")

    def test_cannot_toggle_other_users_series(self):
        response = self.client.post(reverse("toggle_watched", args=[self.bob_task.id]))
        self.assertEqual(response.status_code, 404)
        self.bob_task.refresh_from_db()
        self.assertFalse(self.bob_task.complete)

    def test_cannot_delete_other_users_series(self):
        response = self.client.post(reverse("delete", args=[self.bob_task.id]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Task.objects.filter(id=self.bob_task.id).exists())

    @patch("tasks.views.TMDBClient")
    def test_other_users_series_not_excluded_from_my_additions(self, client_cls):
        client_cls.return_value.popular_on.return_value = []
        self.client.post(reverse("add_from_provider", args=["netflix"]))

        exclude_ids = client_cls.return_value.popular_on.call_args.kwargs["exclude_ids"]
        self.assertNotIn(5, exclude_ids)

    def test_manual_title_of_other_user_is_allowed(self):
        self.client.post("/", {"title": "Série de Bob"})
        self.assertTrue(self.user.watchlist.filter(title="Série de Bob").exists())
