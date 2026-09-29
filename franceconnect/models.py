from django.conf import settings
from django.db import models


class FranceConnectIdentity(models.Model):
	"""Lien entre un compte local et l'identifiant FranceConnect (sub) de l'usager.

	Le sub est « pairwise » : stable pour un usager et un fournisseur de service donnés,
	c'est donc lui (et non le nom ou l'email) qui permet de retrouver le compte.
	"""
	user = models.OneToOneField(
		settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='franceconnect'
	)
	sub = models.CharField(max_length=255, unique=True)
	created = models.DateTimeField(auto_now_add=True)

	def __str__(self):
		return f"{self.user} ({self.sub[:12]}…)"
