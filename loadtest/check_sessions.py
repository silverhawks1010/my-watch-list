"""Vérifie qu'une session reste valide quand nginx répartit les requêtes sur plusieurs instances.

Usage : python loadtest/check_sessions.py [http://127.0.0.1:8080] [nombre de requêtes]

Se connecte une seule fois, puis enchaîne des requêtes authentifiées (lecture et écriture)
en affichant l'instance qui a répondu (en-tête X-Upstream ajouté par nginx).
"""
import re
import sys
from collections import Counter

import requests

HOST = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8080'
COUNT = int(sys.argv[2]) if len(sys.argv) > 2 else 12
USERNAME, PASSWORD = 'loadtest_000', 'LoadTest!2026'

s = requests.Session()
s.get(f'{HOST}/accounts/login/')
r = s.post(f'{HOST}/accounts/login/', data={
	'username': USERNAME, 'password': PASSWORD, 'csrfmiddlewaretoken': s.cookies['csrftoken'],
})
print(f"login        -> {r.history[0].headers.get('X-Upstream') if r.history else '?'}  ({r.url})")
series_id = re.search(r'action="/toggle_watched/(\d+)/"', r.text).group(1)

instances, ok = Counter(), True
for i in range(COUNT):
	if i % 2:
		# Écriture : POST avec le jeton CSRF, puis redirection vers la watchlist.
		r = s.post(f'{HOST}/toggle_watched/{series_id}/', data={'csrfmiddlewaretoken': s.cookies['csrftoken']})
		label = 'POST toggle'
	else:
		r = s.get(f'{HOST}/')
		label = 'GET  /'
	logged_in = USERNAME in r.text and '/accounts/login/' not in r.url
	ok &= logged_in
	# Toutes les réponses comptent, y compris la redirection qui suit un POST.
	hops = [resp.headers.get('X-Upstream') for resp in [*r.history, r]]
	instances.update(hops)
	print(f"{label:12} -> {' puis '.join(hops):38} {'connecté' if logged_in else 'DÉCONNECTÉ'}")

print(f"\n{len(instances)} instance(s) sollicitée(s) : {dict(instances)}")
print('Session conservée sur toutes les requêtes.' if ok else 'ÉCHEC : session perdue.')
sys.exit(0 if ok else 1)
