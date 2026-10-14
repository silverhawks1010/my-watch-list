"""Scénario de charge My Watch List (J2 - exercice 1).

Un utilisateur se connecte, consulte sa watchlist, marque des séries vues / pas vues,
ajoute un titre à la main puis le retire, et se reconnecte de temps en temps.
Aucune route qui appelle TMDB (explore, api/series, add-from-provider, add-series) :
on mesure notre application, pas notre fournisseur.

Préparer les comptes :  python manage.py seed_loadtest --users 200
Lancer (UI web) :       locust -f loadtest/locustfile.py --host http://localhost:8080
"""
import itertools
import random
import re
import uuid

from locust import HttpUser, between, task

USERNAME_PREFIX = 'loadtest_'
PASSWORD = 'LoadTest!2026'
SEEDED_USERS = 200

TOGGLE_RE = re.compile(r'action="/toggle_watched/(\d+)/"')
_account_ids = itertools.count()


class WatchListUser(HttpUser):
	# Un humain réfléchit entre deux clics.
	wait_time = between(1, 5)

	def on_start(self):
		self.username = f'{USERNAME_PREFIX}{next(_account_ids) % SEEDED_USERS:03d}'
		self.series_ids = []
		self.login()

	# --- helpers -------------------------------------------------------------

	def csrf(self):
		return self.client.cookies.get('csrftoken', '')

	def remember_series(self, html):
		ids = TOGGLE_RE.findall(html)
		if ids:
			self.series_ids = ids

	def login(self):
		self.client.get('/accounts/login/', name='GET /accounts/login/')
		with self.client.post(
			'/accounts/login/',
			data={'username': self.username, 'password': PASSWORD, 'csrfmiddlewaretoken': self.csrf()},
			name='POST /accounts/login/',
			catch_response=True,
		) as resp:
			# Succès = redirection vers la watchlist ; échec = on reste sur /accounts/login/.
			if resp.ok and '/accounts/login/' not in (resp.url or ''):
				self.remember_series(resp.text)
				resp.success()
			else:
				resp.failure(f'login refusé pour {self.username} ({resp.status_code})')

	def send(self, method, url, name, data=None):
		"""Requête authentifiée. Renvoyé sur le login = session perdue : échec, puis reconnexion."""
		if data is not None:
			data = {**data, 'csrfmiddlewaretoken': self.csrf()}
		with self.client.request(method, url, data=data, name=name, catch_response=True) as resp:
			if '/accounts/login/' in (resp.url or ''):
				resp.failure(f'session perdue ({resp.status_code})')
			elif not resp.ok:
				resp.failure(f'HTTP {resp.status_code}')
		if '/accounts/login/' in (resp.url or ''):
			self.login()
			return None
		return resp if resp.ok else None

	# --- parcours ------------------------------------------------------------

	@task(6)
	def view_watchlist(self):
		resp = self.send('GET', '/', 'GET / (watchlist)')
		if resp:
			self.remember_series(resp.text)

	@task(4)
	def toggle_watched(self):
		if not self.series_ids:
			return self.view_watchlist()
		pk = random.choice(self.series_ids)
		self.send('POST', f'/toggle_watched/{pk}/', 'POST /toggle_watched/[id]/', data={})

	@task(1)
	def add_then_remove_title(self):
		title = f'Série test {uuid.uuid4().hex[:8]}'
		resp = self.send('POST', '/', 'POST / (ajout manuel)', data={'title': title})
		# La redirection affiche la watchlist : le nouveau titre est le premier non vu.
		match = resp and TOGGLE_RE.search(resp.text)
		if not match:
			return
		pk = match.group(1)
		if self.send('GET', f'/delete_task/{pk}/', 'GET /delete_task/[id]/'):
			self.send('POST', f'/delete_task/{pk}/', 'POST /delete_task/[id]/', data={})

	@task(1)
	def logout_login(self):
		self.client.post('/accounts/logout/', data={'csrfmiddlewaretoken': self.csrf()}, name='POST /accounts/logout/')
		self.login()
