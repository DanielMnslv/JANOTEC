"""Cronograma técnico semanal (reemplaza cronogramajanotec.netlify.app) y documentos del personal.

Los tickets «recepcionados» se arrastran al cronograma: cada uno queda como una actividad con fecha,
horario, técnicos, insumos y a quién notificar. Al cliente se le envía la autorización de ingreso
(con los documentos de los técnicos) y responde «aceptar» o «rechazar» desde el correo.
"""
import os
import secrets
import uuid
from datetime import datetime, timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from tickets.models import fuera_de_horario


def _palabras(texto):
    """Las palabras de un nombre en minúscula y sin tildes («Pedro Martínez» → {"pedro", "martinez"})."""
    import unicodedata

    plano = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return {p for p in plano.replace(".", " ").replace("·", " ").split() if p}


def ruta_documento(instancia, nombre):
    ext = os.path.splitext(nombre)[1].lower()[:10]
    return f"personal/{instancia.usuario_id}/{instancia.tipo}-{uuid.uuid4().hex}{ext}"


class DocumentoPersonal(models.Model):
    """Documentos de cada técnico que se adjuntan a la autorización de ingreso.

    Cambian con frecuencia (la planilla de seguridad social es mensual): al subir uno nuevo, el anterior
    queda en el historial y deja de ser el «actual».
    """

    class Tipo(models.TextChoices):
        CEDULA = "cedula", "Documento de identidad"
        SEGURIDAD_SOCIAL = "seguridad_social", "Aportes a seguridad social"
        ALTURAS = "alturas", "Certificado de trabajo seguro en alturas"

    # Siempre van en la autorización; el de alturas solo si la actividad es en alturas
    TIPOS_SIEMPRE = [Tipo.CEDULA, Tipo.SEGURIDAD_SOCIAL]

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="documentos")
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    archivo = models.FileField(upload_to=ruta_documento)
    nombre_original = models.CharField(max_length=255)
    vigente_hasta = models.DateField("vigente hasta", null=True, blank=True,
                                     help_text="Para la seguridad social: el último día del periodo pagado.")
    actual = models.BooleanField(default=True)
    subido = models.DateTimeField(auto_now_add=True)
    subido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["usuario", "tipo", "-subido"]
        verbose_name = "documento del personal"
        verbose_name_plural = "documentos del personal"

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.usuario}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.actual:
            DocumentoPersonal.objects.filter(usuario=self.usuario, tipo=self.tipo, actual=True).exclude(pk=self.pk) \
                .update(actual=False)

    @property
    def vencido(self):
        return bool(self.vigente_hasta and self.vigente_hasta < timezone.localdate())

    @property
    def por_vencer(self):
        hoy = timezone.localdate()
        return bool(self.vigente_hasta and hoy <= self.vigente_hasta <= hoy + timedelta(days=7))

    @classmethod
    def actuales(cls, usuario):
        return {d.tipo: d for d in cls.objects.filter(usuario=usuario, actual=True)}


class ProgramacionSemana(models.Model):
    """«Programar para el jueves»: la semana queda lista y el envío automático la despacha el jueves."""

    lunes = models.DateField(unique=True)
    programada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    programada_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "semana programada para el jueves"
        verbose_name_plural = "semanas programadas para el jueves"

    def __str__(self):
        return f"Semana del {self.lunes:%d/%m/%Y}"


class PublicacionSemana(models.Model):
    """Lo que se envió por correo de una semana: sirve para saber qué cambió después y avisarlo."""

    lunes = models.DateField(unique=True)
    enviada_en = models.DateTimeField()
    enviada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+")
    automatica = models.BooleanField(default=False)
    # {id de actividad: {campo: valor}} tal como quedó en el último envío
    foto = models.JSONField(default=dict)

    class Meta:
        verbose_name = "envío de cronograma"
        verbose_name_plural = "envíos de cronograma"

    def __str__(self):
        return f"Semana del {self.lunes:%d/%m/%Y}"


# Los vehículos de JANOTEC que se piden para ir a las sedes (placa, nombre)
VEHICULOS = [("JSN758", "JSN758 · Nissan"), ("JSP949", "JSP949 · Suzuki híbrido")]


