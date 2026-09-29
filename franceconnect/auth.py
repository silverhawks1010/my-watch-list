"""Authentification FranceConnect v2 avec mozilla-django-oidc.

La bibliothèque gère la cinématique OpenID Connect (state, nonce, échange du code,
vérification de signature, déconnexion). Ce backend l'adapte à FranceConnect :
- les comptes sont retrouvés par le `sub` FranceConnect, pas par l'email ;
- un compte local est créé automatiquement à la première connexion ;
- l'algorithme de signature (HS256, ES256 ou RS256) dépend de la configuration du
  fournisseur de service chez FC : on le lit dans l'en-tête du jeton ;
- l'audience et l'émetteur des jetons sont vérifiés.
"""
from urllib.parse import urlencode

import jwt
from django.conf import settings
from django.core.exceptions import SuspiciousOperation
from django.db import transaction
from django.shortcuts import resolve_url
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.utils.text import slugify
from mozilla_django_oidc.auth import OIDCAuthenticationBackend

from .models import FranceConnectIdentity

SUPPORTED_ALGORITHMS = ("ES256", "RS256", "HS256")


def unique_username(user_model, claims):
	"""Nom d'utilisateur lisible (prenom.nom) et unique, à partir des claims OIDC."""
	full_name = f"{claims.get('given_name', '')} {claims.get('family_name', '')}"
	base = slugify(full_name).replace("-", ".")[:140] or "utilisateur"
	username, i = base, 1
	while user_model.objects.filter(username=username).exists():
		i += 1
		username = f"{base}{i}"
	return username


class FranceConnectBackend(OIDCAuthenticationBackend):

	def authenticate(self, request, **kwargs):
		# Plusieurs fournisseurs OIDC cohabitent : ce backend ne traite que le retour FranceConnect.
		if request is None or request.path != reverse("fc_callback"):
			return None
		return super().authenticate(request, **kwargs)

	def verify_token(self, token, **kwargs):
		alg = jwt.get_unverified_header(token).get("alg")
		if alg not in SUPPORTED_ALGORITHMS:
			raise SuspiciousOperation(f"Algorithme de signature non supporté : {alg}")
		self.OIDC_RP_SIGN_ALGO = alg

		payload = super().verify_token(token, **kwargs)

		audience = payload.get("aud")
		audiences = audience if isinstance(audience, list) else [audience]
		if self.OIDC_RP_CLIENT_ID not in audiences:
			raise SuspiciousOperation("Jeton FranceConnect destiné à un autre client.")
		if payload.get("iss") != settings.FC_BASE_URL:
			raise SuspiciousOperation("Jeton FranceConnect émis par un autre fournisseur.")
		return payload

	def get_userinfo(self, access_token, id_token, payload):
		userinfo = super().get_userinfo(access_token, id_token, payload)
		if userinfo.get("sub") != payload.get("sub"):
			raise SuspiciousOperation("L'identité renvoyée ne correspond pas à l'id_token.")
		return userinfo

	def verify_claims(self, claims):
		return bool(claims.get("sub"))

	def filter_users_by_claims(self, claims):
		return self.UserModel.objects.filter(franceconnect__sub=claims["sub"])

	@transaction.atomic
	def create_user(self, claims):
		user = self.UserModel(
			username=unique_username(self.UserModel, claims),
			first_name=(claims.get("given_name") or "")[:150],
			last_name=(claims.get("family_name") or "")[:150],
			email=claims.get("email") or "",
		)
		# Le compte ne sert qu'à FranceConnect : pas de mot de passe local.
		user.set_unusable_password()
		user.save()
		FranceConnectIdentity.objects.create(user=user, sub=claims["sub"])
		user.oidc_created = True
		return user


def provider_logout(request):
	"""URL de déconnexion FranceConnect (OIDC_OP_LOGOUT_URL_METHOD).

	Appelée par OIDCLogoutView avant la déconnexion Django : l'id_token est encore en session.
	"""
	id_token = request.session.get("oidc_id_token")
	if not id_token:
		return resolve_url(settings.LOGOUT_REDIRECT_URL)

	params = {
		"id_token_hint": id_token,
		"state": get_random_string(32),
		"post_logout_redirect_uri": request.build_absolute_uri(reverse("fc_logout_callback")),
	}
	return f"{settings.FC_BASE_URL}/session/end?{urlencode(params)}"
