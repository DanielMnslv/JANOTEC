import os
import re

from django import forms
from django.conf import settings

from accounts.models import Usuario
from tickets.forms import BootstrapMixin, ConSugerencias, validar_correos
from tickets.models import Ticket

from .models import Actividad, ConfiguracionEnvio, Contacto, DocumentoPersonal, ReporteHorasExtra


def tecnicos_queryset():
    """Quienes pueden ir a una visita: técnicos, coordinadores y quien tenga «también técnico»."""
    return Usuario.tecnicos().order_by("first_name", "username")


class ActividadForm(BootstrapMixin, forms.ModelForm):
    ticket = forms.ModelChoiceField(queryset=Ticket.objects.all(), required=False, widget=forms.HiddenInput)
    # Viáticos: no son de la actividad sino de la solicitud que le llega a financiera (cronograma/viaticos.py)
    via_sst = forms.BooleanField(label="Viáticos SST / SGI", required=False)
    via_tecnicos = forms.BooleanField(label="Viáticos técnicos", required=False)
    via_alimentacion = forms.BooleanField(label="Alimentación", required=False)
    via_transporte = forms.BooleanField(label="Transporte", required=False)
    via_gasolina = forms.BooleanField(label="Gasolina", required=False)
    via_otros = forms.BooleanField(label="Otros", required=False)
    via_detalle = forms.CharField(label="Detalle", required=False, max_length=300,
                                  widget=forms.TextInput(attrs={"placeholder": "Ej.: peajes, hospedaje una noche"}))

    class Meta:
        model = Actividad
        fields = ["ticket", "fecha", "fecha_hasta", "hora_inicio", "hora_fin", "cliente", "sede", "actividad", "tipo", "linea",
                  "encargados", "insumos", "notificar_a", "trabajo_alturas", "horario_confirmado", "sst", "sst_persona",
                  "sst_trabajo", "sst_duracion", "vehiculo", "vehiculo_placa", "vehiculo_conductor",
                  "vehiculo_hora_salida", "vehiculo_hasta"]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "vehiculo_hasta": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "fecha_hasta": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "vehiculo_hora_salida": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "hora_inicio": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "hora_fin": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "actividad": forms.Textarea(attrs={"rows": 3}),
            "insumos": forms.Textarea(attrs={"rows": 2, "placeholder": "Busque arriba en el inventario o escriba: 3 batería 12V 7.5 A, 1 PIR sensor, 20 m UTP"}),
            "notificar_a": forms.TextInput(attrs={"placeholder": "correo@cliente.com; otro@cliente.com"}),
            "encargados": forms.CheckboxSelectMultiple,
        }

    def _revisar_pico_placa(self, datos, ticket):
        """24/12/2026: no se pide un vehículo en un día y hora en que su placa tiene pico y placa (lo inmovilizan)."""
        from . import picoplaca

        self.avisos_pico_placa = []
        placa, fecha = datos.get("vehiculo_placa"), datos.get("fecha")
        inicio, fin = datos.get("hora_inicio"), datos.get("hora_fin")
        if not (placa and fecha and inicio and fin) or self.has_error("vehiculo_placa"):
            return
        hasta = datos.get("vehiculo_hasta") or datos.get("fecha_hasta") or fecha
        destino = picoplaca.ciudad_destino(ticket, datos.get("sede") or "")
        salida = datos.get("vehiculo_hora_salida")
        bloqueos, avisos = picoplaca.revisar(placa, fecha, hasta, salida, inicio, fin, destino)
        if not destino and ticket is not None:
            avisos = avisos + [f"La sede {datos.get('sede') or ''} no tiene municipio registrado: se revisó como si la "
                               f"visita fuera en {picoplaca.ciudad_base()}. Complete el municipio en la ficha de la sede."]
        self.avisos_pico_placa = avisos
        if bloqueos:
            otras = picoplaca.sugerencias(placa, fecha, hasta, salida, inicio, fin, destino, self.instance.pk)
            self.add_error("vehiculo_placa", " ".join(bloqueos[:3] + otras))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import Empresa, Sede

        self.fields["cliente"].widget = ConSugerencias(
            Empresa.objects.filter(activa=True).order_by("razon_social").values_list("razon_social", flat=True),
            attrs={"placeholder": "Escriba el cliente…"})
        self.fields["sede"].widget = ConSugerencias(
            Sede.objects.filter(activa=True).order_by("nombre").values_list("nombre", flat=True).distinct(),
            attrs={"placeholder": "Escriba la sede…"})
        self.fields["linea"].widget = ConSugerencias(Actividad.LINEAS, attrs={"placeholder": "CCTV / videovigilancia…"})
        personas = (Actividad.objects.exclude(sst_persona="").order_by().values_list("sst_persona", flat=True).distinct()[:50])
        self.fields["sst_persona"].widget = ConSugerencias(personas, attrs={"placeholder": "Ej.: Javier Jaramillo"})
        self.fields["encargados"].queryset = tecnicos_queryset()
        self.fields["vehiculo_conductor"].queryset = tecnicos_queryset()
        self.fields["vehiculo_conductor"].label_from_instance = lambda u: u.get_full_name() or u.username
        self.fields["vehiculo_placa"].choices = [("", "— Elija el vehículo —")] + list(self.fields["vehiculo_placa"].choices)[1:]
        self.fields["sst_duracion"].required = False
        self.fields["notificar_a"].help_text = "Reciben la autorización de ingreso. Sin correo, la actividad queda en rojo."
        self._aplicar_estilos()
        self.fields["encargados"].widget.attrs["class"] = "form-check-input"

    def clean_notificar_a(self):
        return " ; ".join(validar_correos(self.cleaned_data["notificar_a"]))

    def clean_via_detalle(self):
        return self.cleaned_data.get("via_detalle", "").strip()

    def clean(self):
        datos = super().clean()
        inicio, fin = datos.get("hora_inicio"), datos.get("hora_fin")
        if inicio and fin and fin <= inicio:
            self.add_error("hora_fin", "La hora de fin debe ser posterior a la de inicio.")
        desde, hasta = datos.get("fecha"), datos.get("fecha_hasta")
        if desde and hasta:
            if hasta < desde:
                self.add_error("fecha_hasta", "El último día no puede ser antes del primero.")
            elif hasta == desde:
                datos["fecha_hasta"] = None  # un solo día
            elif (hasta - desde).days > 30:
                self.add_error("fecha_hasta", "Una misma visita puede durar como máximo 31 días.")
        ticket = datos.get("ticket") or (self.instance.ticket if self.instance.pk else None)
        if ticket is None:
            # Actividad interna: sin cliente a quien pedir autorización ni avisar
            datos["tipo"], datos["notificar_a"] = Actividad.Tipo.INTERNA, ""
        elif datos.get("tipo") == Actividad.Tipo.INTERNA:
            self.add_error("tipo", "Una visita de un ticket no puede ser «Actividad interna»: elija el tipo de servicio.")
        ticket = datos.get("ticket")
        if ticket and self.instance.pk is None and ticket.estado not in Ticket.ESTADOS_PROGRAMABLES:
            self.add_error(None, f"{ticket.radicado} está «{ticket.get_estado_display()}»: solo se programan "
                                 "tickets recepcionados o pendientes de nueva visita.")
        if datos.get("vehiculo"):
            # Se pide por correo a quien asigna los vehículos: necesita cuál, quién lo maneja y hasta cuándo
            if not datos.get("vehiculo_placa"):
                self.add_error("vehiculo_placa", "Elija qué vehículo se solicita.")
            if not datos.get("vehiculo_conductor"):
                self.add_error("vehiculo_conductor", "Indique quién conduce el vehículo.")
            salida = datos.get("vehiculo_hora_salida")
            if salida is None and "vehiculo_hora_salida" not in self.errors:
                self.add_error("vehiculo_hora_salida", "Indique la hora de salida del vehículo.")
            elif inicio and salida and (salida.hour, salida.minute) == (inicio.hour, inicio.minute):
                self.add_error("vehiculo_hora_salida", "Elija una hora distinta al inicio de la actividad.")
            fecha, hasta = datos.get("fecha"), datos.get("vehiculo_hasta")
            if fecha and not hasta:
                datos["vehiculo_hasta"] = datos.get("fecha_hasta") or fecha  # el vehículo, por defecto, todos los días de la visita
            elif fecha and hasta and hasta < fecha:
                self.add_error("vehiculo_hasta", "La finalización del recorrido no puede ser antes de la salida.")
            self._revisar_pico_placa(datos, ticket)
        else:
            datos["vehiculo_placa"], datos["vehiculo_conductor"], datos["vehiculo_hasta"] = "", None, None
            datos["vehiculo_hora_salida"] = None
        if not datos.get("sst_duracion"):
            datos["sst_duracion"] = "medio día"
        # 14/12/2026: si SST (Pedro) acompaña todo el día o más, también lleva viáticos
        if datos.get("sst") and datos.get("sst_duracion") != "medio día" and not datos.get("via_sst"):
            self.add_error("via_sst", "SST acompaña " + datos["sst_duracion"] + ": marque «Viáticos SST / SGI» "
                                      "(con alimentación u otro concepto) para el personal SST.")
        if (datos.get("via_sst") or datos.get("via_tecnicos")) and not any(
                datos.get(f"via_{c}") for c in ("alimentacion", "transporte", "gasolina", "otros")):
            self.add_error(None, "Viáticos: marque al menos un concepto (alimentación, transporte, gasolina u otros).")
        if datos.get("via_otros") and not datos.get("via_detalle"):
            self.add_error(None, "Viáticos: escriba en el detalle cuáles son los otros conceptos.")
        return datos