class Actividad(models.Model):
    """Una fila del cronograma semanal (las mismas columnas de la plataforma anterior)."""

    class Tipo(models.TextChoices):
        MANTENIMIENTO = "mantenimiento", "Mantenimiento"
        SOPORTE = "soporte", "Soporte técnico"
        INSTALACION = "instalacion", "Instalación"
        VISITA = "visita", "Visita técnica"
        INTERNA = "interna", "Actividad interna"  # sin ticket: recoger demos, viajes, capacitaciones…

    class Autorizacion(models.TextChoices):
        SIN_ENVIAR = "sin_enviar", "Autorización sin enviar"
        ENVIADA = "enviada", "Esperando respuesta del cliente"
        ACEPTADA = "aceptada", "Aceptada por el cliente"
        RECHAZADA = "rechazada", "Rechazada por el cliente"

    LINEAS = ["CCTV / videovigilancia", "Control de acceso", "Alarmas / intrusión", "Fibra óptica", "Radiocomunicaciones",
              "Energía fotovoltaica", "Automatización", "Cableado estructurado", "Otro"]
    DURACIONES_SST = ["medio día", "día completo", "dos días"]

    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="actividades")
    fecha = models.DateField()
    # 10/12/2026: una misma visita puede durar varios días (p. ej. lunes y martes): se ve en cada día del cronograma
    fecha_hasta = models.DateField("hasta (si dura varios días)", null=True, blank=True)
    hora_inicio = models.TimeField("inicio")
    hora_fin = models.TimeField("fin")
    cliente = models.CharField(max_length=200)
    sede = models.CharField(max_length=200, blank=True)
    actividad = models.TextField()
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.SOPORTE)
    # LINEAS son sugerencias: se puede escribir otra línea o solución
    linea = models.CharField("línea / solución", max_length=60, default="Otro")
    encargados = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="actividades_encargado",
                                        verbose_name="personal técnico encargado")
    insumos = models.TextField("insumos y equipos", blank=True)
    notificar_a = models.CharField("notificar a", max_length=500, blank=True,
                                   help_text="Correos del cliente que reciben la autorización de ingreso (separados por «;»).")
    trabajo_alturas = models.BooleanField("trabajo en alturas", default=False)
    # 14/12/2026: el cliente ya acordó este día y hora aunque su ficha diga que ese día no puede: no va en rojo
    horario_confirmado = models.BooleanField(
        "el cliente confirmó este horario", default=False,
        help_text="Márquelo si el cliente ya aceptó el día y la hora aunque su disponibilidad diga que no puede.")
    sst = models.BooleanField("acompañamiento SST (HSE)", default=False)
    sst_persona = models.CharField("persona HSE solicitada", max_length=150, blank=True)
    sst_trabajo = models.CharField("tipo de trabajo (justificación HSE)", max_length=200, blank=True)
    sst_duracion = models.CharField("duración prevista", max_length=20, default="medio día",
                                    choices=[(x, x) for x in DURACIONES_SST])
    sst_enviada = models.DateTimeField("solicitud SST enviada", null=True, blank=True)
    # 24/12/2026: visita hecha «de paso» (por cercanía con otra) que no estaba en el cronograma; se registra después
    # desde su acta de SafetyTrack (cronograma/no_programada.py). No se pide autorización ni se avisa a nadie.
    no_programada = models.BooleanField("visita no programada (registrada después)", default=False)
    vehiculo = models.BooleanField("requiere vehículo", default=False)
    # Solicitud del vehículo de JANOTEC (23/11/2026): antes era un correo manual a quien asigna los vehículos
    vehiculo_placa = models.CharField("vehículo", max_length=10, choices=VEHICULOS, blank=True)
    vehiculo_conductor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name="+", verbose_name="conductor")
    vehiculo_hasta = models.DateField("fecha de finalización del recorrido", null=True, blank=True)
    vehiculo_hora_salida = models.TimeField("hora de salida del vehículo", null=True, blank=True)
    vehiculo_enviada = models.DateTimeField("solicitud de vehículo enviada", null=True, blank=True)
    vehiculo_enviado = models.CharField(max_length=200, blank=True, editable=False,
                                        help_text="Lo que se pidió en la última solicitud (si cambia, se envía la actualización).")
    viaticos = models.BooleanField("requiere viáticos", default=False)
    # Autorización de ingreso
    autorizacion = models.CharField(max_length=20, choices=Autorizacion.choices, default=Autorizacion.SIN_ENVIAR)
    autorizacion_enviada = models.DateTimeField(null=True, blank=True)
    autorizacion_respuesta = models.DateTimeField(null=True, blank=True)
    motivo_rechazo = models.CharField("motivo del rechazo", max_length=300, blank=True)
    # Quién respondió la autorización: cualquiera de los correos notificados (principal o copia) puede hacerlo
    respondio_correo = models.EmailField("correo de quien respondió", blank=True)
    respondio_nombre = models.CharField("nombre de quien respondió", max_length=150, blank=True)
    # Sube cuando se reprograma: los enlaces de correos anteriores dejan de valer
    version_enlace = models.PositiveIntegerField(default=1)
    choque = models.CharField("cruce con la disponibilidad del cliente", max_length=300, blank=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["fecha", "hora_inicio", "id"]
        verbose_name = "actividad del cronograma"
        verbose_name_plural = "actividades del cronograma"
        indexes = [models.Index(fields=["fecha"])]

    def __str__(self):
        return f"{self.fecha:%d/%m/%Y} {self.hora_inicio:%H:%M} · {self.cliente}"

    # --- Fechas -------------------------------------------------------------------
    @property
    def inicio(self):
        return timezone.make_aware(datetime.combine(self.fecha, self.hora_inicio))

    @property
    def fin(self):
        return timezone.make_aware(datetime.combine(self.fecha, self.hora_fin))

    @staticmethod
    def lunes_de(dia):
        return dia - timedelta(days=dia.weekday())

    @property
    def ultimo_dia(self):
        return self.fecha_hasta if self.fecha_hasta and self.fecha_hasta > self.fecha else self.fecha

    @property
    def varios_dias(self):
        return self.ultimo_dia > self.fecha

    @property
    def total_dias(self):
        return (self.ultimo_dia - self.fecha).days + 1

    def dias(self):
        return [self.fecha + timedelta(days=i) for i in range(self.total_dias)]

    @staticmethod
    def q_entre(desde, hasta):
        """Las actividades que tocan algún día entre ``desde`` y ``hasta`` (también las de varios días que empezaron antes)."""
        return models.Q(fecha__lte=hasta) & (models.Q(fecha__gte=desde) | models.Q(fecha_hasta__gte=desde))

    @staticmethod
    def q_desde(dia):
        """Las que aún tienen algún día desde ``dia`` en adelante."""
        return models.Q(fecha__gte=dia) | models.Q(fecha_hasta__gte=dia)

    def calcular_choque(self):
        """Explica si el horario cae cuando el cliente no puede recibir la atención, o cuando el experto SST
        ya tiene otra actividad a esa hora (no puede estar en dos sitios)."""
        choque = ""
        for dia in ([] if self.horario_confirmado else self.dias()):  # cada día contra la disponibilidad del cliente
            inicio = timezone.make_aware(datetime.combine(dia, self.hora_inicio))
            fin = timezone.make_aware(datetime.combine(dia, self.hora_fin))
            choque = (self.ticket.choque_con_restricciones(inicio, fin) if self.ticket_id
                      else fuera_de_horario(inicio, fin))
            if choque:
                break
        if not choque and self.sst:
            otra = self.cruce_sst()
            if otra:
                choque = (f"El experto SST{f' ({self.sst_persona})' if self.sst_persona else ''} ya tiene otra actividad: "
                          f"{otra.cliente} de {otra.hora_inicio:%H:%M} a {otra.hora_fin:%H:%M}.")
        self.choque = choque[:300]
        return self.choque

    @property
    def pico_placa(self):
        """Textos de pico y placa del vehículo pedido (vacío si no hay restricción): se pinta en rojo en el cronograma."""
        if not hasattr(self, "_pico_placa"):
            from .picoplaca import para_actividad

            self._pico_placa = para_actividad(self)
        return self._pico_placa

    def cruce_sst(self):
        """La otra actividad con SST que se cruza en el mismo horario (misma persona HSE, o sin persona definida)."""
        otras = Actividad.objects.filter(Actividad.q_entre(self.fecha, self.ultimo_dia), sst=True,
                                         hora_inicio__lt=self.hora_fin, hora_fin__gt=self.hora_inicio).exclude(pk=self.pk)
        if self.sst_persona:
            otras = otras.filter(models.Q(sst_persona__iexact=self.sst_persona) | models.Q(sst_persona=""))
        return otras.first()

    # --- Presentación ---------------------------------------------------------------
    @property
    def es_interna(self):
        """Trabajo interno de JANOTEC (sin ticket, o de una empresa del grupo): sin autorización ni avisos a un cliente."""
        return not self.ticket_id or self.ticket.empresa.es_del_grupo

    @property
    def correos(self):
        if self.es_interna:
            return []
        return [c.strip() for c in self.notificar_a.replace(",", ";").split(";") if c.strip()]

    @property
    def quien_respondio(self):
        """«Nombre (correo)» de quien aceptó o rechazó la visita, para que coordinación sepa quién fue."""
        if not self.respondio_correo:
            return ""
        return f"{self.respondio_nombre} ({self.respondio_correo})" if self.respondio_nombre else self.respondio_correo

    @property
    def en_rojo(self):
        """Como en la plataforma anterior: se resalta lo que necesita atención del coordinador."""
        return (bool(self.choque) or self.autorizacion == self.Autorizacion.RECHAZADA
                or (not self.correos and not self.es_interna and not self.no_programada))

    @property
    def motivo_rojo(self):
        if self.autorizacion == self.Autorizacion.RECHAZADA:
            return "El cliente rechazó la visita" + (f": {self.motivo_rechazo}" if self.motivo_rechazo else ".")
        if self.choque:
            return self.choque
        if not self.correos and not self.es_interna:
            return "Sin correo para notificar al cliente."
        return ""

    @property
    def color_autorizacion(self):
        return {"sin_enviar": "secondary", "enviada": "warning", "aceptada": "success", "rechazada": "danger"}[self.autorizacion]

    def tecnicos(self):
        """El personal técnico encargado de la actividad."""
        return list(self.encargados.all())

    def acompanante_sst(self):
        """El usuario de SST/SIG que acompaña la visita, si la actividad lleva SST: el que coincide con la «persona HSE
        solicitada» (todas sus palabras están en el nombre, sin importar tildes), o el único que haya si no se escribió
        nadie. ``None`` si la persona HSE no es usuario de la plataforma (11/12/2026)."""
        if not self.sst:
            return None
        from accounts.models import Usuario

        candidatos = list(Usuario.personal_sst().order_by("pk"))
        buscado = _palabras(self.sst_persona)
        if not buscado:
            return candidatos[0] if len(candidatos) == 1 else None
        return next((u for u in candidatos
                     if buscado <= _palabras(f"{u.first_name} {u.last_name} {u.username}")), None)

    # --- Valores iniciales desde el ticket -----------------------------------------
    TIPO_POR_TICKET = {"mantenimiento": Tipo.MANTENIMIENTO, "soporte": Tipo.SOPORTE, "requerimiento": Tipo.VISITA,
                       "instalacion": Tipo.INSTALACION}

    @classmethod
    def linea_para(cls, categoria):
        nombre = (str(categoria) if categoria else "").lower()
        for clave, linea in (("cctv", "CCTV / videovigilancia"), ("alarma", "Alarmas / intrusión"),
                             ("acceso", "Control de acceso"), ("solar", "Energía fotovoltaica"),
                             ("fotovolt", "Energía fotovoltaica"), ("redes", "Cableado estructurado"),
                             ("fibra", "Fibra óptica"), ("radio", "Radiocomunicaciones")):
            if clave in nombre:
                return linea
        return "Otro"

    @staticmethod
    def clase_visita(ticket):
        """«levantamiento» (1.ª visita, antes de la propuesta), «instalacion» (propuesta aprobada) o «servicio»."""
        ficha = getattr(ticket, "ficha", None) if ticket else None
        if ficha is None:
            return "servicio"
        return "instalacion" if ficha.etapa == "instalacion" else "levantamiento"

    @property
    def material_de_bodega(self):
        """Instalación con material alistado por bodega: los insumos son lo entregado, no se escriben ni se piden."""
        if self.tipo != self.Tipo.INSTALACION or not self.ticket_id:
            return None
        from inventario.solicitudes import material_para_instalacion
        material = material_para_instalacion(self.ticket)
        return material if material["hay"] else None

    @staticmethod
    def con_aprobadores(ticket, correos):
        """Quien aprueba el ingreso en el cliente (p. ej. Fernando Currea) va primero; sin repetir correos."""
        todos, vistos = [], set()
        for c in [*(ticket.empresa.correos_aprobacion if ticket and ticket.empresa_id else []), *correos]:
            if c.lower() not in vistos:
                vistos.add(c.lower())
                todos.append(c)
        return todos

    @classmethod
    def valores_desde_ticket(cls, ticket):
        """Lo que se llena solo al arrastrar el ticket al cronograma."""
        ficha = getattr(ticket, "ficha", None)
        if ficha is not None:
            tipo = cls.Tipo.INSTALACION if ficha.etapa == "instalacion" else cls.Tipo.VISITA
        else:
            tipo = cls.TIPO_POR_TICKET.get(ticket.tipo, cls.Tipo.SOPORTE)
        valores = {
            "cliente": ticket.empresa.razon_social, "sede": ticket.sede.nombre if ticket.sede else "",
            "actividad": ticket.descripcion, "tipo": tipo, "linea": cls.linea_para(ticket.categoria),
            "notificar_a": " ; ".join(Actividad.con_aprobadores(ticket, ticket.correos_respuesta)),
            "trabajo_alturas": ticket.trabajo_alturas,
            "sst": ticket.acompanamiento_sst, "sst_trabajo": "trabajos en alturas" if ticket.trabajo_alturas else "",
            # La jornada que pidió el cliente (la tarde no aplica el sábado)
            "hora_inicio": "14:00" if ticket.jornada == "tarde" else "08:00",
            "hora_fin": "17:00" if ticket.jornada == "tarde" else "12:00",
        }
        if tipo == cls.Tipo.INSTALACION:
            from inventario.solicitudes import material_para_instalacion
            material = material_para_instalacion(ticket)
            if material["hay"]:
                valores.update(insumos=material["texto"], bodega=True)
        return valores


class Contacto(models.Model):
    """Directorio de la plataforma anterior: a quién se le envía qué (los técnicos son los usuarios)."""

    class Tipo(models.TextChoices):
        ADMINISTRATIVA = "administrativa", "Administrativa (recibe el consolidado de todas las sedes)"
        SST = "sst", "SST (recibe las solicitudes de acompañamiento HSE)"
        VEHICULOS = "vehiculos", "Vehículos (recibe las solicitudes de vehículo)"
        CONTACTO = "contacto", "Contacto (cliente o almacén: se le avisa de sus visitas)"

    nombre = models.CharField("nombre / referencia", max_length=150)
    email = models.EmailField("correo electrónico", blank=True)
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.CONTACTO)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["tipo", "nombre"]
        verbose_name = "contacto del directorio"
        verbose_name_plural = "directorio"

    def __str__(self):
        return self.nombre

    @classmethod
    def correo_de(cls, tipo, respaldo=""):
        """El correo del primer contacto activo de ese tipo; si no hay, el de la configuración (.env)."""
        c = cls.objects.filter(tipo=tipo, activo=True).exclude(email="").first()
        return c.email if c else respaldo

    @classmethod
    def correos_de(cls, tipo, respaldo=""):
        """Todos los correos activos de ese tipo (p. ej. logística con dos buzones); si no hay, el del .env."""
        correos = list(dict.fromkeys(cls.objects.filter(tipo=tipo, activo=True).exclude(email="")
                                     .order_by("pk").values_list("email", flat=True)))
        return correos or [c.strip() for c in (respaldo or "").split(",") if c.strip()]


