from django import forms

from .models import Message, Post


class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["message"]
        widgets = {
            "message": forms.TextInput(attrs={"class": "mt-1 mb-1", "autocomplete": "off", "autofocus": True}),
        }


class PostForm(forms.ModelForm):
    """Formulaire de création / modification d'une partie."""
    class Meta:
        model = Post
        fields = ["title", "content", "rounds", "round_minutes", "messages_size", "cooldown_messages", "min_players"]
        labels = {
            "rounds": "Number of rounds",
            "round_minutes": "Round length (1 to 30 minutes)",
            "messages_size": "Max message size (characters)",
            "cooldown_messages": "Cooldown between messages (seconds)",
            "min_players": "Minimum players",
        }
        widgets = {"content": forms.Textarea(attrs={"rows": 3})}
