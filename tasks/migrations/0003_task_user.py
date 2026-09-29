from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def assign_orphans(apps, schema_editor):
    """Les séries créées avant l'authentification n'ont pas de propriétaire :
    elles sont données au premier utilisateur existant, sinon supprimées."""
    Task = apps.get_model('tasks', 'Task')
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    orphans = Task.objects.filter(user=None)
    owner = User.objects.order_by('-is_superuser', 'id').first()
    if owner:
        orphans.update(user=owner)
    else:
        orphans.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0002_watchlist_fields'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='user',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='watchlist', to=settings.AUTH_USER_MODEL),
        ),
        migrations.RunPython(assign_orphans, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='task',
            name='user',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='watchlist', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AlterField(
            model_name='task',
            name='tmdb_id',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name='task',
            constraint=models.UniqueConstraint(fields=('user', 'tmdb_id'), name='unique_series_per_user'),
        ),
    ]
