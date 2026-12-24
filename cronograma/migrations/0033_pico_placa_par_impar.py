import datetime

from django.db import migrations, models


def bogota(apps, schema_editor):
    """Bogotá: rotación por fecha par/impar, lunes a viernes de 6:00 a. m. a 9:00 p. m., sin festivos.
    Verificada el 24/12/2026 (Secretaría Distrital de Movilidad); el 31/12/2026 se levanta para particulares."""
    PicoPlaca = apps.get_model("cronograma", "PicoPlaca")
    if PicoPlaca.objects.filter(ciudad__iexact="Bogotá", modo="par_impar").exists():
        return
    PicoPlaca.objects.create(
        ciudad="Bogotá", decreto="Secretaría Distrital de Movilidad · rotación par/impar", desde=datetime.date(2026, 12, 1),
        modo="par_impar", pares="1,2,3,4,5", impares="6,7,8,9,0", dias_sin_medida="2026-12-31",
        franjas="06:00-21:00", aplica_festivos=False,
        fuente="https://bogota.gov.co/mi-ciudad/movilidad/2026-12/medida-de-pico-y-placa-en-bogota-para-el-martes-15-de-diciembre-2026",
        notas="Fechas impares circulan 1-5 (no circulan 6-0); fechas pares circulan 6-0 (no circulan 1-5). "
              "Existe el «pico y placa solidario» (permiso pago). Pico y placa regional en algunos retornos de festivo.",
        aprobada=True)


class Migration(migrations.Migration):

    dependencies = [("cronograma", "0032_actividad_no_programada")]

    operations = [
        migrations.AddField(model_name="picoplaca", name="modo", field=models.CharField(choices=[("semana", "Por día de la semana (lunes, martes…)"), ("par_impar", "Por fecha par o impar (como Bogotá)")], default="semana", max_length=10, verbose_name="tipo de rotación")),
        migrations.AddField(model_name="picoplaca", name="pares", field=models.CharField(blank=True, help_text="Solo para rotación par/impar. Bogotá: en fechas pares no circulan 1,2,3,4,5", max_length=20, verbose_name="fechas pares: dígitos restringidos")),
        migrations.AddField(model_name="picoplaca", name="impares", field=models.CharField(blank=True, help_text="Bogotá: en fechas impares no circulan 6,7,8,9,0", max_length=20, verbose_name="fechas impares: dígitos restringidos")),
        migrations.AddField(model_name="picoplaca", name="dias_sin_medida", field=models.CharField(blank=True, help_text="Fechas en que se levanta, AAAA-MM-DD separadas por coma (p. ej. 2026-12-31)", max_length=300, verbose_name="días sin medida")),
        migrations.RunPython(bogota, migrations.RunPython.noop),
    ]
