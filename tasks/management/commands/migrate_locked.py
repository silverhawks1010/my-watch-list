from django.core.management.commands.migrate import Command as MigrateCommand
from django.db import connection

# Identifiant arbitraire du verrou consultatif PostgreSQL réservé aux migrations.
MIGRATION_LOCK_ID = 727274


class Command(MigrateCommand):
	help = "migrate, protégé par un verrou PostgreSQL quand plusieurs instances démarrent ensemble."

	def handle(self, *args, **options):
		if connection.vendor != 'postgresql':
			return super().handle(*args, **options)

		with connection.cursor() as cursor:
			# Bloquant : les autres instances attendent, puis constatent qu'il n'y a plus rien à migrer.
			cursor.execute('SELECT pg_advisory_lock(%s)', [MIGRATION_LOCK_ID])
			try:
				return super().handle(*args, **options)
			finally:
				cursor.execute('SELECT pg_advisory_unlock(%s)', [MIGRATION_LOCK_ID])
