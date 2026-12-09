from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("comercial", "0019_consecutivo_externo")]
    operations = [
        migrations.AddField(model_name="propuestaversion", name="aviso_sin_respuesta",
                            field=models.DateTimeField(blank=True, editable=False, null=True)),
    ]
