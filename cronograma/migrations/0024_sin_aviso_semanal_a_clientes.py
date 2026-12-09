"""El cliente ya no recibe el resumen semanal de visitas: con la autorización de ingreso de cada visita basta
(09/12/2026). Se apaga «incluir aviso a contactos/clientes en el envío» si estaba prendido."""
from django.db import migrations


def apagar(apps, schema_editor):
    apps.get_model("cronograma", "ConfiguracionEnvio").objects.using(schema_editor.connection.alias).update(
        avisar_contactos=False)


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0023_vehiculos_logistica_fredy_estepa")]
    operations = [migrations.RunPython(apagar, migrations.RunPython.noop)]
