from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0027_actividad_horario_confirmado")]

    operations = [
        migrations.AddField(
            model_name="reportehorasextra",
            name="envio_movil",
            field=models.UUIDField(blank=True, editable=False, null=True, unique=True),
        ),
    ]