EXTENSIONES_DOCUMENTO = ("pdf", "jpg", "jpeg", "png")
_PERIODO = re.compile(r"(?<![\d-])(20\d{2})-(0[1-9]|1[0-2])(?![\d-])")


def vigencia_planilla(archivo):
    """23/12/2026: en la planilla PILA el periodo de salud va un mes adelante del de pensión («Pensión 2026-11 ·
    Salud 2026-12»): los aportes cubren hasta el último día del periodo más reciente. None si no se puede leer."""
    import calendar
    from datetime import date

    try:
        from pypdf import PdfReader
        archivo.seek(0)
        texto = " ".join((p.extract_text() or "") for p in PdfReader(archivo).pages[:3])
    except Exception:  # noqa: BLE001 — una imagen o un PDF escaneado: la fecha la pone quien sube
        return None
    finally:
        try:
            archivo.seek(0)
        except Exception:  # noqa: BLE001
            pass
    if not re.search(r"salud|pensi", texto, re.I):
        return None
    periodos = [(int(a), int(m)) for a, m in _PERIODO.findall(texto)]
    if not periodos:
        return None
    anio, mes = max(periodos)
    return date(anio, mes, calendar.monthrange(anio, mes)[1])


class DocumentoForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = DocumentoPersonal
        fields = ["tipo", "archivo", "vigente_hasta"]
        widgets = {"vigente_hasta": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "tipo": forms.HiddenInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["archivo"].widget.attrs["accept"] = ",".join("." + e for e in EXTENSIONES_DOCUMENTO)
        self._aplicar_estilos()

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        ext = os.path.splitext(archivo.name)[1].lower().lstrip(".")
        if ext not in EXTENSIONES_DOCUMENTO:
            raise forms.ValidationError("Suba el documento en PDF, JPG o PNG.")
        if archivo.size > settings.ADJUNTO_MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f"El archivo supera el máximo de {settings.ADJUNTO_MAX_MB} MB.")
        return archivo

    def clean(self):
        datos = super().clean()
        archivo = datos.get("archivo")
        if datos.get("tipo") == DocumentoPersonal.Tipo.SEGURIDAD_SOCIAL and archivo \
                and archivo.name.lower().endswith(".pdf"):
            vigencia = vigencia_planilla(archivo)
            if vigencia and (not datos.get("vigente_hasta") or datos["vigente_hasta"] < vigencia):
                datos["vigente_hasta"] = vigencia  # el periodo de salud de la planilla manda
                self.instance.vigente_hasta = vigencia
        if datos.get("tipo") in (DocumentoPersonal.Tipo.SEGURIDAD_SOCIAL, DocumentoPersonal.Tipo.ALTURAS) \
                and not datos.get("vigente_hasta"):
            self.add_error("vigente_hasta", "Indique hasta cuándo está vigente: así la plataforma avisa cuando venza.")
        return datos


class ContactoForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Contacto
        fields = ["nombre", "email", "tipo"]
        widgets = {"email": forms.EmailInput(attrs={"placeholder": "nombre@correo.com"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].choices = [(v, e.split(" (")[0]) for v, e in Contacto.Tipo.choices]
        self._aplicar_estilos()


class ConfiguracionEnvioForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ConfiguracionEnvio
        fields = ["envio_automatico", "hora", "semana_objetivo", "remitente", "avisar_contactos"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_estilos()


class ImportarForm(forms.Form):
    archivo = forms.FileField(label="Respaldo (.json) de la plataforma anterior o de esta",
                              widget=forms.ClearableFileInput(attrs={"accept": "application/json,.json", "class": "form-control"}))

    def clean_archivo(self):
        import json

        archivo = self.cleaned_data["archivo"]
        if archivo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("El respaldo supera 5 MB.")
        try:
            datos = json.loads(archivo.read().decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            raise forms.ValidationError("El archivo no es un respaldo JSON válido.")
        if not isinstance(datos, dict) or not isinstance(datos.get("rows"), list):
            raise forms.ValidationError("El archivo no tiene actividades («rows»).")
        return datos


class ReporteHorasExtraForm(BootstrapMixin, forms.ModelForm):
    """Primer momento de las horas extras: el inicio.

    * En el momento (``tardio=False``): la fecha y la hora las pone la plataforma; la foto es obligatoria y el
      celular envía la ubicación en campos ocultos (ver ``cronograma/horas_validacion.py``).
    * Tardío: el técnico escribe la fecha y la hora reales y por qué no lo registró a tiempo; la foto es opcional.
    """
    motivo = forms.CharField(label="¿Por qué no lo registró en el momento?", required=False, max_length=500,
                             widget=forms.Textarea(attrs={"rows": 2}))

    class Meta:
        model = ReporteHorasExtra
        fields = ["colaborador", "rol", "fecha", "hora_salida", "cliente", "evidencia_salida"]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "hora_salida": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "evidencia_salida": forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}),
        }

    def __init__(self, *args, usuario=None, tardio=False, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import Empresa

        self.tardio = tardio
        if usuario.gestiona_horas_extras:  # la coordinación puede registrar por otro técnico (queda por validar)
            self.fields["colaborador"].queryset = tecnicos_queryset()
            self.fields["colaborador"].initial = usuario.pk if tecnicos_queryset().filter(pk=usuario.pk).exists() else None
        else:
            del self.fields["colaborador"]
        self.fields["rol"].required = True
        self.fields["cliente"].widget = ConSugerencias(Empresa.objects.filter(activa=True).order_by("razon_social").values_list("razon_social", flat=True),
                                                       attrs={"placeholder": "Escriba o elija el cliente"})
        if tardio:
            self.fields["evidencia_salida"].required = False
            self.fields["motivo"].required = True
            self.fields["hora_salida"].label = "Hora real de inicio"
        else:  # la fecha y la hora las pone el servidor
            del self.fields["fecha"], self.fields["hora_salida"], self.fields["motivo"]
            self.fields["evidencia_salida"].required = True
        self._aplicar_estilos()

    def clean(self):
        d = super().clean()
        if self.tardio and d.get("fecha") and d.get("hora_salida"):
            from .horas_validacion import hora_valida_tardia

            error = hora_valida_tardia(d["fecha"], d["hora_salida"])
            if error:
                self.add_error("hora_salida", error)
        if self.tardio and len((d.get("motivo") or "").strip()) < 10:
            self.add_error("motivo", "Explique en una frase por qué no lo registró en el momento.")
        return d


class CierreHorasExtraForm(BootstrapMixin, forms.ModelForm):
    """Segundo momento: el fin. En el momento solo pide la foto (la hora es la del servidor); tardío pide la hora
    real de llegada y el motivo."""
    motivo = forms.CharField(label="¿Por qué no lo registró en el momento?", required=False, max_length=500,
                             widget=forms.Textarea(attrs={"rows": 2}))

    class Meta:
        model = ReporteHorasExtra
        fields = ["hora_llegada", "evidencia_llegada"]
        widgets = {
            "hora_llegada": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "evidencia_llegada": forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}),
        }

    def __init__(self, *args, tardio=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.tardio = tardio
        if tardio:
            self.fields["hora_llegada"].required = True
            self.fields["hora_llegada"].label = "Hora real de llegada"
            self.fields["evidencia_llegada"].required = False
            self.fields["motivo"].required = True
        else:
            del self.fields["hora_llegada"], self.fields["motivo"]
            self.fields["evidencia_llegada"].required = True
        self._aplicar_estilos()

    def clean(self):
        d = super().clean()
        if self.tardio and len((d.get("motivo") or "").strip()) < 10:
            self.add_error("motivo", "Explique en una frase por qué no lo registró en el momento.")
        return d


class CorregirHorasExtraForm(BootstrapMixin, forms.ModelForm):
    """Quien lleva las horas extras corrige un registro que quedó mal; el motivo queda en la nota de validación."""
    motivo = forms.CharField(label="¿Qué se corrigió y por qué?", max_length=250,
                             widget=forms.Textarea(attrs={"rows": 2}))

    class Meta:
        model = ReporteHorasExtra
        fields = ["rol", "fecha", "hora_salida", "hora_llegada", "cliente"]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "hora_salida": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "hora_llegada": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rol"].required = True
        self.fields["hora_llegada"].required = True
        self._aplicar_estilos()

    def clean(self):
        d = super().clean()
        if len((d.get("motivo") or "").strip()) < 5:
            self.add_error("motivo", "Escriba en una frase qué se corrigió.")
        return d
