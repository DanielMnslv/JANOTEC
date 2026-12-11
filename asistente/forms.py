from django import forms

from .models import Consulta, NotaAprendida, Sugerencia


class PreguntaForm(forms.Form):
    pregunta = forms.CharField(label="¿Qué quiere saber?", max_length=1000, widget=forms.Textarea(attrs={
        "rows": 3, "class": "form-control",
        "placeholder": "Ej.: ¿Cómo se piden los viáticos de una visita? ¿Por qué un ticket se cerró solo?"}))


class ValorarForm(forms.ModelForm):
    class Meta:
        model = Consulta
        fields = ["utilidad", "comentario"]


class NotaForm(forms.ModelForm):
    class Meta:
        model = NotaAprendida
        fields = ["titulo", "modulo", "texto", "activa"]
        widgets = {
            "titulo": forms.TextInput(attrs={"class": "form-control"}),
            "modulo": forms.Select(attrs={"class": "form-select"}),
            "texto": forms.Textarea(attrs={"class": "form-control", "rows": 5, "placeholder": (
                "Ej.: Las visitas a Llanogas necesitan la autorización con los documentos 3 días hábiles antes.")}),
            "activa": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class SugerenciaForm(forms.ModelForm):
    class Meta:
        model = Sugerencia
        fields = ["estado", "motivo"]
