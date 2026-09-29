from django.conf import settings
from django.db import models


class GoogleIdentity(models.Model):
	"""Lien entre un compte local et l'identifiant Google (sub) de l'utilisateur.

	Le sub est stable et unique ; l'email Google peut changer, il ne sert donc pas de clé.
	"""
	user = models.OneToOneField(
		settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='google'
	)
	sub = models.CharField(max_length=255, unique=True)
	created = models.DateTimeField(auto_now_add=True)

	def __str__(self):
		return f"{self.user} ({self.sub})"