def nuevo_token_enlace():
    return secrets.token_urlsafe(32)


class EnlaceCronograma(models.Model):
    """Enlace permanente de solo lectura para quien no usa la plataforma (dirección administrativa, gerencia…).

    Hay uno activo a la vez: si se filtra se revoca y se crea otro.
    """

    token = models.CharField(max_length=64, unique=True, default=nuevo_token_enlace, editable=False)
    activo = models.BooleanField(default=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)
    ultimo_acceso = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creado"]
        verbose_name = "enlace del cronograma"
        verbose_name_plural = "enlaces del cronograma"

    def __str__(self):
        return f"Enlace del {self.creado:%d/%m/%Y}"

    def registrar_acceso(self):
        """La página se refresca sola: se anota cada 5 minutos para no escribir en cada consulta."""
        ahora = timezone.now()
        if not self.ultimo_acceso or ahora - self.ultimo_acceso > timedelta(minutes=5):
            EnlaceCronograma.objects.filter(pk=self.pk).update(ultimo_acceso=ahora)


class ConfiguracionEnvio(models.Model):
    """Configuración del envío (antes protegida con clave en la plataforma anterior; aquí solo el área técnica)."""

    class Semana(models.TextChoices):
        SIGUIENTE = "siguiente", "La semana siguiente"
        ACTUAL = "actual", "La semana en curso"

    HORAS = [("jue-14", "Jueves 2:00 p. m."), ("jue-16", "Jueves 4:00 p. m."), ("jue-17", "Jueves 5:00 p. m.")]

    envio_automatico = models.BooleanField("envío automático del jueves", default=True,
                                           help_text="Apagado: el comando programado no envía nada.")
    hora = models.CharField("día y hora programada", max_length=10, choices=HORAS, default="jue-16",
                            help_text="Informativo: la hora real la fija la tarea programada en el servidor.")
    semana_objetivo = models.CharField("¿qué semana se envía?", max_length=10, choices=Semana.choices,
                                       default=Semana.SIGUIENTE)
    remitente = models.CharField("remite como", max_length=150, default="Dirección TIC · JANOTEC S.A.S.")
    avisar_contactos = models.BooleanField(
        "incluir aviso a contactos/clientes en el envío", default=False,
        help_text="Los clientes ya reciben la autorización de ingreso de cada visita; actívelo si también deben "
                  "recibir el resumen semanal de sus visitas.")

    class Meta:
        verbose_name = "configuración del envío"
        verbose_name_plural = "configuración del envío"

    def __str__(self):
        return "Configuración del envío"

    @classmethod
    def actual(cls):
        return cls.objects.get_or_create(pk=1)[0]


