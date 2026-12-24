from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("cronograma", "0031_revision_pico_placa")]

    operations = [
        migrations.AddField(
            model_name="actividad",
            name="no_programada",
            field=models.BooleanField(default=False, verbose_name="visita no programada (registrada después)"),
        ),
    ]
