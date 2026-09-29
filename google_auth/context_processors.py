from django.conf import settings


def google_login(request):
	"""Le bouton « Se connecter avec Google » n'apparaît que si des clés sont configurées."""
	return {'google_login_enabled': bool(settings.GOOGLE_OIDC.get('OIDC_RP_CLIENT_ID'))}
