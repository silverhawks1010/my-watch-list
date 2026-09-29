from django.contrib import admin

from .models import GoogleIdentity


@admin.register(GoogleIdentity)
class GoogleIdentityAdmin(admin.ModelAdmin):
	list_display = ('user', 'sub', 'created')
	search_fields = ('user__username', 'user__email', 'sub')
