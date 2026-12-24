import django.db.models.deletion
from django.db import migrations, models

import tickets.models


class Migration(migrations.Migration):

    dependencies = [("tickets", "0052_informe_listo_para_revisar")]

    operations = [
        migrations.CreateModel(
            name="DatoReservado",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("titulo", models.CharField(blank=True, max_length=200)),
                ("texto", models.TextField(blank=True)),
                ("archivo", models.FileField(blank=True, upload_to=tickets.models.ruta_acta)),
                ("nombre_original", models.CharField(blank=True, max_length=255)),
                ("creado", models.DateTimeField(auto_now_add=True)),
                ("acta", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="reservados", to="tickets.actasoporte")),
                ("equipo", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="reservados", to="tickets.equipoacta")),
            ],
            options={"verbose_name": "dato reservado del acta", "verbose_name_plural": "datos reservados de actas", "ordering": ["id"]},
        ),
    ]
