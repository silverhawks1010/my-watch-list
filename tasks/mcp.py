"""Outils MCP de la watchlist, publiés sur /mcp par django-mcp-server.

Ce module est chargé automatiquement (autodiscover des modules « mcp » des apps installées).
Les outils utilisent la même base de données que l'interface web.

Le client est un modèle de langage : le nom, la docstring (devenue la description) et les
paramètres de chaque outil sont la seule documentation qu'il lit. D'où :
- des noms qui disent quoi et où (TMDB ou watchlist) ;
- deux identifiants qu'on ne peut pas confondre : tmdb_id (catalogue) et watchlist_id (entrée) ;
- des retours qui préparent la suite du dialogue (ids, compteurs, indices) ;
- des erreurs en phrases qui disent quoi faire ensuite, jamais un traceback.
"""
import functools
import logging

from asgiref.sync import sync_to_async
from mcp_server import mcp_server as mcp

from .models import Task
from .tmdb import TMDBClient, TMDBError, TMDBNotFound

logger = logging.getLogger(__name__)

OVERVIEW_MAX = 300


class ToolError(Exception):
	"""Erreur attendue : son message est renvoyé tel quel au modèle."""


def agent_errors(tool):
	"""Toute erreur devient un message lisible : jamais de traceback renvoyé au modèle."""
	@functools.wraps(tool)
	async def wrapper(*args, **kwargs):
		try:
			return await tool(*args, **kwargs)
		except ToolError:
			raise
		except TMDBError as e:
			logger.warning("Outil %s : erreur TMDB : %s", tool.__name__, e)
			raise ToolError(f"TMDB ne répond pas correctement ({e}). Réessaie dans quelques instants.") from None
		except Exception:
			logger.exception("Outil %s : erreur inattendue", tool.__name__)
			raise ToolError(
				"Erreur interne de la watchlist, l'opération n'a pas été effectuée. "
				"Signale-le à l'utilisateur ; ne réessaie pas en boucle."
			) from None
	return wrapper


def _entry(task):
	"""Une entrée de la watchlist, telle que la voit le modèle."""
	return {
		'watchlist_id': task.id,
		'tmdb_id': task.tmdb_id,
		'title': task.title,
		'year': task.first_air_date.year if task.first_air_date else None,
		'watched': task.complete,
	}


async def _get_entry(watchlist_id):
	try:
		return await Task.objects.aget(id=watchlist_id)
	except Task.DoesNotExist:
		raise ToolError(
			f"Aucune série avec le watchlist_id {watchlist_id}. Appelle list_watchlist pour "
			"connaître les watchlist_id existants (un tmdb_id n'est pas un watchlist_id)."
		) from None


def _shorten(text):
	return text if len(text) <= OVERVIEW_MAX else text[:OVERVIEW_MAX].rsplit(' ', 1)[0] + '…'


@mcp.tool()
@agent_errors
async def search_tmdb_series(title: str) -> dict:
	"""Cherche des séries par leur TITRE dans le catalogue TMDB (10 résultats au plus,
	dans l'ordre de pertinence du titre). Ne sait pas chercher par thème, genre ou acteur.

	Si l'utilisateur décrit une série au lieu de la nommer (« la série avec les dragons »),
	déduis les titres probables et cherche-les un par un. Pour choisir entre homonymes,
	compare l'année, le résumé et vote_count (une note sur peu de votes n'est pas fiable) ;
	s'il reste plusieurs candidats plausibles, propose-les à l'utilisateur au lieu de choisir.

	Chaque résultat donne le tmdb_id à passer à add_series_to_watchlist, et in_watchlist
	(avec watchlist_id) si la série est déjà dans la watchlist.
	"""
	query = title.strip()
	if not query:
		raise ToolError("Le titre à chercher est vide.")
	shows = await sync_to_async(TMDBClient().search_tv)(query)

	ids = [show['id'] for show in shows]
	in_watchlist = {
		tmdb_id: watchlist_id
		async for tmdb_id, watchlist_id in Task.objects.filter(tmdb_id__in=ids).values_list('tmdb_id', 'id')
	}
	results = [
		{
			'tmdb_id': show['id'],
			'title': show.get('name') or show.get('original_name') or '',
			'original_title': show.get('original_name') or '',
			'year': int(show['first_air_date'][:4]) if show.get('first_air_date') else None,
			'overview': _shorten(show.get('overview') or ''),
			'vote_average': show.get('vote_average'),
			'vote_count': show.get('vote_count'),
			'in_watchlist': show['id'] in in_watchlist,
			'watchlist_id': in_watchlist.get(show['id']),
		}
		for show in shows
	]
	response = {'query': query, 'results': results}
	if not results:
		response['hint'] = (
			"Aucune série TMDB ne porte ce titre. Essaie une autre orthographe, le titre original "
			"(souvent anglais) ou demande le titre exact à l'utilisateur."
		)
	return response


