from django.conf import settings
from django.db import models


class Task(models.Model):
	"""Entrée de la watchlist d'un utilisateur : une série TMDB (ou un titre saisi à la main)."""
	user = models.ForeignKey(
		settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='watchlist'
	)
	title = models.CharField(max_length=200)
	complete = models.BooleanField(default=False, verbose_name="Vu")
	created = models.DateTimeField(auto_now_add=True)

	tmdb_id = models.PositiveIntegerField(null=True, blank=True)
	overview = models.TextField(blank=True)
	poster_path = models.CharField(max_length=255, blank=True)
	vote_average = models.FloatField(null=True, blank=True)
	first_air_date = models.DateField(null=True, blank=True)
	provider = models.CharField(max_length=50, blank=True)

	class Meta:
		ordering = ['complete', '-created']
		constraints = [
			# Une série ne peut apparaître qu'une fois dans la watchlist d'un utilisateur.
			models.UniqueConstraint(fields=['user', 'tmdb_id'], name='unique_series_per_user'),
		]

	def __str__(self):
		return self.title

	@property
	def poster_url(self):
		if self.poster_path:
			return f"https://image.tmdb.org/t/p/w342{self.poster_path}"
		return ""
