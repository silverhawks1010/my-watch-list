from django.urls import path

from . import views

# L'URL de retour à déclarer dans la console Google Cloud est <site>/google/callback/
urlpatterns = [
	path('google/login/', views.GoogleAuthenticationRequestView.as_view(), name='google_login'),
	path('google/callback/', views.GoogleCallbackView.as_view(), name='google_callback'),
]
