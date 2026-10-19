import json
from datetime import date
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from tasks.forms import TaskForm
from tasks.models import Task
from tasks.tmdb import TMDBClient, TMDBError, normalize_show
from tasks import mcp as mcp_tools
from mcp_server import mcp_server


class WatchlistTestCase(TestCase):
    """Une seule watchlist, sans authentification."""

    def add(self, **fields):
        return Task.objects.create(**fields)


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


class TaskModelTest(WatchlistTestCase):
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


class TaskFormTest(WatchlistTestCase):
    """Tests du formulaire TaskForm"""

    def test_task_form_valid(self):
        form = TaskForm(data={"title": "Nouvelle série"})
        self.assertTrue(form.is_valid())

    def test_task_form_invalid_without_title(self):
        form = TaskForm(data={})
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)


class TMDBClientTest(TestCase):
    """Tests du connecteur TMDB (appels HTTP simulés)"""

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


class TaskViewsTest(WatchlistTestCase):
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
class TMDBViewsTest(WatchlistTestCase):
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


@override_settings(TMDB_API_TOKEN="tok")
@patch("tasks.tmdb.urlopen", side_effect=fake_tmdb_urlopen)
class DuplicatesTest(WatchlistTestCase):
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

    def test_database_rejects_duplicate_tmdb_id(self, urlopen):
        self.add(title="A", tmdb_id=1)
        with self.assertRaises(IntegrityError):
            self.add(title="B", tmdb_id=1)

    def test_manual_title_duplicate_is_rejected(self, urlopen):
        self.add(title="Dark")
        response = self.client.post("/", {"title": "  dark "}, follow=True)

        self.assertEqual(Task.objects.count(), 1)
        self.assertContains(response, "déjà dans la watchlist")


def fake_search_urlopen(request, timeout=None):
    """Simule /search/tv : deux séries, avec des champs bruts inutiles à la watchlist."""
    payload = {"page": 1, "total_pages": 1, "results": [
        {"id": 95396, "name": "Severance", "first_air_date": "2022-02-17", "overview": "Mark dirige une équipe…",
         "poster_path": "/sev.jpg", "vote_average": 8.4, "popularity": 120.5, "genre_ids": [18]},
        {"id": 1234, "name": "Severance (court-métrage)", "first_air_date": "", "overview": "",
         "poster_path": None, "vote_average": 0, "popularity": 0.1, "genre_ids": []},
    ]}
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(payload).encode()
    return response


class MCPToolsTest(TestCase):
    """Outils MCP (tasks/mcp.py) : même base que l'interface web."""

    async def test_tools_are_published(self):
        names = {tool.name for tool in await mcp_server.list_tools()}
        self.assertLessEqual(
            {"search_series", "list_series", "add_series", "delete_series", "mark_series_watched"}, names
        )

    async def test_list_series_in_web_order(self):
        await Task.objects.acreate(title="Lupin", complete=True)
        await Task.objects.acreate(title="Dark", tmdb_id=70523)

        series = await mcp_tools.list_series()

        self.assertEqual([(s["title"], s["watched"]) for s in series], [("Dark", False), ("Lupin", True)])
        self.assertEqual(series[0]["tmdb_id"], 70523)

    async def test_delete_series_is_reflected_on_web_page(self):
        task = await Task.objects.acreate(title="Dark")

        deleted = await mcp_tools.delete_series(task.id)

        self.assertEqual(deleted["title"], "Dark")
        response = await self.async_client.get(reverse("list"))
        self.assertNotContains(response, "Dark")

    async def test_mark_series_watched_is_reflected_on_web_page(self):
        task = await Task.objects.acreate(title="Dark")

        series = await mcp_tools.mark_series_watched(task.id)

        self.assertTrue(series["watched"])
        response = await self.async_client.get(reverse("list"))
        self.assertContains(response, "is-watched")

    async def test_unknown_id_raises_clear_error(self):
        for tool in (mcp_tools.delete_series, mcp_tools.mark_series_watched):
            with self.assertRaisesMessage(ValueError, "Aucune série avec l'id 999"):
                await tool(999)


@override_settings(TMDB_API_TOKEN="tok")
@patch("tasks.tmdb.urlopen", side_effect=fake_search_urlopen)
class MCPSearchTest(TestCase):
    """De la phrase à la série : search_series puis add_series, sans second appel à TMDB."""

    async def test_search_returns_fields_ready_for_add_series(self, urlopen):
        results = await mcp_tools.search_series("Severance")

        self.assertEqual(results[0], {
            "tmdb_id": 95396, "title": "Severance", "first_air_date": "2022-02-17",
            "overview": "Mark dirige une équipe…", "poster_path": "/sev.jpg", "vote_average": 8.4,
            "in_watchlist": False,
        })
        self.assertEqual(results[1]["first_air_date"], "")
        self.assertIn("/search/tv?", urlopen.call_args.args[0].full_url)
        self.assertIn("query=Severance", urlopen.call_args.args[0].full_url)

    async def test_search_then_add_shows_on_web_page(self, urlopen):
        found = (await mcp_tools.search_series("Severance"))[0]
        found.pop("in_watchlist")

        added = await mcp_tools.add_series(**found)

        self.assertEqual(urlopen.call_count, 1)
        task = await Task.objects.aget(id=added["id"])
        self.assertEqual(
            (task.title, task.tmdb_id, task.first_air_date, task.poster_path, task.vote_average),
            ("Severance", 95396, date(2022, 2, 17), "/sev.jpg", 8.4),
        )
        response = await self.async_client.get(reverse("list"))
        self.assertContains(response, "Severance")
        self.assertContains(response, "https://image.tmdb.org/t/p/w342/sev.jpg")
        self.assertTrue((await mcp_tools.search_series("Severance"))[0]["in_watchlist"])

    async def test_same_series_cannot_be_added_twice(self, urlopen):
        await mcp_tools.add_series(tmdb_id=95396, title="Severance")
        with self.assertRaisesMessage(ValueError, "déjà dans la watchlist"):
            await mcp_tools.add_series(tmdb_id=95396, title="Severance")

    async def test_add_series_rejects_blank_title_and_bad_date(self, urlopen):
        with self.assertRaisesMessage(ValueError, "Série invalide"):
            await mcp_tools.add_series(tmdb_id=1, title="   ")
        with self.assertRaisesMessage(ValueError, "first_air_date invalide"):
            await mcp_tools.add_series(tmdb_id=1, title="X", first_air_date="17/02/2022")
        self.assertEqual(await Task.objects.acount(), 0)

    async def test_tmdb_error_is_reported_to_the_agent(self, urlopen):
        urlopen.side_effect = URLError("down")
        with self.assertRaisesMessage(ValueError, "TMDB injoignable"):
            await mcp_tools.search_series("Severance")
