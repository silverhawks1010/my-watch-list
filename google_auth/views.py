from django.contrib import messages
from django.shortcuts import redirect
from mozilla_django_oidc.views import OIDCAuthenticationRequestView

from franceconnect.views import ProviderCallbackView

from .auth import google_settings


class GoogleAuthenticationRequestView(OIDCAuthenticationRequestView):
	"""Redirige vers Google, avec la configuration GOOGLE_OIDC (et PKCE)."""

	@staticmethod
	def get_settings(attr, *args):
		return google_settings(attr, *args)

	def get(self, request):
		if not self.OIDC_RP_CLIENT_ID:
			messages.error(request, "La connexion Google n'est pas configurée (GOOGLE_CLIENT_ID).")
			return redirect('login')
		return super().get(request)


class GoogleCallbackView(ProviderCallbackView):
	provider_name = "Google"

	@staticmethod
	def get_settings(attr, *args):
		return google_settings(attr, *args)
