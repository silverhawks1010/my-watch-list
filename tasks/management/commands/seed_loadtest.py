from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import transaction

from tasks.models import Task

# Mêmes valeurs que dans loadtest/locustfile.py
USERNAME_PREFIX = 'loadtest_'
PASSWORD = 'LoadTest!2026'

# Séries fictives : le test de charge ne doit jamais appeler TMDB.
SAMPLE_SERIES = [
	('Breaking Bad', 'Netflix', 8.9), ('The Office', 'Amazon Prime Video', 8.6),
	('Severance', 'Apple TV', 8.4), ('Stranger Things', 'Netflix', 8.6),
	('The Boys', 'Amazon Prime Video', 8.5), ('Ted Lasso', 'Apple TV', 8.4),
	('Dark', 'Netflix', 8.4), ('Fleabag', 'Amazon Prime Video', 8.2),
	('Slow Horses', 'Apple TV', 8.1), ('Arcane', 'Netflix', 8.8),
	('Reacher', 'Amazon Prime Video', 8.0), ('Silo', 'Apple TV', 8.1),
	('Lupin', 'Netflix', 7.8), ('Invincible', 'Amazon Prime Video', 8.7),
	('Foundation', 'Apple TV', 7.6),
]


class Command(BaseCommand):
	help = "Crée les comptes loadtest_XXX et leur watchlist pour le test de charge (idempotent)."

	def add_arguments(self, parser):
		parser.add_argument('--users', type=int, default=200)

	@transaction.atomic
	def handle(self, *args, users, **options):
		User = get_user_model()
		# Un seul hachage PBKDF2 pour tous les comptes : sinon le seed prend une minute.
		password_hash = make_password(PASSWORD)

		User.objects.filter(username__startswith=USERNAME_PREFIX).delete()
		accounts = User.objects.bulk_create(
			User(username=f'{USERNAME_PREFIX}{i:03d}', password=password_hash) for i in range(users)
		)
		Task.objects.bulk_create(
			Task(user=user, title=title, provider=provider, vote_average=vote,
				 tmdb_id=1000 + n, complete=n % 3 == 0)
			for user in accounts
			for n, (title, provider, vote) in enumerate(SAMPLE_SERIES)
		)
		self.stdout.write(self.style.SUCCESS(
			f"{users} comptes {USERNAME_PREFIX}XXX créés ({len(SAMPLE_SERIES)} séries chacun), "
			f"mot de passe : {PASSWORD}"
		))
