from django import forms
from .models import Message


class MessageForm(forms.ModelForm):
    IA_CHOICES = [("", "No"), ("AI_Groq", "AI Groq"), ("AI_Local", "AI Local")]
    ia = forms.ChoiceField(choices=IA_CHOICES, required=False)

    class Meta:
        model = Message
        fields = ["message"]
        widgets = {
            "message": forms.TextInput(attrs={"class": "mt-1 mb-1", "autocomplete": "off", "autofocus": True}),
        }
