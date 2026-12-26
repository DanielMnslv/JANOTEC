import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import buzon.models


class Migration(migrations.Migration):

    dependencies = [
        ("buzon", "0002_monitoreo"),
        ("accounts", "0028_pedro_correo_principal_sst"),
        ("tickets", "0054_acta_revision"),
        ("comercial", "0020_aviso_sin_respuesta"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PropuestaCorreo",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("huella", models.CharField(help_text="Mensaje + nombre del PDF: no se repite.", max_length=64, unique=True)),
                ("carpeta", models.CharField(blank=True, max_length=120)),
                ("asunto", models.CharField(blank=True, max_length=300)),
                ("remitente", models.EmailField(blank=True, max_length=254)),
                ("destinatarios", models.CharField(blank=True, max_length=500)),
                ("enviada", models.DateTimeField(default=django.utils.timezone.now)),
                ("cuerpo", models.TextField(blank=True)),
                ("archivo", models.FileField(upload_to=buzon.models.ruta_propuesta_correo)),
                ("nombre_archivo", models.CharField(blank=True, max_length=200)),
                ("codigo", models.CharField(blank=True, db_index=True, max_length=40, verbose_name="código de la propuesta")),
                ("valor", models.DecimalField(blank=True, decimal_places=0, max_digits=14, null=True, verbose_name="valor (antes de IVA)")),
                ("cliente_texto", models.CharField(blank=True, max_length=200, verbose_name="cliente (como dice el PDF)")),
                ("nit", models.CharField(blank=True, max_length=30)),
                ("objeto", models.CharField(blank=True, max_length=300)),
                ("motivo", models.CharField(blank=True, max_length=200, verbose_name="por qué ese ticket")),
                ("estado", models.CharField(choices=[("nueva", "Por asignar"), ("asignada", "Asignada a un ticket"), ("descartada", "Descartada")], db_index=True, default="nueva", max_length=12)),
                ("gestionado", models.DateTimeField(blank=True, null=True)),
                ("creado", models.DateTimeField(auto_now_add=True)),
                ("empresa", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="accounts.empresa")),
                ("gestionado_por", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("ticket", models.ForeignKey(blank=True, help_text="El ticket propuesto o, ya asignada, el elegido.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="tickets.ticket")),
                ("version", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="comercial.propuestaversion")),
            ],
            options={"verbose_name": "propuesta enviada por correo", "verbose_name_plural": "propuestas enviadas por correo", "ordering": ["-enviada"]},
        ),
    ]
