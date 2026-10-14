"""Vérifie le comportement de l'application quand TMDB est en panne (J2 - exercice 5).

Usage : python loadtest/check_tmdb_outage.py [http://127.0.0.1:8080]

Pour chaque requête : statut HTTP, durée, message affiché à l'utilisateur et identifiant de
requête (X-Request-ID, à retrouver avec : docker compose logs | grep <rid>).
"""
import html
import re
import sys
import time

import requests

HOST = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8080'
USERNAME, PASSWORD = 'loadtest_001', 'LoadTest!2026'
MESSAGE_RE = re.compile(r'class="message message-(\w+)">([^<]*)<')


def show(label, resp, started):
	first = resp.history[0] if resp.history else resp
	match = MESSAGE_RE.search(resp.text)
	message = f'{match.group(1)} : « {html.unescape(match.group(2)).strip()} »' if match else ''
	print(f'{label:34} {resp.status_code}  {(time.monotonic() - started) * 1000:6.0f} ms  '
		  f'rid={first.headers.get("X-Request-ID", "-")[:12]}  {message}')
	return resp


s = requests.Session()
s.get(f'{HOST}/accounts/login/', timeout=60)
s.post(f'{HOST}/accounts/login/', timeout=60, data={
	'username': USERNAME, 'password': PASSWORD, 'csrfmiddlewaretoken': s.cookies['csrftoken'],
})

t = time.monotonic()
r = show('GET / (consulter la watchlist)', s.get(f'{HOST}/', timeout=60), t)
ok_list = r.status_code == 200 and 'Ma watchlist' in r.text

t = time.monotonic()
r = show('POST « Ajouter 10 séries Netflix »', s.post(
	f'{HOST}/watchlist/add/netflix/', data={'csrfmiddlewaretoken': s.cookies['csrftoken']}, timeout=60), t)
add_seconds = time.monotonic() - t
add_message = MESSAGE_RE.search(r.text)
add_status = r.status_code

t = time.monotonic()
r = show('GET /api/series/top-apple-tv/', s.get(f'{HOST}/api/series/top-apple-tv/', timeout=60), t)
if r.headers.get('Content-Type', '').startswith('application/json') and 'error' in r.json():
	print(f'{"":34} JSON : {r.json()["error"]}  (Retry-After: {r.headers.get("Retry-After", "-")})')

print()
print('watchlist consultable         :', 'OK' if ok_list else 'NON')
print('ajout : message, pas de 500   :', 'OK' if add_message and add_status < 500 else 'NON',
	  f'({add_message.group(1) if add_message else "aucun message"})')
print('ajout : réponse en moins de 10 s :', 'OK' if add_seconds < 10 else 'NON', f'({add_seconds:.1f} s)')
