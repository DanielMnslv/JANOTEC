import datetime

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def sembrar(apps, schema_editor):
    """Decreto 015 de 2026 de Villavicencio (26/01/2026 a 22/12/2026), el que regía cuando se creó el módulo."""
    PicoPlaca = apps.get_model("cronograma", "PicoPlaca")
    PicoPlaca.objects.create(
        ciudad="Villavicencio", decreto="Decreto 015 de 2026", desde=datetime.date(2026, 1, 26),
        hasta=datetime.date(2026, 12, 22), lunes="5,6", martes="7,8", miercoles="9,0", jueves="1,2", viernes="3,4",
        franjas="06:30-09:30, 17:00-20:00", aplica_festivos=False,
        fuente="https://villavicencio.gov.co/con-jornadas-pedagogicas-inicio-el-pico-y-placa-2026-para-vehiculos-particulares-en-villavicencio/",
        notas="Rige dentro del polígono del centro; los corredores perimetrales (Anillo Vial, Av. del Llano, salidas a "
              "Bogotá, Acacías y Puerto López) no tienen restricción. Desde el 23/12/2026 no hay pico y placa hasta el "
              "decreto de 2027.",
        aprobada=True)


class Migration(migrations.Migration):

    dependencies = [
        ("cronograma", "0029_solicitud_viaticos_envio_movil"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PicoPlaca",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ciudad", models.CharField(max_length=100, verbose_name="ciudad o municipio")),
                ("decreto", models.CharField(blank=True, max_length=150, verbose_name="decreto o norma")),
                ("desde", models.DateField(verbose_name="rige desde")),
                ("hasta", models.DateField(blank=True, help_text="Vacío si el decreto no tiene fecha final.", null=True, verbose_name="rige hasta")),
                ("lunes", models.CharField(blank=True, help_text="Últimos dígitos restringidos, p. ej. 5,6", max_length=20, verbose_name="lunes: dígitos")),
                ("martes", models.CharField(blank=True, max_length=20, verbose_name="martes: dígitos")),
                ("miercoles", models.CharField(blank=True, max_length=20, verbose_name="miércoles: dígitos")),
                ("jueves", models.CharField(blank=True, max_length=20, verbose_name="jueves: dígitos")),
                ("viernes", models.CharField(blank=True, max_length=20, verbose_name="viernes: dígitos")),
                ("sabado", models.CharField(blank=True, max_length=20, verbose_name="sábado: dígitos")),
                ("domingo", models.CharField(blank=True, max_length=20, verbose_name="domingo: dígitos")),
                ("franjas", models.CharField(default="06:30-09:30, 17:00-20:00", help_text="Franjas separadas por coma, en formato 24 h: 06:30-09:30, 17:00-20:00", max_length=100, verbose_name="horario")),
                ("aplica_festivos", models.BooleanField(default=False, verbose_name="también aplica en festivos")),
                ("placas_exentas", models.CharField(blank=True, help_text="Placas de JANOTEC con permiso o exención inscrita (separadas por coma).", max_length=100, verbose_name="placas exentas")),
                ("fuente", models.URLField(blank=True, max_length=500, verbose_name="fuente")),
                ("notas", models.TextField(blank=True)),
                ("aprobada", models.BooleanField(default=True, help_text="Solo las reglas aprobadas bloquean el cronograma.", verbose_name="aprobada")),
                ("propuesta_ia", models.BooleanField(default=False, editable=False, verbose_name="propuesta por la IA")),
                ("creada", models.DateTimeField(auto_now_add=True)),
                ("revisada_por", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"verbose_name": "regla de pico y placa", "verbose_name_plural": "pico y placa", "ordering": ["ciudad", "-desde"]},
        ),
        migrations.RunPython(sembrar, migrations.RunPython.noop),
    ]
