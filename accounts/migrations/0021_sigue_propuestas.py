"""Quién recibe la alerta de propuestas sin respuesta del cliente: Sindy Tatiana Medina (smedina), 09/12/2026."""
from django.db import migrations, models


def asignar(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    Usuario.objects.using(schema_editor.connection.alias).filter(username__iexact="smedina").update(sigue_propuestas=True)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0020_tatiana_horas_extras")]
    operations = [
        migrations.AddField(
            model_name="usuario", name="sigue_propuestas",
            field=models.BooleanField(default=False, help_text="Recibe la alerta (correo y aviso en la plataforma) cuando una propuesta enviada lleva una semana sin respuesta del cliente.", verbose_name="sigue las propuestas sin respuesta"),
        ),
        migrations.RunPython(asignar, migrations.RunPython.noop),
    ]
