"""Correos de clientes (17/12/2026).

Mientras los clientes se acostumbran a radicar en la plataforma, siguen pidiendo servicios por correo al buzón del
Coordinador TIC. El comando ``revisar_buzon`` lee ese buzón (solo lectura: no marca nada como leído ni borra nada) y
deja aquí cada conversación de un cliente conocido, para que el coordinador la vea en «Mi día» y en el área técnica
y, con un clic, la convierta en ticket.
"""
from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone


def nombre_corto(razon_social):
    """«GASES DEL LLANO S.A. EMPRESA DE SERVICIOS PUBLICOS BIC» → «Gases del Llano»."""
    import re

    corto = re.split(r"\s+(?:S\.?\s?A\.?\s?S?\.?|LTDA\.?|E\.?S\.?P\.?|EMPRESA DE)(?:\s|$)", razon_social or "", maxsplit=1,
                     flags=re.I)[0].strip(" .,-")
    if corto.isupper():
        corto = " ".join(p if p in ("S.A.", "SAS") else (p.lower() if p.lower() in ("de", "del", "la", "y", "los", "las")
                                                         else p.capitalize()) for p in corto.split())
    return corto or razon_social


class CorreoCliente(models.Model):
    """Una conversación de correo de un cliente: los mensajes del mismo asunto se juntan en un solo aviso."""

    class Estado(models.TextChoices):
        NUEVO = "nuevo", "Por revisar"
        TICKET = "ticket", "Ticket creado"
        ATENDIDO = "atendido", "Ya gestionado"
        DESCARTADO = "descartado", "Descartado"

    class Clase(models.TextChoices):
        SERVICIO = "servicio", "Solicitud de servicio"
        COTIZACION = "cotizacion", "Cotización"
        RESPUESTA = "respuesta", "Sobre un ticket"

    hilo = models.CharField("conversación", max_length=300, db_index=True,
                            help_text="Asunto sin «RE:», «RV:»… y dominio del remitente: junta las respuestas.")
    remitente = models.EmailField("correo del remitente")
    remitente_nombre = models.CharField("nombre del remitente", max_length=200, blank=True)
    asunto = models.CharField(max_length=300, blank=True)
    cuerpo = models.TextField("último mensaje", blank=True)
    adjuntos = models.JSONField("adjuntos del último mensaje", default=list, blank=True)
    telefono = models.CharField("teléfono en la firma", max_length=40, blank=True)
    mensajes = models.PositiveIntegerField(default=1)
    primer_recibido = models.DateTimeField(default=timezone.now)
    recibido = models.DateTimeField("último recibido", default=timezone.now)
    clase = models.CharField(max_length=12, choices=Clase.choices, default=Clase.SERVICIO)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.NUEVO, db_index=True)
    empresa = models.ForeignKey("accounts.Empresa", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="correos_entrantes",
                                help_text="El cliente, cuando el remitente corresponde a una sola empresa.")
    empresas = models.ManyToManyField("accounts.Empresa", blank=True, related_name="correos_posibles",
                                      help_text="Las empresas que coinciden con el remitente (p. ej. quien aprueba "
                                                "el ingreso de varias).")
    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="correos_entrantes")
    gestionado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="+")
    gestionado = models.DateTimeField(null=True, blank=True)
    nota = models.CharField(max_length=300, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-recibido"]
        verbose_name = "correo de cliente"
        verbose_name_plural = "correos de clientes"

    def __str__(self):
        return f"{self.remitente} · {self.asunto}"

    def get_absolute_url(self):
        return reverse("buzon:correo", args=[self.pk])

    @property
    def cliente(self):
        """El nombre del cliente o, si coincide con varias empresas, cuáles.

        26/12/2026: quien aprueba ingresos de varias empresas (p. ej. Fernando Currea) hacía salir tres razones sociales
        largas. Si el asunto o el correo nombran una sede de una de ellas, se muestra esa empresa con la sede; si no,
        los nombres cortos («Bioagrícola del Llano / Gases del Cusiana / Gases del Llano»)."""
        if self.empresa_id:
            return self.empresa.razon_social
        if hasattr(self, "_cliente"):
            return self._cliente
        empresas = list(self.empresas.all())
        if not empresas:
            self._cliente = "Cliente sin identificar"
        elif len(empresas) == 1:
            self._cliente = empresas[0].razon_social
        else:
            from .clientes import sedes_en_texto

            sedes = [s for s in sedes_en_texto(f"{self.asunto}\n{self.cuerpo[:1500]}") if s.empresa in empresas]
            if sedes:
                self._cliente = f"{nombre_corto(sedes[0].empresa.razon_social)} · sede {sedes[0].nombre} (probable)"
            else:
                self._cliente = " / ".join(nombre_corto(e.razon_social) for e in empresas)
        return self._cliente

    def gestionar(self, estado, usuario, nota="", ticket=None):
        self.estado = estado
        self.gestionado_por = usuario
        self.gestionado = timezone.now()
        if nota:
            self.nota = nota[:300]
        if ticket is not None:
            self.ticket = ticket
        self.save()


class MensajeLeido(models.Model):
    """Cada mensaje ya revisado (huella de su Message-ID): nunca se procesa dos veces, aunque el buzón se renumere."""

    huella = models.CharField(max_length=64, unique=True)
    correo = models.ForeignKey(CorreoCliente, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    motivo = models.CharField("resultado", max_length=60, blank=True)
    leido = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "mensaje revisado"
        verbose_name_plural = "mensajes revisados"


class EstadoBuzon(models.Model):
    """Hasta dónde se ha leído cada carpeta y cómo salió la última revisión."""

    carpeta = models.CharField(max_length=120, unique=True)
    uidvalidity = models.BigIntegerField(null=True, blank=True)
    ultimo_uid = models.BigIntegerField(default=0)
    revisado = models.DateTimeField(null=True, blank=True)
    error = models.TextField("último error", blank=True)

    class Meta:
        verbose_name = "estado del buzón"
        verbose_name_plural = "estado del buzón"

    def __str__(self):
        return self.carpeta


# ── Reporte diario de la central de monitoreo (18/12/2026) ─────────────────────────────────────────────────────────
# La central de monitoreo de Seguridad Jano manda cada día el estado de las alarmas y cámaras (tabla de Excel con
# abonado, app, número de cámaras, cuenta y observación). Llega por correo al buzón o lo sube el coordinador; cada
# fila con una falla queda como una novedad de la sede para que entre al cronograma y ningún cliente quede pendiente.

class ReporteMonitoreo(models.Model):
    """Un reporte diario de la central (un archivo de Excel)."""

    class Origen(models.TextChoices):
        CORREO = "correo", "Llegó por correo"
        SUBIDO = "subido", "Subido en la plataforma"

    fecha = models.DateField("fecha del reporte", db_index=True)
    origen = models.CharField(max_length=10, choices=Origen.choices)
    archivo = models.CharField("nombre del archivo", max_length=200, blank=True)
    remitente = models.EmailField("enviado por", blank=True)
    subido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    filas = models.PositiveIntegerField("filas leídas", default=0)
    nuevas = models.PositiveIntegerField("novedades nuevas", default=0)
    repetidas = models.PositiveIntegerField("novedades que ya estaban", default=0)
    sin_sede = models.PositiveIntegerField("filas sin sede", default=0)
    detalle = models.JSONField("resultado por fila", default=list, blank=True,
                               help_text="[{novedad, resultado}] para mostrar el cruce de este reporte.")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-creado"]
        verbose_name = "reporte de la central de monitoreo"
        verbose_name_plural = "reportes de la central de monitoreo"

    def __str__(self):
        return f"Reporte del {self.fecha:%d/%m/%Y} ({self.get_origen_display().lower()})"

    def get_absolute_url(self):
        return reverse("buzon:reporte", args=[self.pk])


class CuentaMonitoreo(models.Model):
    """A qué sede corresponde una cuenta de la central («CCTV LLANOGAS EL YOPO»). La primera vez la plataforma la
    busca por el abonado o el nombre; cuando el coordinador la corrige, queda guardada para los reportes siguientes."""

    clave = models.CharField("cuenta (normalizada)", max_length=200, unique=True)
    nombre = models.CharField("cuenta como la escribe la central", max_length=200)
    sede = models.ForeignKey("accounts.Sede", on_delete=models.CASCADE, related_name="cuentas_monitoreo")
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "cuenta de la central"
        verbose_name_plural = "cuentas de la central"

    def __str__(self):
        return f"{self.nombre} → {self.sede}"


class NovedadMonitoreo(models.Model):
    """Una falla que reporta la central en una sede (p. ej. «01 cámara sin visual»). Si sigue en los reportes de los
    días siguientes se actualiza la misma novedad (cuántas veces y hasta cuándo); se cierra con la visita."""

    class Estado(models.TextChoices):
        ABIERTA = "abierta", "Por programar"
        TICKET = "ticket", "En ticket"
        RESUELTA = "resuelta", "Resuelta"
        DESCARTADA = "descartada", "Descartada"

    class Emparejado(models.TextChoices):
        ABONADO = "abonado", "Por el abonado"
        CUENTA = "cuenta", "Cuenta guardada"
        NOMBRE = "nombre", "Por el nombre (revisar)"
        NINGUNO = "ninguno", "Sin sede"

    clave = models.CharField(max_length=300, db_index=True,
                             help_text="Sede o cuenta + observación normalizadas: la misma falla en días seguidos.")
    reporte = models.ForeignKey(ReporteMonitoreo, on_delete=models.SET_NULL, null=True, related_name="novedades",
                                help_text="El último reporte en que apareció.")
    abonado = models.CharField(max_length=20, blank=True)
    app = models.CharField("app de la alarma", max_length=40, blank=True)
    camaras = models.CharField("cámaras", max_length=20, blank=True)
    cuenta = models.CharField(max_length=200)
    observacion = models.TextField("observación")
    sede = models.ForeignKey("accounts.Sede", on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="novedades_monitoreo")
    empresa = models.ForeignKey("accounts.Empresa", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="novedades_monitoreo")
    emparejado = models.CharField(max_length=10, choices=Emparejado.choices, default=Emparejado.NINGUNO)
    primera_fecha = models.DateField("reportada desde")
    ultima_fecha = models.DateField("último reporte", db_index=True)
    veces = models.PositiveIntegerField("días reportada", default=1)
    ausente_desde = models.DateField("no aparece desde", null=True, blank=True,
                                     help_text="Un reporte posterior ya no la trae: puede que se haya resuelto.")
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.ABIERTA, db_index=True)
    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="novedades_monitoreo")
    gestionado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="+")
    gestionado = models.DateTimeField(null=True, blank=True)
    nota = models.CharField(max_length=300, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-ultima_fecha", "cuenta"]
        verbose_name = "novedad de monitoreo"
        verbose_name_plural = "novedades de monitoreo"

    def __str__(self):
        return f"{self.cuenta}: {self.observacion[:60]}"

    @property
    def lugar(self):
        if self.sede_id:
            return f"{self.sede.empresa} · {self.sede.nombre}"
        return self.cuenta

    @classmethod
    def q_pendientes(cls):
        """Abiertas, o con ticket que todavía no se cierra ni se cancela."""
        from tickets.models import Ticket
        return (models.Q(estado=cls.Estado.ABIERTA)
                | (models.Q(estado=cls.Estado.TICKET) & ~models.Q(ticket__estado__in=Ticket.ESTADOS_FINALES)))

    @property
    def pendiente(self):
        from tickets.models import Ticket
        if self.estado == self.Estado.ABIERTA:
            return True
        return self.estado == self.Estado.TICKET and bool(self.ticket_id) and self.ticket.estado not in Ticket.ESTADOS_FINALES

    def gestionar(self, estado, usuario, nota="", ticket=None):
        self.estado = estado
        self.gestionado_por = usuario
        self.gestionado = timezone.now()
        if nota:
            self.nota = nota[:300]
        if ticket is not None:
            self.ticket = ticket
        self.save()


# ── Propuestas enviadas por correo (26/12/2026) ────────────────────────────────────────────────────────────────────
# Muchas propuestas se mandan al cliente por correo (desde el buzón del coordinador o con copia a él) sin pasar por
# la plataforma. revisar_buzon las detecta (PDF «PE-…», «propuesta», «cotización» enviado por JANOTEC a un cliente),
# lee el código, el cliente y el valor, y propone el ticket. Con un clic quedan como versión de la propuesta del
# ticket, con su PDF, sin volver a enviarle nada al cliente.


def ruta_propuesta_correo(instancia, nombre):
    return f"buzon/propuestas/{timezone.localdate():%Y/%m}/{nombre}"


class PropuestaCorreo(models.Model):
    class Estado(models.TextChoices):
        NUEVA = "nueva", "Por asignar"
        ASIGNADA = "asignada", "Asignada a un ticket"
        DESCARTADA = "descartada", "Descartada"

    huella = models.CharField(max_length=64, unique=True, help_text="Mensaje + nombre del PDF: no se repite.")
    carpeta = models.CharField(max_length=120, blank=True)
    asunto = models.CharField(max_length=300, blank=True)
    remitente = models.EmailField(blank=True)
    destinatarios = models.CharField(max_length=500, blank=True)
    enviada = models.DateTimeField(default=timezone.now)
    cuerpo = models.TextField(blank=True)
    archivo = models.FileField(upload_to=ruta_propuesta_correo)
    nombre_archivo = models.CharField(max_length=200, blank=True)
    codigo = models.CharField("código de la propuesta", max_length=40, blank=True, db_index=True)
    valor = models.DecimalField("valor (antes de IVA)", max_digits=14, decimal_places=0, null=True, blank=True)
    cliente_texto = models.CharField("cliente (como dice el PDF)", max_length=200, blank=True)
    nit = models.CharField(max_length=30, blank=True)
    objeto = models.CharField(max_length=300, blank=True)
    empresa = models.ForeignKey("accounts.Empresa", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               help_text="El ticket propuesto o, ya asignada, el elegido.")
    motivo = models.CharField("por qué ese ticket", max_length=200, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.NUEVA, db_index=True)
    version = models.ForeignKey("comercial.PropuestaVersion", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="+")
    gestionado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="+")
    gestionado = models.DateTimeField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-enviada"]
        verbose_name = "propuesta enviada por correo"
        verbose_name_plural = "propuestas enviadas por correo"

    def __str__(self):
        return f"{self.codigo or self.nombre_archivo} · {self.cliente_texto or self.destinatarios}"
