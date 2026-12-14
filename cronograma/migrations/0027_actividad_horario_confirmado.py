"""14/12/2026: «Horario confirmado con el cliente»: el cliente ya acordó el día y la hora aunque su disponibilidad diga
que ese día no puede; la actividad no queda en rojo por eso. Las de las próximas semanas con ese choque ya se
acordaron con el cliente (así se programaron): quedan confirmadas."""
from django.db import migrations, models


def confirmar(apps, schema_editor):
    Actividad = apps.get_model("cronograma", "Actividad")
    import datetime
    Actividad.objects.filter(fecha__gte=datetime.date(2026, 12, 14), choque__startswith="El cliente indicó").update(
        horario_confirmado=True, choque="")


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0026_sst_pedro_martinez_dos_correos")]
    operations = [
        migrations.AddField(model_name="actividad", name="horario_confirmado",
                            field=models.BooleanField(default=False, help_text="Márquelo si el cliente ya aceptó el día y la hora aunque su disponibilidad diga que no puede.",
                                                      verbose_name="el cliente confirmó este horario")),
        migrations.RunPython(confirmar, migrations.RunPython.noop),
    ]
