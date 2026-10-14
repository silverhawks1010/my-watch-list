# Configuration gunicorn (https://docs.gunicorn.org/en/stable/settings.html)
import multiprocessing
import os

bind = '0.0.0.0:8000'

# Règle de la doc gunicorn : (2 x nombre de cœurs) + 1 workers par instance.
# https://docs.gunicorn.org/en/stable/design.html#how-many-workers
workers = int(os.environ.get('GUNICORN_WORKERS', multiprocessing.cpu_count() * 2 + 1))

timeout = int(os.environ.get('GUNICORN_TIMEOUT', 30))
# Laisse nginx garder ses connexions ouvertes vers gunicorn un peu plus longtemps que lui.
keepalive = 5

# Journaux d'accès sur la sortie standard : identifiant de requête transmis par nginx (rid),
# requête, statut, taille, temps de traitement dans l'instance (ms).
accesslog = '-'
access_log_format = 'rid=%({x-request-id}i)s "%(r)s" %(s)s %(b)s %(M)sms'
