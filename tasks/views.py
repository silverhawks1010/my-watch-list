from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .forms import TaskForm
from .models import Task
from .tmdb import GENRE_ACTION_ADVENTURE, PROVIDERS, TMDBClient, TMDBError

# Listes de séries consultables (page "Explorer" et API JSON).
CATEGORIES = {
	'action-adventure': {
		'label': 'Action & Adventure',
		'fetch': lambda client: client.by_genre(GENRE_ACTION_ADVENTURE),
	},
	'top-netflix': {
		'label': 'Les mieux notées sur Netflix',
		'fetch': lambda client: client.top_rated_on('netflix'),
	},
	'top-amazon-prime': {
		'label': 'Les mieux notées sur Amazon Prime Video',
		'fetch': lambda client: client.top_rated_on('amazon-prime'),
	},
	'top-apple-tv': {
		'label': 'Les mieux notées sur Apple TV',
		'fetch': lambda client: client.top_rated_on('apple-tv'),
	},
}


def _get_category(category):
	if category not in CATEGORIES:
		raise Http404("Catégorie inconnue")
	return CATEGORIES[category]


def _tmdb_ids():
	return set(Task.objects.exclude(tmdb_id=None).values_list('tmdb_id', flat=True))


def index(request):
	form = TaskForm()

	if request.method == 'POST':
		form = TaskForm(request.POST)
		if form.is_valid():
			form.save()
		else:
			for error in form.errors.get('title', []):
				messages.error(request, error)
		return redirect('/')

	context = {
		'tasks': Task.objects.all(),
		'form': form,
		'providers': PROVIDERS,
		'categories': CATEGORIES,
	}
	return render(request, 'tasks/list.html', context)


@require_POST
def addFromProvider(request, provider):
	if provider not in PROVIDERS:
		raise Http404("Plateforme inconnue")
	name = PROVIDERS[provider]['name']

	try:
		shows = TMDBClient().popular_on(provider, count=10, exclude_ids=_tmdb_ids())
	except TMDBError as e:
		messages.error(request, str(e))
		return redirect('/')

	# Les séries déjà présentes sont exclues en amont ; ignore_conflicts s'appuie en plus
	# sur la contrainte d'unicité de tmdb_id si deux ajouts ont lieu en même temps.
	Task.objects.bulk_create(
		[Task(provider=name, **show) for show in shows],
		ignore_conflicts=True,
	)
	if len(shows) < 10:
		messages.warning(request, f"Seulement {len(shows)} nouvelles séries {name} trouvées.")
	else:
		messages.success(request, f"{len(shows)} séries {name} ajoutées à la watchlist.")
	return redirect('/')


@require_POST
def addSeries(request, tmdb_id):
	if Task.objects.filter(tmdb_id=tmdb_id).exists():
		messages.info(request, "Cette série est déjà dans la watchlist.")
	else:
		try:
			show = TMDBClient().tv_details(tmdb_id)
		except TMDBError as e:
			messages.error(request, str(e))
		else:
			Task.objects.create(**show)
			messages.success(request, f"« {show['title']} » ajoutée à la watchlist.")
	return redirect(request.POST.get('next') or '/')


@require_GET
def explore(request, category):
	cat = _get_category(category)
	try:
		shows = cat['fetch'](TMDBClient())
	except TMDBError as e:
		messages.error(request, str(e))
		return redirect('/')

	in_watchlist = _tmdb_ids()
	for show in shows:
		show['in_watchlist'] = show['tmdb_id'] in in_watchlist
		if show['poster_path']:
			show['poster_url'] = f"https://image.tmdb.org/t/p/w342{show['poster_path']}"

	context = {'label': cat['label'], 'shows': shows, 'categories': CATEGORIES, 'current': category}
	return render(request, 'tasks/explore.html', context)


@require_GET
def apiSeries(request, category):
	cat = _get_category(category)
	try:
		shows = cat['fetch'](TMDBClient())
	except TMDBError as e:
		return JsonResponse({'error': str(e)}, status=502)
	return JsonResponse({'category': cat['label'], 'count': len(shows), 'results': shows})


@require_POST
def toggleWatched(request, pk):
	task = get_object_or_404(Task, id=pk)
	task.complete = not task.complete
	task.save(update_fields=['complete'])
	return redirect('/')


def deleteTask(request, pk):
	item = get_object_or_404(Task, id=pk)

	if request.method == "POST":
		item.delete()
		return redirect('/')

	context = {'item': item}
	return render(request, 'tasks/delete.html', context)