def ruta_evidencia_horas(instancia, nombre):
    """Las fotos de las horas extras van por mes: horas_extras/2026/11/<archivo>."""
    hoy = timezone.localdate()
    return f"horas_extras/{hoy:%Y/%m}/{nombre}"


class ReporteHorasExtra(models.Model):
    """Auto reporte de salida a campo (antes un Google Forms), en dos momentos y con una foto en cada uno:

    * **Inicio**: la hora registrada al comenzar, sin franjas según el medio de transporte.
    * **Fin**: la hora en que termina, con su foto y la ubicación, esté donde esté. Hasta que no se cierre, no suma horas.
    """

    class Rol(models.TextChoices):
        BUS = "bus", "Bus"
        CONDUCTOR = "conductor", "Conductor"
        ACOMPANANTE = "acompanante", "Acompañante"

    class Validacion(models.TextChoices):
        """Estado de revisión del registro de horas extras."""
        VERIFICADO = "verificado", "Verificado (en el momento, con foto y ubicación)"
        POR_VALIDAR = "por_validar", "Por validar"
        APROBADO = "aprobado", "Aprobado"
        RECHAZADO = "rechazado", "Rechazado (no suma)"
        ANTERIOR = "anterior", "Registrado antes de la validación"

    colaborador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="horas_extras")
    envio_movil = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    fecha = models.DateField(default=timezone.localdate)
    rol = models.CharField("en esta salida fue", max_length=12, choices=Rol.choices, blank=True)
    hora_salida = models.TimeField("hora de inicio")
    evidencia_salida = models.ImageField("foto del inicio", upload_to=ruta_evidencia_horas, blank=True,
                                         help_text="Una foto del lugar donde está al iniciar (el vehículo, la sede, la tarea).")
    hora_llegada = models.TimeField("hora de fin", null=True, blank=True)
    evidencia_llegada = models.ImageField("foto del fin", upload_to=ruta_evidencia_horas, blank=True)
    cerrado_en = models.DateTimeField("fin registrado", null=True, blank=True)
    cliente = models.CharField("cliente al que se dirige", max_length=200)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                       related_name="+")
    creado = models.DateTimeField(auto_now_add=True)
    # --- Validación de cada momento: en el momento (hora del servidor + ubicación) o tardío (con motivo) ---
    salida_tardia = models.BooleanField("inicio registrado tarde", default=False)
    motivo_salida = models.TextField("por qué no registró el inicio a tiempo", blank=True)
    lat_salida = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    lon_salida = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    precision_salida = models.PositiveIntegerField("precisión del GPS al iniciar (m)", null=True, blank=True)
    llegada_tardia = models.BooleanField("fin registrado tarde", default=False)
    motivo_llegada = models.TextField("por qué no registró el fin a tiempo", blank=True)
    lat_llegada = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    lon_llegada = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    precision_llegada = models.PositiveIntegerField("precisión del GPS al regresar (m)", null=True, blank=True)
    cerrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", verbose_name="registró el fin")
    validacion = models.CharField(max_length=12, choices=Validacion.choices, default=Validacion.POR_VALIDAR, db_index=True)
    validado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+")
    validado_en = models.DateTimeField(null=True, blank=True)
    nota_validacion = models.CharField("nota de la validación", max_length=300, blank=True)

    class Meta:
        ordering = ["-fecha", "-hora_salida"]
        verbose_name = "reporte de horas extras"
        verbose_name_plural = "reportes de horas extras"

    def __str__(self):
        return f"{self.colaborador} · {self.fecha:%d/%m/%Y} · {self.cliente}"

    @property
    def abierto(self):
        """Inició pero todavía no registró el fin."""
        return self.hora_llegada is None

    @property
    def rol_corto(self):
        if self.rol == "propio":  # Registros guardados con la opción anterior.
            return "En vehículo propio"
        return self.get_rol_display() if self.rol else "—"

    @property
    def minutos(self):
        """Minutos del inicio al fin; 0 mientras esté abierto o si la coordinación lo rechazó."""
        if self.hora_llegada is None or self.validacion == self.Validacion.RECHAZADO:
            return 0
        salida = self.hora_salida.hour * 60 + self.hora_salida.minute
        llegada = self.hora_llegada.hour * 60 + self.hora_llegada.minute
        if llegada < salida:  # si termina después de medianoche, sigue contando
            llegada += 24 * 60
        return llegada - salida

    @property
    def duracion(self):
        return f"{self.minutos // 60}:{self.minutos % 60:02d}"


