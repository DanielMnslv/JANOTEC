from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("cronograma", "0030_pico_placa")]

    operations = [
        migrations.CreateModel(
            name="RevisionPicoPlaca",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("clave", models.CharField(max_length=100, unique=True)),
                ("ciudad", models.CharField(max_length=100)),
                ("departamento", models.CharField(blank=True, max_length=100)),
                ("revisada", models.DateTimeField()),
                ("hay_medida", models.BooleanField(null=True)),
                ("resultado", models.CharField(blank=True, max_length=300)),
            ],
            options={"verbose_name": "revisión de pico y placa", "verbose_name_plural": "revisiones de pico y placa",
                     "ordering": ["ciudad"]},
        ),
    ]
