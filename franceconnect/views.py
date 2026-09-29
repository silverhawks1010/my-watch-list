import logging

import requests
from django.contrib import messages
from django.core.exceptions import SuspiciousOperation
from django.shortcuts import redirect
from django.views.decorators.http import require_GET
from mozilla_django_oidc.views import OIDCAuthenticationCallbackView

logger = logging.getLogger(__name__)


class ProviderCallbackView(OIDCAuthenticationCallbackView):
	"""Callback mozilla-django-oidc, avec des messages pour l'usager (succès / échec)."""
	provider_name = None

	def get(self, request):
		self.error = request.GET.get("error_description") or request.GET.get("error")
		try:
			return super().get(request)
		except (SuspiciousOperation, requests.RequestException) as e:
			logger.warning("Échec de la connexion %s : %s", self.provider_name, e)
			self.error = f"la réponse de {self.provider_name} n'a pas pu être vérifiée"
			return self.login_failure()

	def login_success(self):
		response = super().login_success()
		name = self.user.first_name or self.user.username
		if getattr(self.user, "oidc_created", False):
			messages.success(self.request, f"Compte créé via {self.provider_name}. Bienvenue {name} !")
		else:
			messages.success(self.request, f"Bienvenue {name} !")
		return response

	def login_failure(self):
		detail = f" : {self.error}" if getattr(self, "error", None) else "."
		messages.error(self.request, f"Connexion {self.provider_name} impossible{detail}")
		return super().login_failure()


class FranceConnectCallbackView(ProviderCallbackView):
	provider_name = "FranceConnect"


@require_GET
def fc_logout_callback(request):
	messages.info(request, "Vous êtes déconnecté de FranceConnect.")
	return redirect('login')
