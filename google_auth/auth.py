"""Authentification Google (OpenID Connect) avec mozilla-django-oidc.

mozilla-django-oidc lit une seule configuration globale (OIDC_*), déjà utilisée par
FranceConnect. Pour Google, les vues et le backend lisent le dictionnaire
settings.GOOGLE_OIDC : aucun réglage OIDC_* global ne « fuit » vers Google.
"""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, SuspiciousOperation
from django.db import transaction
from django.urls import reverse
from mozilla_django_oidc.auth import OIDCAuthenticationBackend
from mozilla_django_oidc.utils import import_from_settings

from franceconnect.auth import unique_username

from .models import GoogleIdentity

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")


def google_settings(attr, *args):
	if attr in settings.GOOGLE_OIDC:
		return settings.GOOGLE_OIDC[attr]
	if attr.startswith("OIDC_"):
		if args:
			return args[0]
		raise ImproperlyConfigured(f"GOOGLE_OIDC['{attr}'] n'est pas défini")
	return import_from_settings(attr, *args)


class GoogleBackend(OIDCAuthenticationBackend):

	@staticmethod
	def get_settings(attr, *args):
		return google_settings(attr, *args)

	def authenticate(self, request, **kwargs):
		# Plusieurs fournisseurs OIDC cohabitent : ce backend ne traite que le retour Google.
		if request is None or request.path != reverse("google_callback"):
			return None
		return super().authenticate(request, **kwargs)

	def verify_token(self, token, **kwargs):
		payload = super().verify_token(token, **kwargs)
		if payload.get("aud") != self.OIDC_RP_CLIENT_ID:
			raise SuspiciousOperation("Jeton Google destiné à un autre client.")
		if payload.get("iss") not in GOOGLE_ISSUERS:
			raise SuspiciousOperation("Jeton émis par un autre fournisseur que Google.")
		return payload

	def get_userinfo(self, access_token, id_token, payload):
		userinfo = super().get_userinfo(access_token, id_token, payload)
		if userinfo.get("sub") != payload.get("sub"):
			raise SuspiciousOperation("L'identité renvoyée ne correspond pas à l'id_token.")
		return userinfo

	def verify_claims(self, claims):
		return bool(claims.get("sub"))

	def filter_users_by_claims(self, claims):
		# Liaison par sub uniquement : relier automatiquement un compte local ayant le même
		# email permettrait de prendre le contrôle d'un compte créé sans vérification d'email.
		return self.UserModel.objects.filter(google__sub=claims["sub"])

	@transaction.atomic
	def create_user(self, claims):
		user = self.UserModel(
			username=unique_username(self.UserModel, claims),
			first_name=(claims.get("given_name") or "")[:150],
			last_name=(claims.get("family_name") or "")[:150],
			email=claims.get("email") or "",
		)
		user.set_unusable_password()
		user.save()
		GoogleIdentity.objects.create(user=user, sub=claims["sub"])
		user.oidc_created = True
		return user
