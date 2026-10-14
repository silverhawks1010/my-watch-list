"""Scénario de charge avec TMDB (J2 - exercice 4).

Même parcours que locustfile.py, mais les utilisateurs cliquent massivement sur les boutons
« Ajouter 10 séries » (Netflix, Amazon Prime Video, Apple TV) : chaque clic appelle TMDB
(/discover/tv, une ou plusieurs pages selon les séries déjà présentes dans la watchlist).

ATTENTION : TMDB limite le débit par IP et toute la salle partage probablement la même IP.
Garder des charges raisonnables (quelques dizaines d'utilisateurs, quelques minutes).
https://developer.themoviedb.org/docs/rate-limiting

Lancer : locust -f loadtest/locustfile_tmdb.py --host http://127.0.0.1:8080
"""
import random
import re

from locust import task

# Import du module (et non de la classe) : sinon Locust lancerait aussi WatchListUser.
import locustfile as base

PROVIDERS = ['netflix', 'amazon-prime', 'apple-tv']
# Premier message affiché après la redirection : <li class="message message-success">…</li>
MESSAGE_RE = re.compile(r'class="message message-(\w+)">([^<]*)<')


class TMDBWatchListUser(base.WatchListUser):

	@task(6)
	def add_10_series(self):
		provider = random.choice(PROVIDERS)
		with self.client.post(
			f'/watchlist/add/{provider}/',
			data={'csrfmiddlewaretoken': self.csrf()},
			name=f'POST /watchlist/add/{provider}/',
			catch_response=True,
		) as resp:
			# La vue redirige toujours vers la watchlist, avec un message : le code HTTP final
			# est 200 même quand TMDB a échoué, c'est le message qui dit si le clic a marché.
			match = MESSAGE_RE.search(resp.text or '')
			if '/accounts/login/' in (resp.url or ''):
				resp.failure('session perdue')
			elif not resp.ok:
				resp.failure(f'HTTP {resp.status_code}')
			elif match and match.group(1) == 'error':
				resp.failure(match.group(2).strip())  # ex. « TMDB a répondu 429 sur /discover/tv »
			elif not match:
				resp.failure('aucun message après le clic')
			else:
				self.remember_series(resp.text)
				resp.success()
		if '/accounts/login/' in (resp.url or ''):
			self.login()
