"""Lo que el asistente guarda: lo aprendido, las preguntas con su valoración y los informes de mejora.

Así aprende: no se reentrena ningún modelo. Cada respuesta usa la guía (asistente/guia/guia.md) y lo que el
coordinador ha guardado en «Lo aprendido»; cada informe tiene en cuenta qué sugerencias se hicieron o descartaron,
para no repetirlas, y qué respuestas se marcaron como no útiles.
"""
from django.conf import settings
from django.db import models


class NotaAprendida(models.Model):
    """Una regla o lección que el coordinador quiere que el asistente tenga en cuenta siempre."""

    class Modulo(models.TextChoices):
        GENERAL = "general", "General"
        TICKETS = "tickets", "Tickets"
        CRONOGRAMA = "cronograma", "Cronograma y visitas"
        VIATICOS = "viaticos", "Viáticos, vehículos y horas"
        COMERCIAL = "comercial", "Comercial"
        INVENTARIO = "inventario", "Inventario y compras"
        CLIENTES = "clientes", "Clientes y sedes"
        CORREOS = "correos", "Correos"
        DESPLIEGUE = "despliegue", "Servidor y despliegue"

    titulo = models.CharField("título", max_length=150)
    texto = models.TextField("qué hay que tener en cuenta")
    modulo = models.CharField("módulo", max_length=15, choices=Modulo.choices, default=Modulo.GENERAL)
    activa = models.BooleanField("el asistente la usa", default=True)
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    creada = models.DateTimeField(auto_now_add=True)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["modulo", "titulo"]
        verbose_name = "nota aprendida"
        verbose_name_plural = "lo aprendido"

    def __str__(self):
        return self.titulo


class Consulta(models.Model):
    """Una pregunta al asistente, su respuesta y si le sirvió a quien preguntó."""

    class Utilidad(models.TextChoices):
        SIN_VALORAR = "", "Sin valorar"
        UTIL = "util", "Me sirvió"
        NO_UTIL = "no_util", "No me sirvió"

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    pregunta = models.TextField()
    respuesta = models.TextField(blank=True)
    secciones = models.CharField("secciones de la guía usadas", max_length=500, blank=True)
    con_ia = models.BooleanField("respondida con IA", default=False)
    modelo = models.CharField(max_length=60, blank=True)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)
    utilidad = models.CharField(max_length=10, choices=Utilidad.choices, blank=True, default="")
    comentario = models.CharField("qué faltó", max_length=300, blank=True)
    creada = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-creada"]

    def __str__(self):
        return self.pregunta[:80]


class InformeMejora(models.Model):
    """El informe semanal: lo que se encontró en los datos y lo que se propone mejorar."""

    desde = models.DateField()
    hasta = models.DateField()
    senales = models.JSONField("datos del periodo", default=dict)
    resumen = models.TextField(blank=True)
    con_ia = models.BooleanField("redactado con IA", default=False)
    enviado_a = models.CharField(max_length=500, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado"]
        verbose_name = "informe de mejora"
        verbose_name_plural = "informes de mejora"

    def __str__(self):
        return f"Informe del {self.desde:%d/%m/%Y} al {self.hasta:%d/%m/%Y}"


class Sugerencia(models.Model):
    """Una mejora propuesta en un informe. Su estado le dice al asistente qué no volver a proponer."""

    class Estado(models.TextChoices):
        NUEVA = "nueva", "Nueva"
        EN_CURSO = "en_curso", "En curso"
        HECHA = "hecha", "Hecha"
        DESCARTADA = "descartada", "Descartada"

    informe = models.ForeignKey(InformeMejora, on_delete=models.CASCADE, related_name="sugerencias")
    titulo = models.CharField("título", max_length=200)
    detalle = models.TextField(blank=True)
    area = models.CharField("área", max_length=60, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.NUEVA, db_index=True)
    motivo = models.CharField("nota del coordinador", max_length=300, blank=True)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["informe", "pk"]

    def __str__(self):
        return self.titulo
