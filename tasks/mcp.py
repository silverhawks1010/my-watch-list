"""Outils MCP de la watchlist, publiés sur /mcp par django-mcp-server.

Ce module est chargé automatiquement (autodiscover des modules « mcp » des apps installées).
La docstring de chaque outil devient sa description pour le client MCP. Les outils utilisent
la même base de données que l'interface web : toute modification y est visible immédiatement.

« Ajoute Severance à ma watchlist » = search_series("Severance"), puis add_series avec les
champs du résultat choisi : les clés renvoyées par la recherche sont exactement les paramètres
d'add_series, sans second appel à TMDB.
"""
from datetime import date

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from mcp_server import mcp_server as mcp

from .models import Task
from .tmdb import TMDBClient, TMDBError


def _as_dict(task):
	return {
		'id': task.id,
		'title': task.title,
		'watched': task.complete,
		'tmdb_id': task.tmdb_id,
		'first_air_date': task.first_air_date.isoformat() if task.first_air_date else None,
		'provider': task.provider,
	}


async def _get_series(series_id):
	try:
		return await Task.objects.aget(id=series_id)
	except Task.DoesNotExist:
		raise ValueError(f"Aucune série avec l'id {series_id} dans la watchlist.") from None


@mcp.tool()
async def search_series(query: str) -> list[dict]:
	"""Cherche des séries sur TMDB par titre (10 résultats au plus, les plus pertinents d'abord).

	Chaque résultat contient tmdb_id, title, first_air_date, overview, poster_path et
	vote_average : passe-les tels quels à add_series pour ajouter la série choisie.
	in_watchlist indique si la série y est déjà. La date et le résumé permettent de
	distinguer des séries homonymes.
	"""
	try:
		shows = await sync_to_async(TMDBClient().search_tv)(query)
	except TMDBError as e:
		raise ValueError(str(e)) from None

	ids = [show['tmdb_id'] for show in shows]
	in_watchlist = {i async for i in Task.objects.filter(tmdb_id__in=ids).values_list('tmdb_id', flat=True)}
	return [
		{
			**show,
			'first_air_date': show['first_air_date'].isoformat() if show['first_air_date'] else '',
			'in_watchlist': show['tmdb_id'] in in_watchlist,
		}
		for show in shows
	]


@mcp.tool()
async def list_series() -> list[dict]:
	"""Liste les séries de la watchlist (id, titre, vue ou non), dans l'ordre de l'interface web :
	les séries pas encore vues d'abord, puis les plus récemment ajoutées."""
	return [_as_dict(task) async for task in Task.objects.all()]


@mcp.tool()
async def add_series(
	tmdb_id: int,
	title: str,
	first_air_date: str = '',
	overview: str = '',
	poster_path: str = '',
	vote_average: float | None = None,
) -> dict:
	"""Ajoute à la watchlist une série trouvée avec search_series : passe tous les champs du
	résultat choisi (tmdb_id, title, first_air_date, overview, poster_path, vote_average).
	Renvoie la série ajoutée, avec son id dans la watchlist."""
	if await Task.objects.filter(tmdb_id=tmdb_id).aexists():
		raise ValueError(f"« {title} » (tmdb_id {tmdb_id}) est déjà dans la watchlist.")
	try:
		air_date = date.fromisoformat(first_air_date) if first_air_date else None
	except ValueError:
		raise ValueError(f"first_air_date invalide : {first_air_date!r} (format attendu AAAA-MM-JJ).") from None

	task = Task(
		tmdb_id=tmdb_id, title=title.strip(), first_air_date=air_date,
		overview=overview, poster_path=poster_path, vote_average=vote_average,
	)
	try:
		await sync_to_async(task.full_clean)()
	except ValidationError as e:
		raise ValueError(f"Série invalide : {' '.join(e.messages)}") from None
	await task.asave()
	return _as_dict(task)


@mcp.tool()
async def delete_series(series_id: int) -> dict:
	"""Supprime de la watchlist la série dont l'id (celui de list_series) est donné.
	Renvoie la série supprimée."""
	task = await _get_series(series_id)
	deleted = _as_dict(task)
	await task.adelete()
	return deleted


@mcp.tool()
async def mark_series_watched(series_id: int) -> dict:
	"""Marque comme vue la série dont l'id (celui de list_series) est donné.
	Renvoie la série mise à jour."""
	task = await _get_series(series_id)
	task.complete = True
	await task.asave(update_fields=['complete'])
	return _as_dict(task)
