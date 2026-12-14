"""Contratación pública (SECOP II): en qué procesos puede participar JANOTEC y qué le falta en los demás (11/12/2026).

Tres partes:

1. Perfil de la empresa (lo que pide un pliego): RUP y sus códigos UNSPSC, experiencia en contratos, certificaciones,
   personal clave e indicadores financieros. Se diligencia una vez y se mantiene al día.
2. Procesos: se traen de los datos abiertos del SECOP II (datos.gov.co) y, si se quiere una revisión a fondo, se le sube
   el pliego en PDF. Cada revisión (con Claude) deja la lista de requisitos con «cumple / no cumple / falta información»
   y el motivo.
3. Lo que nos falta (brechas): cada requisito que no se cumple queda unido a una brecha con nombre corto
   («Certificación ISO 9001», «Experiencia en CCTV mayor a 500 SMMLV»…). La misma brecha se suma cada vez que otro
   proceso la pide, para planear capacitaciones, certificaciones o alianzas y cumplir en el siguiente.

El módulo solo revisa y recomienda: postularse lo hace una persona en el SECOP.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


class PerfilEmpresa(models.Model):
    """Los datos de JANOTEC que se comparan con los requisitos de cada proceso (un solo registro)."""
    razon_social = models.CharField("razón social", max_length=200, default="JANO TEC S.A.S.")
    nit = models.CharField("NIT", max_length=30, blank=True)
    fecha_constitucion = models.DateField("fecha de constitución", null=True, blank=True)
    tamano = models.CharField("tamaño de empresa", max_length=40, blank=True,
                              help_text="Micro, pequeña, mediana o grande (como figura en el RUP). Sirve para los "
                                        "procesos limitados a mipymes.")
    rup_numero = models.CharField("número de inscripción en el RUP", max_length=60, blank=True)
    rup_vigente_hasta = models.DateField("RUP en firme y renovado hasta", null=True, blank=True)
    departamentos = models.CharField("departamentos donde opera", max_length=300, blank=True,
                                     help_text="Separados por coma. Sirve para traer y ordenar procesos.")
    palabras_clave = models.CharField(
        "palabras de búsqueda", max_length=500, blank=True,
        help_text="Separadas por coma: lo que JANOTEC hace (CCTV, cableado estructurado, control de acceso, redes, "
                  "mantenimiento de equipos…). Se buscan en el objeto de los procesos.")
    valor_minimo = models.DecimalField("valor mínimo de interés", max_digits=16, decimal_places=0, null=True, blank=True)
    valor_maximo = models.DecimalField("valor máximo de interés", max_digits=16, decimal_places=0, null=True, blank=True,
                                       help_text="Procesos por encima de este valor se marcan como fuera de alcance.")
    # Indicadores financieros y organizacionales del RUP (del último corte)
    corte_financiero = models.DateField("corte de los estados financieros", null=True, blank=True)
    activo_total = models.DecimalField("activo total", max_digits=16, decimal_places=0, null=True, blank=True)
    patrimonio = models.DecimalField(max_digits=16, decimal_places=0, null=True, blank=True)
    capital_trabajo = models.DecimalField("capital de trabajo", max_digits=16, decimal_places=0, null=True, blank=True)
    indice_liquidez = models.DecimalField("índice de liquidez", max_digits=8, decimal_places=2, null=True, blank=True)
    nivel_endeudamiento = models.DecimalField("nivel de endeudamiento (%)", max_digits=6, decimal_places=2,
                                              null=True, blank=True)
    cobertura_intereses = models.DecimalField("razón de cobertura de intereses", max_digits=10, decimal_places=2,
                                              null=True, blank=True, help_text="Vacío si no tiene gastos de intereses.")
    rentabilidad_patrimonio = models.DecimalField("rentabilidad del patrimonio", max_digits=6, decimal_places=3,
                                                  null=True, blank=True)
    rentabilidad_activo = models.DecimalField("rentabilidad del activo", max_digits=6, decimal_places=3,
                                              null=True, blank=True)
    notas = models.TextField("otras capacidades", blank=True,
                             help_text="Lo que un pliego podría pedir y no está arriba: pólizas que puede expedir, "
                                       "sedes, flota, alianzas, software licenciado…")
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "perfil de la empresa"
        verbose_name_plural = "perfil de la empresa"

    def __str__(self):
        return self.razon_social

    @classmethod
    def actual(cls):
        perfil = cls.objects.order_by("pk").first()
        return perfil or cls.objects.create()

    def lista(self, campo):
        return [p.strip() for p in (getattr(self, campo) or "").split(",") if p.strip()]


class CodigoUNSPSC(models.Model):
    """Un código del Clasificador de Bienes y Servicios inscrito en el RUP de JANOTEC."""
    perfil = models.ForeignKey(PerfilEmpresa, on_delete=models.CASCADE, related_name="codigos")
    codigo = models.CharField("código", max_length=8, help_text="8 dígitos (producto) o 6 (clase), p. ej. 43222600.")
    descripcion = models.CharField("descripción", max_length=200, blank=True)

    class Meta:
        ordering = ["codigo"]
        verbose_name = "código UNSPSC del RUP"
        verbose_name_plural = "códigos UNSPSC del RUP"

    def __str__(self):
        return f"{self.codigo} {self.descripcion}".strip()


class ExperienciaContrato(models.Model):
    """Un contrato ejecutado que acredita experiencia (idealmente inscrito en el RUP)."""
    perfil = models.ForeignKey(PerfilEmpresa, on_delete=models.CASCADE, related_name="experiencias")
    contratante = models.CharField(max_length=200)
    objeto = models.TextField()
    valor = models.DecimalField("valor ejecutado (pesos)", max_digits=16, decimal_places=0, null=True, blank=True)
    valor_smmlv = models.DecimalField("valor en SMMLV", max_digits=10, decimal_places=2, null=True, blank=True,
                                      help_text="Como figura en el RUP; los pliegos suelen pedir la experiencia en SMMLV.")
    fecha_inicio = models.DateField("inicio", null=True, blank=True)
    fecha_fin = models.DateField("terminación", null=True, blank=True)
    codigos = models.CharField("códigos UNSPSC", max_length=300, blank=True, help_text="Separados por coma.")
    en_rup = models.BooleanField("inscrito en el RUP", default=True)
    es_publico = models.BooleanField("contratante público", default=False)
    soporte = models.FileField("certificación o acta de liquidación", upload_to="secop/experiencia/", blank=True)

    class Meta:
        ordering = ["-fecha_fin", "-pk"]
        verbose_name = "contrato de experiencia"
        verbose_name_plural = "experiencia en contratos"

    def __str__(self):
        return f"{self.contratante}: {self.objeto[:60]}"


class Certificacion(models.Model):
    """Una certificación de la empresa (ISO, RETIE, habilitaciones…) o de una persona del equipo."""
    class Tipo(models.TextChoices):
        EMPRESA = "empresa", "De la empresa"
        PERSONAL = "personal", "De una persona"

    perfil = models.ForeignKey(PerfilEmpresa, on_delete=models.CASCADE, related_name="certificaciones")
    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.EMPRESA)
    nombre = models.CharField(max_length=200, help_text="P. ej. ISO 9001:2015, Trabajo seguro en alturas, CCNA.")
    titular = models.CharField(max_length=200, blank=True, help_text="La persona, si es una certificación personal.")
    emisor = models.CharField("emitida por", max_length=200, blank=True)
    vigente_hasta = models.DateField(null=True, blank=True)
    soporte = models.FileField(upload_to="secop/certificaciones/", blank=True)

    class Meta:
        ordering = ["tipo", "nombre"]
        verbose_name = "certificación"
        verbose_name_plural = "certificaciones"

    def __str__(self):
        return f"{self.nombre} ({self.titular})" if self.titular else self.nombre

    @property
    def vigente(self):
        return self.vigente_hasta is None or self.vigente_hasta >= timezone.localdate()


class PersonalClave(models.Model):
    """Una persona del equipo que se puede ofrecer como personal mínimo de un proceso."""
    perfil = models.ForeignKey(PerfilEmpresa, on_delete=models.CASCADE, related_name="personal")
    nombre = models.CharField(max_length=200)
    cargo = models.CharField(max_length=120, blank=True)
    profesion = models.CharField("profesión o formación", max_length=200, blank=True)
    tarjeta_profesional = models.BooleanField("tiene tarjeta o matrícula profesional", default=False)
    anios_experiencia = models.PositiveSmallIntegerField("años de experiencia", null=True, blank=True)
    detalle = models.TextField("estudios, cursos y experiencia específica", blank=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "persona del personal clave"
        verbose_name_plural = "personal clave"

    def __str__(self):
        return f"{self.nombre} · {self.cargo}" if self.cargo else self.nombre


class Proceso(models.Model):
    """Un proceso de contratación del SECOP II (tal como lo publican los datos abiertos) y su seguimiento interno."""
    class Seguimiento(models.TextChoices):
        NUEVO = "nuevo", "Nuevo"
        EN_REVISION = "en_revision", "En revisión"
        PREPARANDO = "preparando", "Preparando oferta"
        POSTULADO = "postulado", "Nos postulamos"
        GANADO = "ganado", "Ganado"
        PERDIDO = "perdido", "No ganado"
        DESCARTADO = "descartado", "Descartado"

    id_proceso = models.CharField("ID del proceso", max_length=40, unique=True)
    referencia = models.CharField(max_length=200, blank=True)
    id_portafolio = models.CharField("ID del portafolio", max_length=40, blank=True)
    entidad = models.CharField(max_length=300)
    nit_entidad = models.CharField(max_length=30, blank=True)
    departamento = models.CharField(max_length=100, blank=True)
    ciudad = models.CharField(max_length=100, blank=True)
    nombre = models.CharField(max_length=500, blank=True)
    descripcion = models.TextField("objeto", blank=True)
    modalidad = models.CharField(max_length=150, blank=True)
    tipo_contrato = models.CharField("tipo de contrato", max_length=150, blank=True)
    fase = models.CharField(max_length=150, blank=True)
    estado = models.CharField("estado en el SECOP", max_length=60, blank=True)
    precio_base = models.DecimalField(max_digits=18, decimal_places=0, null=True, blank=True)
    duracion = models.CharField(max_length=60, blank=True)
    fecha_publicacion = models.DateTimeField(null=True, blank=True)
    fecha_cierre = models.DateTimeField("recepción de ofertas", null=True, blank=True)
    codigo_unspsc = models.CharField("código UNSPSC principal", max_length=20, blank=True)
    categorias_adicionales = models.TextField(blank=True)
    url = models.URLField("enlace en el SECOP", max_length=500, blank=True)
    datos = models.JSONField("registro de datos abiertos", default=dict, blank=True)
    traido = models.DateTimeField("traído", auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    # Afinidad sin IA (prefiltro.py): para ordenar la lista antes de gastar saldo en revisiones
    afinidad = models.PositiveSmallIntegerField(default=0)
    motivos_afinidad = models.JSONField(default=list, blank=True)
    # Seguimiento interno
    seguimiento = models.CharField(max_length=20, choices=Seguimiento.choices, default=Seguimiento.NUEVO)
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["-afinidad", "fecha_cierre", "-fecha_publicacion"]
        verbose_name = "proceso del SECOP"
        verbose_name_plural = "procesos del SECOP"

    def __str__(self):
        return f"{self.id_proceso} · {self.entidad}"

    @property
    def cerrado(self):
        return bool(self.fecha_cierre and self.fecha_cierre < timezone.now())

    @property
    def ultima_evaluacion(self):
        return self.evaluaciones.order_by("-creada").first()

    @property
    def texto_documentos(self):
        """El texto de los documentos subidos (pliego, anexos), para la revisión a fondo."""
        partes = [f"=== {d.nombre} ===\n{d.texto}" for d in self.documentos.all() if d.texto.strip()]
        return "\n\n".join(partes)


class DocumentoProceso(models.Model):
    """El pliego, el estudio previo o un anexo de un proceso, subido en PDF para revisarlo a fondo."""
    proceso = models.ForeignKey(Proceso, on_delete=models.CASCADE, related_name="documentos")
    nombre = models.CharField(max_length=200)
    archivo = models.FileField(upload_to="secop/pliegos/")
    texto = models.TextField(blank=True)
    paginas = models.PositiveIntegerField(default=0)
    subido = models.DateTimeField(auto_now_add=True)
    subido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    # Los que la plataforma baja sola de los datos abiertos del SECOP (automatico.py) guardan su ID para no repetirlos
    id_documento_secop = models.CharField("ID del documento en el SECOP", max_length=40, blank=True)

    class Meta:
        ordering = ["subido"]
        verbose_name = "documento del proceso"
        verbose_name_plural = "documentos del proceso"

    def __str__(self):
        return self.nombre


class Brecha(models.Model):
    """Algo que JANOTEC no tiene y que los procesos piden: una certificación, experiencia, personal, un indicador…"""
    class Categoria(models.TextChoices):
        JURIDICO = "juridico", "Jurídico y RUP"
        EXPERIENCIA = "experiencia", "Experiencia"
        FINANCIERO = "financiero", "Capacidad financiera"
        ORGANIZACIONAL = "organizacional", "Capacidad organizacional"
        CERTIFICACION = "certificacion", "Certificaciones"
        PERSONAL = "personal", "Personal y formación"
        TECNICO = "tecnico", "Requisitos técnicos"
        UNSPSC = "unspsc", "Códigos UNSPSC"
        OTRO = "otro", "Otro"

    class Estado(models.TextChoices):
        ABIERTA = "abierta", "Por atender"
        EN_CURSO = "en_curso", "En capacitación o trámite"
        CERRADA = "cerrada", "Ya la cumplimos"
        NO_APLICA = "no_aplica", "No vamos a atenderla"

    clave = models.SlugField(max_length=120, unique=True)
    nombre = models.CharField(max_length=160)
    categoria = models.CharField(max_length=20, choices=Categoria.choices, default=Categoria.OTRO)
    accion = models.TextField("cómo cerrarla", blank=True,
                              help_text="La recomendación de la revisión; se puede ajustar con el plan real.")
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.ABIERTA)
    responsable = models.CharField(max_length=120, blank=True)
    fecha_meta = models.DateField("fecha meta", null=True, blank=True)
    notas = models.TextField(blank=True)
    creada = models.DateTimeField(auto_now_add=True)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["estado", "nombre"]
        verbose_name = "brecha (lo que nos falta)"
        verbose_name_plural = "brechas (lo que nos falta)"

    def __str__(self):
        return self.nombre

    @staticmethod
    def clave_de(nombre):
        return slugify(nombre)[:120] or "sin-nombre"


class Evaluacion(models.Model):
    """Una revisión de un proceso contra el perfil de la empresa (Claude), con su lista de requisitos."""
    class Veredicto(models.TextChoices):
        CUMPLE = "cumple", "Podemos participar"
        PARCIAL = "parcial", "Participar depende de algo"
        NO_CUMPLE = "no_cumple", "Hoy no cumplimos"
        SIN_DATOS = "sin_datos", "Falta el pliego para decidir"

    class Base(models.TextChoices):
        DATOS = "datos", "Datos del proceso"
        PLIEGO = "pliego", "Pliego y documentos"

    proceso = models.ForeignKey(Proceso, on_delete=models.CASCADE, related_name="evaluaciones")
    creada = models.DateTimeField(auto_now_add=True)
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    base = models.CharField(max_length=10, choices=Base.choices, default=Base.DATOS)
    veredicto = models.CharField(max_length=12, choices=Veredicto.choices)
    resumen = models.TextField()
    recomendacion = models.TextField(blank=True)
    informacion_faltante = models.TextField("qué falta para decidir", blank=True)
    modelo = models.CharField(max_length=60, blank=True)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-creada"]
        verbose_name = "revisión de requisitos"
        verbose_name_plural = "revisiones de requisitos"

    def __str__(self):
        return f"{self.proceso.id_proceso} · {self.get_veredicto_display()}"

    @property
    def clase(self):
        return {"cumple": "success", "parcial": "warning", "no_cumple": "danger"}.get(self.veredicto, "secondary")


class RequisitoEvaluado(models.Model):
    """Un requisito del proceso y si JANOTEC lo cumple, con el motivo y lo que falta."""
    class Cumple(models.TextChoices):
        SI = "si", "Cumple"
        PARCIAL = "parcial", "Cumple en parte"
        NO = "no", "No cumple"
        SIN_INFO = "sin_info", "Falta información"

    class Origen(models.TextChoices):
        PLIEGO = "pliego", "Lo dice el pliego"
        PROCESO = "proceso", "Lo dicen los datos del proceso"
        USUAL = "usual", "Usual en esta modalidad (verificar en el pliego)"

    evaluacion = models.ForeignKey(Evaluacion, on_delete=models.CASCADE, related_name="requisitos")
    orden = models.PositiveSmallIntegerField(default=0)
    categoria = models.CharField(max_length=20, choices=Brecha.Categoria.choices, default=Brecha.Categoria.OTRO)
    requisito = models.TextField()
    origen = models.CharField(max_length=10, choices=Origen.choices, default=Origen.PROCESO)
    cita = models.TextField("dónde lo dice", blank=True)
    cumple = models.CharField(max_length=10, choices=Cumple.choices)
    motivo = models.TextField(blank=True)
    que_falta = models.TextField("qué nos falta", blank=True)
    accion = models.TextField("cómo cumplir la próxima vez", blank=True)
    brecha = models.ForeignKey(Brecha, on_delete=models.SET_NULL, null=True, blank=True, related_name="requisitos")

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "requisito revisado"
        verbose_name_plural = "requisitos revisados"

    def __str__(self):
        return self.requisito[:80]

    @property
    def clase(self):
        return {"si": "success", "parcial": "warning", "no": "danger"}.get(self.cumple, "secondary")


class EjecucionAutomatica(models.Model):
    """Una corrida de la búsqueda y revisión automática (python manage.py secop_automatico)."""
    inicio = models.DateTimeField(auto_now_add=True)
    fin = models.DateTimeField(null=True, blank=True)
    nuevos = models.PositiveIntegerField(default=0)
    actualizados = models.PositiveIntegerField(default=0)
    documentos = models.PositiveIntegerField("documentos bajados", default=0)
    revisados = models.PositiveIntegerField(default=0)
    pendientes = models.PositiveIntegerField("quedaron sin revisar", default=0)
    avisos = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-inicio"]
        verbose_name = "búsqueda automática"
        verbose_name_plural = "búsquedas automáticas"

    def __str__(self):
        return f"{self.inicio:%Y-%m-%d %H:%M} · {self.nuevos} nuevos · {self.revisados} revisados"
