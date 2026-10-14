"""Identifiant de requête : le même ID dans les logs de nginx et dans ceux de l'application.

nginx génère l'ID ($request_id) et le transmet dans l'en-tête X-Request-ID. Le middleware le
range dans une ContextVar, et le filtre de logging l'ajoute à chaque ligne de log émise pendant
la requête (rid=...). Sans nginx devant (runserver, tests), un ID est généré ici.
"""
import contextvars
import logging
import re
import uuid

from django.core.signals import request_finished

_request_id = contextvars.ContextVar('request_id', default='-')

# On ne recopie jamais dans les logs un en-tête arbitraire venu du client.
_VALID_ID = re.compile(r'^[A-Za-z0-9-]{1,64}$')


class RequestIdMiddleware:
	def __init__(self, get_response):
		self.get_response = get_response

	def __call__(self, request):
		request_id = request.headers.get('X-Request-ID', '')
		if not _VALID_ID.match(request_id):
			request_id = uuid.uuid4().hex
		request.request_id = request_id
		_request_id.set(request_id)
		response = self.get_response(request)
		response['X-Request-ID'] = request_id
		return response


def _clear_request_id(**kwargs):
	# Effacé à la toute fin de la requête, et non à la sortie du middleware : Django journalise
	# les réponses 4xx/5xx (logger django.request) après la chaîne des middlewares.
	_request_id.set('-')


request_finished.connect(_clear_request_id)


def get_request_id():
	return _request_id.get()


class RequestIdFilter(logging.Filter):
	def filter(self, record):
		record.request_id = get_request_id()
		return True
