from django.urls import path
from . import views
urlpatterns = [
	path('', views.index, name="list"),
	path('accounts/signup/', views.SignUpView.as_view(), name="signup"),
	path('watchlist/add/<slug:provider>/', views.addFromProvider, name="add_from_provider"),
	path('watchlist/add-series/<int:tmdb_id>/', views.addSeries, name="add_series"),
	path('toggle_watched/<int:pk>/', views.toggleWatched, name="toggle_watched"),
	path('delete_task/<int:pk>/', views.deleteTask, name="delete"),
	path('explore/<slug:category>/', views.explore, name="explore"),
	path('api/series/<slug:category>/', views.apiSeries, name="api_series"),
]
