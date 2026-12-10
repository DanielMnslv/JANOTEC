"""10/12/2026: una visita puede durar varios días. Las que ya tenían el vehículo pedido hasta otro día se marcan así."""
from django.db import migrations, models
from django.db.models import F


def desde_vehiculo(apps, schema_editor):
    Actividad = apps.get_model("cronograma", "Actividad")
    Actividad.objects.filter(vehiculo_hasta__gt=F("fecha")).update(fecha_hasta=F("vehiculo_hasta"))


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0024_sin_aviso_semanal_a_clientes")]

    operations = [
        migrations.AddField(
            model_name="actividad", name="fecha_hasta",
            field=models.DateField(blank=True, null=True, verbose_name="hasta (si dura varios días)"),
        ),
        migrations.RunPython(desde_vehiculo, migrations.RunPython.noop),
    ]
