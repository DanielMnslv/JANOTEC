from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0028_reporte_horas_envio_movil")]

    operations = [
        migrations.AddField(
            model_name="solicitudviaticos",
            name="envio_movil",
            field=models.UUIDField(blank=True, editable=False, null=True, unique=True),
        ),
    ]
