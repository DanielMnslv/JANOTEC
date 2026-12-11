from django import forms

from tickets.forms import BootstrapMixin

from . import pliego
from .models import (Brecha, Certificacion, CodigoUNSPSC, DocumentoProceso, ExperienciaContrato, PerfilEmpresa,
                     PersonalClave, Proceso)

FECHA = {"type": "date"}


def _fechas(form, *nombres):
    for n in nombres:
        form.fields[n].widget = forms.DateInput(attrs=FECHA, format="%Y-%m-%d")


class PerfilForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = PerfilEmpresa
        exclude = ["actualizado"]
        widgets = {"notas": forms.Textarea(attrs={"rows": 3}), "palabras_clave": forms.Textarea(attrs={"rows": 2}),
                   "departamentos": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _fechas(self, "fecha_constitucion", "rup_vigente_hasta", "corte_financiero")
        self._aplicar_estilos()


class CodigoForm(BootstrapMixin, forms.ModelForm):
    codigo = forms.CharField(label="Código", max_length=20,
                             help_text="8 dígitos (producto) o 6 (clase), tal como está en el RUP; p. ej. 43222600.")

    class Meta:
        model = CodigoUNSPSC
        fields = ["codigo", "descripcion"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()

    def clean_codigo(self):
        codigo = "".join(c for c in self.cleaned_data["codigo"] if c.isdigit())
        if len(codigo) not in (6, 8):
            raise forms.ValidationError("Escriba el código de 8 dígitos (producto) o de 6 (clase) tal como está en el RUP.")
        return codigo


class ExperienciaForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ExperienciaContrato
        exclude = ["perfil"]
        widgets = {"objeto": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _fechas(self, "fecha_inicio", "fecha_fin")
        self._aplicar_estilos()


class CertificacionForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Certificacion
        exclude = ["perfil"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _fechas(self, "vigente_hasta")
        self._aplicar_estilos()


class PersonalForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = PersonalClave
        exclude = ["perfil"]
        widgets = {"detalle": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()


class AgregarProcesoForm(BootstrapMixin, forms.Form):
    id_proceso = forms.CharField(label="ID del proceso en el SECOP", max_length=40,
                                 widget=forms.TextInput(attrs={"placeholder": "Ej.: CO1.REQ.1234567"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()

    def clean_id_proceso(self):
        valor = self.cleaned_data["id_proceso"].strip().upper()
        if not valor.startswith("CO1."):
            raise forms.ValidationError("El ID empieza por CO1. (por ejemplo CO1.REQ.1234567); está en la ficha del "
                                        "proceso en el SECOP II.")
        return valor


class DocumentoForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = DocumentoProceso
        fields = ["nombre", "archivo"]
        labels = {"nombre": "Qué documento es", "archivo": "PDF"}
        widgets = {"nombre": forms.TextInput(attrs={"placeholder": "Ej.: Pliego de condiciones definitivo"}),
                   "archivo": forms.ClearableFileInput(attrs={"accept": "application/pdf"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if not archivo.name.lower().endswith(".pdf"):
            raise forms.ValidationError("Suba el documento en PDF.")
        if archivo.size > pliego.MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f"El PDF pesa más de {pliego.MAX_MB} MB. Suba solo el pliego y el anexo técnico.")
        try:
            self.texto, self.paginas = pliego.leer_pdf(archivo)
        except pliego.DocumentoNoLegible as e:
            raise forms.ValidationError(str(e))
        return archivo


class SeguimientoForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Proceso
        fields = ["seguimiento", "notas"]
        labels = {"seguimiento": "En qué va", "notas": "Notas internas"}
        widgets = {"notas": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()


class BrechaForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Brecha
        fields = ["nombre", "categoria", "estado", "accion", "responsable", "fecha_meta", "notas"]
        widgets = {"accion": forms.Textarea(attrs={"rows": 2}), "notas": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _fechas(self, "fecha_meta")
        self._aplicar_estilos()
