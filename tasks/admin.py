from django.contrib import admin

from .models import Task


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
	list_display = ('title', 'user', 'provider', 'vote_average', 'complete', 'created')
	list_filter = ('complete', 'provider', 'user')
	search_fields = ('title',)
