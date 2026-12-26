from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("tickets", "0053_dato_reservado")]

    operations = [
        migrations.AddField(
            model_name="actasoporte",
            name="revision",
            field=models.JSONField(blank=True, default=dict, verbose_name="revisión del acta"),
        ),
    ]
