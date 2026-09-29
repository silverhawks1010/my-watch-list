from django import forms
from .models import *

class TaskForm(forms.ModelForm):
	title = forms.CharField(widget = forms.TextInput(attrs={'placeholder':'Ajouter un titre à la main…'}))

	class Meta:
		model = Task
		fields = ['title']

	def __init__(self, *args, user, **kwargs):
		super().__init__(*args, **kwargs)
		self.user = user

	def clean_title(self):
		# Un titre saisi à la main n'a pas d'ID TMDB : on compare les titres.
		title = self.cleaned_data['title'].strip()
		if self.user.watchlist.filter(title__iexact=title).exists():
			raise forms.ValidationError("Ce titre est déjà dans la watchlist.")
		return title

	def save(self, commit=True):
		self.instance.user = self.user
		return super().save(commit)
