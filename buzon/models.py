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
        """El nombre del cliente o, si coincide con varias empresas, cuáles."""
        if self.empresa_id:
            return self.empresa.razon_social
        nombres = [e.razon_social for e in self.empresas.all()]
        return " / ".join(nombres) if nombres else "Cliente sin identificar"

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
