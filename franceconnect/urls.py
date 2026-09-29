from django.urls import include, path

from . import views

# /callback et /logout-callback sont les URLs de retour déclarées chez FranceConnect
# pour la clé de test (http://localhost:8080/...).
urlpatterns = [
	# /franceconnect/authenticate/ (oidc_authentication_init) et /franceconnect/logout/ (oidc_logout)
	path('franceconnect/', include('mozilla_django_oidc.urls')),
	path('callback', views.FranceConnectCallbackView.as_view(), name='fc_callback'),
	path('logout-callback', views.fc_logout_callback, name='fc_logout_callback'),
]