@mcp.tool()
@agent_errors
async def add_series_to_watchlist(tmdb_id: int) -> dict:
	"""Ajoute à la watchlist la série TMDB dont le tmdb_id est donné : titre, date, résumé,
	affiche et note sont récupérés sur TMDB. Le tmdb_id doit venir d'un résultat de
	search_tmdb_series : n'en invente jamais un.

	Renvoie l'entrée créée (avec son watchlist_id) et la taille de la watchlist.
	"""
	existing = await Task.objects.filter(tmdb_id=tmdb_id).afirst()
	if existing:
		raise ToolError(
			f"« {existing.title} » est déjà dans la watchlist (watchlist_id {existing.id}) : rien à ajouter."
		)
	try:
		show = await sync_to_async(TMDBClient().tv_details)(tmdb_id)
	except TMDBNotFound:
		raise ToolError(
			f"Aucune série n'a le tmdb_id {tmdb_id} sur TMDB. Si l'utilisateur a donné un titre, "
			"cherche-le avec search_tmdb_series ; sinon demande-lui le titre de la série."
		) from None

	task = await Task.objects.acreate(**show)
	return {'added': _entry(task), 'watchlist_size': await Task.objects.acount()}


@mcp.tool()
@agent_errors
async def list_watchlist() -> dict:
	"""Liste toutes les séries de la watchlist, dans l'ordre de l'interface web (non vues
	d'abord, puis les plus récemment ajoutées), avec leur watchlist_id, à utiliser pour
	mark_series_as_watched et remove_series_from_watchlist.
	"""
	series = [_entry(task) async for task in Task.objects.all()]
	return {
		'count': len(series),
		'unwatched_count': sum(not s['watched'] for s in series),
		'series': series,
	}


@mcp.tool()
@agent_errors
async def mark_series_as_watched(watchlist_id: int) -> dict:
	"""Marque comme vue UNE série de la watchlist, désignée par son watchlist_id
	(donné par list_watchlist, à ne pas confondre avec le tmdb_id). Renvoie l'entrée à jour."""
	task = await _get_entry(watchlist_id)
	if task.complete:
		return {'series': _entry(task), 'message': f"« {task.title} » était déjà marquée comme vue."}
	task.complete = True
	await task.asave(update_fields=['complete'])
	return {'series': _entry(task), 'message': f"« {task.title} » est marquée comme vue."}


@mcp.tool()
@agent_errors
async def remove_series_from_watchlist(watchlist_id: int) -> dict:
	"""Retire définitivement UNE série de la watchlist, désignée par son watchlist_id
	(donné par list_watchlist, à ne pas confondre avec le tmdb_id).

	Action irréversible : si l'utilisateur demande d'en retirer plusieurs ou de « tout
	supprimer », liste d'abord les séries concernées et attends sa confirmation explicite
	avant le premier appel. Renvoie la série retirée et le nombre de séries restantes.
	"""
	task = await _get_entry(watchlist_id)
	removed = _entry(task)
	await task.adelete()
	return {'removed': removed, 'remaining_count': await Task.objects.acount()}