class SolicitudViaticos(models.Model):
    """Viáticos que necesita el personal para ir a la sede de un cliente (alimentación, transporte, gasolina u otros).
    Los gestiona por completo el área financiera: le llega el aviso, los entrega y la marca como gestionada.

    Se pide al programar la actividad en el cronograma (casillas «Viáticos SST/SGI» y «Viáticos técnicos») o desde el
    ticket. Puede ser para el personal SST/SGI, para el personal técnico o para los dos."""

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de financiera"
        GESTIONADA = "gestionada", "Gestionada por financiera"
        CANCELADA = "cancelada", "Cancelada (ya no se necesitan)"

    CONCEPTOS = (("alimentacion", "Alimentación"), ("transporte", "Transporte"), ("gasolina", "Gasolina"), ("otros", "Otros"))

    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True, related_name="viaticos")
    actividad = models.OneToOneField(Actividad, on_delete=models.SET_NULL, null=True, blank=True, related_name="solicitud_viaticos")
    fecha = models.DateField("fecha del desplazamiento")
    destino = models.CharField("cliente y sede", max_length=300)
    para_sst = models.BooleanField("personal SST / SGI", default=False)
    para_tecnicos = models.BooleanField("personal técnico", default=False)
    personas = models.CharField("quiénes van", max_length=500, blank=True)
    alimentacion = models.BooleanField("alimentación", default=False)
    transporte = models.BooleanField("transporte", default=False)
    gasolina = models.BooleanField("gasolina", default=False)
    otros = models.BooleanField("otros", default=False)
    detalle = models.CharField("detalle u otros conceptos", max_length=300, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    solicitada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    envio_movil = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    # Lo que registra financiera al gestionarla
    valor_entregado = models.DecimalField("valor entregado", max_digits=12, decimal_places=2, null=True, blank=True)
    nota_financiera = models.CharField("nota de financiera", max_length=300, blank=True)
    soporte = models.FileField("soporte (opcional)", upload_to="viaticos/%Y/%m/", blank=True)
    gestionada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    gestionada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["fecha", "pk"]
        verbose_name = "solicitud de viáticos"
        verbose_name_plural = "solicitudes de viáticos"

    def __str__(self):
        return f"Viáticos {self.numero} · {self.destino}"

    @property
    def numero(self):
        return f"VI-{self.pk:05d}" if self.pk else "VI-nueva"

    @property
    def dias_texto(self):
        """«del 14/12/2026» o, si la visita dura varios días, «del 14/12/2026 al 15/12/2026 (2 días)» (14/12/2026)."""
        a = self.actividad
        if a is not None and a.varios_dias and a.fecha == self.fecha:
            return f"del {a.fecha:%d/%m/%Y} al {a.ultimo_dia:%d/%m/%Y} ({a.total_dias} días)"
        return f"del {self.fecha:%d/%m/%Y}"

    def get_absolute_url(self):
        from django.urls import reverse

        return reverse("cronograma:viaticos") + f"#vi-{self.pk}"

    @property
    def para_texto(self):
        """«Personal SST/SGI y personal técnico», «Personal técnico»…"""
        partes = [x for x, si in (("personal SST/SGI", self.para_sst), ("personal técnico", self.para_tecnicos)) if si]
        texto = " y ".join(partes)
        return (texto[0].upper() + texto[1:]) if texto else "Sin definir"

    @property
    def conceptos_texto(self):
        nombres = [n for c, n in self.CONCEPTOS if getattr(self, c)]
        texto = ", ".join(nombres) or "Por definir"
        return texto + (f" ({self.detalle})" if self.detalle else "")


# ---------------------------------------------------------------------------------------------------------------------
# Plan de mantenimiento por sede
# ---------------------------------------------------------------------------------------------------------------------
class PlanMantenimiento(models.Model):
    """Mantenimiento preventivo de un sistema en una sede, con su frecuencia.

    Unos días antes de la fecha (``settings.MANTENIMIENTO_DIAS_ANTES``) la plataforma crea sola el ticket de
    mantenimiento, que llega a «Recepción» para programarlo; la siguiente fecha se corre según la frecuencia
    (ver ``cronograma/mantenimiento.py``). El contrato es opcional: si lo hay, se registra su número y vigencia.
    """

    class Sistema(models.TextChoices):
        """Los sistemas que JANOTEC mantiene."""
        CCTV = "cctv", "CCTV / videovigilancia"
        ALARMA = "alarma", "Alarma de intrusión"
        ACCESO = "acceso", "Control de acceso"
        RED = "red", "Fibra óptica / red"
        FOTOVOLTAICA = "fotovoltaica", "Energía fotovoltaica"
        RADIO = "radio", "Radiocomunicaciones"
        OTRO = "otro", "Otro"

    class Frecuencia(models.IntegerChoices):
        """Cada cuántos meses se hace."""
        MENSUAL = 1, "Mensual"
        BIMESTRAL = 2, "Bimestral"
        TRIMESTRAL = 3, "Trimestral"
        CUATRIMESTRAL = 4, "Cuatrimestral"
        SEMESTRAL = 6, "Semestral"
        ANUAL = 12, "Anual"

    sede = models.ForeignKey("accounts.Sede", on_delete=models.CASCADE, related_name="planes_mantenimiento")
    sistema = models.CharField(max_length=15, choices=Sistema.choices)
    detalle = models.CharField("qué incluye", max_length=200, blank=True,
                               help_text="Ej.: 16 cámaras y NVR; limpieza, ajuste de ángulos y revisión de grabación.")
    frecuencia = models.PositiveSmallIntegerField(choices=Frecuencia.choices, default=Frecuencia.SEMESTRAL)
    proxima = models.DateField("próximo mantenimiento")
    ultimo_realizado = models.DateField(
        "último mantenimiento realizado", null=True, blank=True,
        help_text="El último que se hizo. Se actualiza solo con el acta del mantenimiento; aquí se anota el anterior "
                  "a la plataforma.")
    aviso_para = models.DateField("aviso enviado para la fecha", null=True, blank=True, editable=False,
                                  help_text="Ya se avisó a coordinación del mantenimiento de esta fecha (no se repite).")
    activo = models.BooleanField(default=True, help_text="Desmarque si la sede ya no tiene el mantenimiento.")
    # Contrato (opcional)
    con_contrato = models.BooleanField("cubierto por contrato", default=False)
    contrato = models.CharField("n.º o nombre del contrato", max_length=100, blank=True)
    contrato_vence = models.DateField("el contrato vence", null=True, blank=True)
    valor = models.DecimalField("valor por visita (antes de IVA)", max_digits=14, decimal_places=0, null=True, blank=True,
                                help_text="Opcional: lo que se cobra por cada mantenimiento si no está en el contrato.")
    observaciones = models.TextField(blank=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["proxima", "sede__empresa__razon_social", "sede__nombre"]
        verbose_name = "plan de mantenimiento"
        verbose_name_plural = "planes de mantenimiento"
        constraints = [models.UniqueConstraint(fields=["sede", "sistema"], name="un_plan_por_sistema_y_sede")]

    def __str__(self):
        return f"{self.get_sistema_display()} · {self.sede.empresa} · {self.sede}"

    @property
    def contrato_vencido(self):
        """Tiene contrato y ya pasó su vigencia."""
        return bool(self.con_contrato and self.contrato_vence and self.contrato_vence < timezone.localdate())

    @property
    def estado(self):
        """Semáforo del plan: «programado» (hay ticket abierto), «vencido», «proximo» (dentro del aviso) o «al_dia»."""
        from django.conf import settings as conf

        if not self.activo:
            return "inactivo"
        if self.en_curso:
            return "programado"
        hoy = timezone.localdate()
        if self.proxima < hoy:
            return "vencido"
        if self.proxima <= hoy + timedelta(days=int(getattr(conf, "MANTENIMIENTO_DIAS_ANTES", 15))):
            return "proximo"
        return "al_dia"

    @property
    def ultima(self):
        """La última ejecución cerrada (None si nunca se ha hecho por la plataforma)."""
        return self.ejecuciones.filter(ticket__estado="cerrado").select_related("ticket").order_by("-fecha_prevista").first()

    @property
    def en_curso(self):
        """La ejecución cuyo ticket sigue abierto (None si no hay)."""
        return (self.ejecuciones.exclude(ticket__estado__in=["cerrado", "cancelado"]).exclude(ticket=None)
                .select_related("ticket").order_by("-fecha_prevista").first())


class EjecucionMantenimiento(models.Model):
    """Cada vez que el plan generó su ticket: la fecha que tocaba y el ticket con el que se atiende."""

    plan = models.ForeignKey(PlanMantenimiento, on_delete=models.CASCADE, related_name="ejecuciones")
    fecha_prevista = models.DateField("fecha que tocaba")
    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_prevista"]
        verbose_name = "mantenimiento generado"
        verbose_name_plural = "mantenimientos generados"

    def __str__(self):
        return f"{self.plan} · {self.fecha_prevista:%d/%m/%Y}"

    @property
    def a_tiempo(self):
        """Se cerró a más tardar en el mes siguiente a la fecha prevista (None si no se ha cerrado)."""
        t = self.ticket
        if not t or t.estado != "cerrado" or not t.fecha_cierre:
            return None
        return timezone.localtime(t.fecha_cierre).date() <= self.fecha_prevista + timedelta(days=30)


# ---------------------------------------------------------------------------------------------------------------------
# Equipos instalados en las sedes de los clientes (hoja de vida) — 23/11/2026
# ---------------------------------------------------------------------------------------------------------------------
def ruta_foto_equipo(instancia, nombre):
    ext = os.path.splitext(nombre)[1].lower()[:10]
    return f"equipos_instalados/{instancia.sede_id}/{uuid.uuid4().hex}{ext}"


class EquipoInstalado(models.Model):
    """Un equipo instalado en la sede de un cliente, ordenado por sistema (CCTV, alarma, acceso…).

    Lo carga la coordinación técnica, campo por campo (no al azar). En el acta de soporte se elige de la lista de la
    sede en «Equipos intervenidos», y cada acta queda en su hoja de vida (``EquipoActa.equipo_instalado``).
    El mantenimiento va por sede y sistema (``PlanMantenimiento``): todos los equipos del sistema van en la misma visita.
    """

    class Propiedad(models.TextChoices):
        CLIENTE = "cliente", "Del cliente"
        ALQUILER = "alquiler", "Alquilado (de JANOTEC)"
        COMODATO = "comodato", "En comodato (de JANOTEC)"

    class Estado(models.TextChoices):
        OPERATIVO = "operativo", "Operativo"
        CON_FALLA = "con_falla", "Con falla"
        FUERA = "fuera", "Fuera de servicio"
        RETIRADO = "retirado", "Retirado"

    sede = models.ForeignKey("accounts.Sede", on_delete=models.PROTECT, related_name="equipos_instalados")
    sistema = models.CharField(max_length=15, choices=PlanMantenimiento.Sistema.choices)
    tipo = models.CharField("equipo", max_length=100, help_text="Ej.: Cámara domo, NVR, Panel de alarma, Lectora.")
    marca = models.CharField(max_length=80, blank=True)
    modelo = models.CharField("modelo o referencia", max_length=100, blank=True)
    serial = models.CharField(max_length=100, blank=True, db_index=True)
    ubicacion = models.CharField("ubicación en la sede", max_length=150,
                                 help_text="Dónde está: Ej.: Portería principal, Parqueadero sótano 1, Rack del 2.º piso.")
    caracteristicas = models.TextField(
        "características técnicas", blank=True,
        help_text="Lo que sirve en una visita: resolución, canales, IP, capacidad del disco, zonas, firmware…")
    foto = models.ImageField(upload_to=ruta_foto_equipo, blank=True)
    propiedad = models.CharField("¿de quién es?", max_length=10, choices=Propiedad.choices, default=Propiedad.CLIENTE)
    placa = models.CharField("placa de inventario JANOTEC", max_length=40, blank=True,
                             help_text="Solo si es de JANOTEC (alquiler o comodato).")
    fecha_instalacion = models.DateField("fecha de instalación", null=True, blank=True)
    garantia_hasta = models.DateField("garantía hasta", null=True, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.OPERATIVO)
    observaciones = models.TextField(blank=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sistema", "ubicacion", "tipo"]
        verbose_name = "equipo instalado"
        verbose_name_plural = "equipos instalados"

    def __str__(self):
        partes = [self.tipo, " ".join(x for x in (self.marca, self.modelo) if x)]
        return " · ".join(x for x in partes + [self.ubicacion] if x)

    @property
    def de_janotec(self):
        return self.propiedad != self.Propiedad.CLIENTE

    @property
    def en_servicio(self):
        return self.estado != self.Estado.RETIRADO


class PicoPlaca(models.Model):
    """Regla de pico y placa de una ciudad para vehículos particulares (24/12/2026).

    El cronograma no deja pedir un vehículo de JANOTEC en un día y franja en que su placa tiene restricción.
    Las reglas que propone la IA (cronograma/picoplaca.py, comando revisar_pico_placa) llegan sin aprobar y no
    cuentan hasta que el Coordinador TIC las revisa contra el decreto y las aprueba.
    """

    DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]

    ciudad = models.CharField("ciudad o municipio", max_length=100)
    decreto = models.CharField("decreto o norma", max_length=150, blank=True)
    desde = models.DateField("rige desde")
    hasta = models.DateField("rige hasta", null=True, blank=True, help_text="Vacío si el decreto no tiene fecha final.")
    lunes = models.CharField("lunes: dígitos", max_length=20, blank=True, help_text="Últimos dígitos restringidos, p. ej. 5,6")
    martes = models.CharField("martes: dígitos", max_length=20, blank=True)
    miercoles = models.CharField("miércoles: dígitos", max_length=20, blank=True)
    jueves = models.CharField("jueves: dígitos", max_length=20, blank=True)
    viernes = models.CharField("viernes: dígitos", max_length=20, blank=True)
    sabado = models.CharField("sábado: dígitos", max_length=20, blank=True)
    domingo = models.CharField("domingo: dígitos", max_length=20, blank=True)
    # 24/12/2026: Bogotá no rota por día de la semana sino por fecha par o impar
    class Modo(models.TextChoices):
        SEMANA = "semana", "Por día de la semana (lunes, martes…)"
        PAR_IMPAR = "par_impar", "Por fecha par o impar (como Bogotá)"

    modo = models.CharField("tipo de rotación", max_length=10, choices=Modo.choices, default=Modo.SEMANA)
    pares = models.CharField("fechas pares: dígitos restringidos", max_length=20, blank=True,
                             help_text="Solo para rotación par/impar. Bogotá: en fechas pares no circulan 1,2,3,4,5")
    impares = models.CharField("fechas impares: dígitos restringidos", max_length=20, blank=True,
                               help_text="Bogotá: en fechas impares no circulan 6,7,8,9,0")
    dias_sin_medida = models.CharField("días sin medida", max_length=300, blank=True,
                                       help_text="Fechas en que se levanta, AAAA-MM-DD separadas por coma (p. ej. 2026-12-31)")
    franjas = models.CharField("horario", max_length=100, default="06:30-09:30, 17:00-20:00",
                               help_text="Franjas separadas por coma, en formato 24 h: 06:30-09:30, 17:00-20:00")
    aplica_festivos = models.BooleanField("también aplica en festivos", default=False)
    placas_exentas = models.CharField("placas exentas", max_length=100, blank=True,
                                      help_text="Placas de JANOTEC con permiso o exención inscrita (separadas por coma).")
    fuente = models.URLField("fuente", max_length=500, blank=True)
    notas = models.TextField(blank=True)
    aprobada = models.BooleanField("aprobada", default=True,
                                   help_text="Solo las reglas aprobadas bloquean el cronograma.")
    propuesta_ia = models.BooleanField("propuesta por la IA", default=False, editable=False)
    revisada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+", editable=False)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "regla de pico y placa"
        verbose_name_plural = "pico y placa"
        ordering = ["ciudad", "-desde"]

    def __str__(self):
        hasta = f"{self.hasta:%d/%m/%Y}" if self.hasta else "sin fecha final"
        return f"{self.ciudad} · {self.desde:%d/%m/%Y} a {hasta}"

    def digitos(self, dia):
        """Últimos dígitos restringidos ese día (conjunto de str)."""
        if dia.isoformat() in {d.strip() for d in (self.dias_sin_medida or "").split(",")}:
            return set()
        if self.modo == self.Modo.PAR_IMPAR:
            if dia.weekday() >= 5 and not (getattr(self, self.DIAS[dia.weekday()]) or "").strip():
                return set()  # fin de semana sin medida (salvo que se marque el día)
            texto = self.pares if dia.day % 2 == 0 else self.impares
        else:
            texto = getattr(self, self.DIAS[dia.weekday()]) or ""
        return {c for c in texto or "" if c.isdigit()}

    def tabla(self):
        """[(día, dígitos)] para mostrar la rotación."""
        if self.modo == self.Modo.PAR_IMPAR:
            return [("Fechas pares (lun-vie)", self.pares), ("Fechas impares (lun-vie)", self.impares)]
        nombres = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
        return [(n, getattr(self, d)) for n, d in zip(nombres, self.DIAS) if getattr(self, d)]

    def lista_franjas(self):
        """[(time inicio, time fin)] leídas de ``franjas``."""
        from datetime import time

        salida = []
        for parte in (self.franjas or "").split(","):
            try:
                a, b = parte.strip().split("-")
                ha, ma = (int(x) for x in a.strip().split(":"))
                hb, mb = (int(x) for x in b.strip().split(":"))
                salida.append((time(ha, ma), time(hb, mb)))
            except ValueError:
                continue
        return salida

    def exenta(self, placa):
        return placa.upper() in {p.strip().upper() for p in (self.placas_exentas or "").split(",") if p.strip()}

    def rige(self, dia):
        return self.desde <= dia and (self.hasta is None or dia <= self.hasta)


class RevisionPicoPlaca(models.Model):
    """Última vez que la IA revisó el pico y placa de un municipio (para no repetir consultas sin necesidad)."""

    clave = models.CharField(max_length=100, unique=True)  # nombre normalizado: «yopal», «bogota»
    ciudad = models.CharField(max_length=100)
    departamento = models.CharField(max_length=100, blank=True)
    revisada = models.DateTimeField()
    hay_medida = models.BooleanField(null=True)
    resultado = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "revisión de pico y placa"
        verbose_name_plural = "revisiones de pico y placa"
        ordering = ["ciudad"]

    def __str__(self):
        return f"{self.ciudad}: {self.resultado}"
