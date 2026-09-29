from django.contrib import admin

from .models import FranceConnectIdentity


@admin.register(FranceConnectIdentity)
class FranceConnectIdentityAdmin(admin.ModelAdmin):
	list_display = ('user', 'sub', 'created')
	search_fields = ('user__username', 'sub')
