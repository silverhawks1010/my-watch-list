from django import forms
from .models import *

class TaskForm(forms.ModelForm):
	title = forms.CharField(widget = forms.TextInput(attrs={'placeholder':'Ajouter un titre à la main…'}))

	class Meta:
		model = Task
		fields = ['title']

	def clean_title(self):
		# Un titre saisi à la main n'a pas d'ID TMDB : on compare les titres.
		title = self.cleaned_data['title'].strip()
		if Task.objects.filter(title__iexact=title).exists():
			raise forms.ValidationError("Ce titre est déjà dans la watchlist.")
		return title
