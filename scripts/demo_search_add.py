"""Démo « ajoute Severance à ma watchlist » via MCP Inspector (CLI) : search_series puis add_series.

Usage (serveur lancé : python manage.py runserver) :
    python scripts/demo_search_add.py "Severance" [http://127.0.0.1:8000/mcp]

Les arguments sont passés à l'Inspector sans shell intermédiaire : le résumé TMDB peut
contenir des retours à la ligne, des apostrophes, et poster_path commence par « / ».
"""
import json
import shutil
import subprocess
import sys

QUERY = sys.argv[1] if len(sys.argv) > 1 else 'Severance'
URL = sys.argv[2] if len(sys.argv) > 2 else 'http://127.0.0.1:8000/mcp'
NPX = shutil.which('npx') or 'npx'


def call_tool(name, **arguments):
	cmd = [NPX, '-y', '@modelcontextprotocol/inspector@1', '--cli', URL, '--transport', 'http',
		   '--method', 'tools/call', '--tool-name', name]
	for key, value in arguments.items():
		cmd += ['--tool-arg', f'{key}={value}']
	out = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', check=True).stdout
	result = json.loads(out[out.index('{'):])
	if result.get('isError'):
		raise SystemExit(result['content'][0]['text'])
	return [json.loads(c['text']) for c in result['content']]


results = call_tool('search_series', query=QUERY)
print(f'1. search_series({QUERY!r}) : {len(results)} résultat(s)')
for r in results[:3]:
	print(f"   - {r['title']} ({(r['first_air_date'] or '????')[:4]}) tmdb_id={r['tmdb_id']} "
		  f"note={r['vote_average']} déjà dans la watchlist={r['in_watchlist']}")

choice = {k: v for k, v in results[0].items() if k != 'in_watchlist' and v not in (None, '')}
added = call_tool('add_series', **choice)[0]
print(f"2. add_series(...) -> {added}")
