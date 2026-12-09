"""Las solicitudes de vehículo van a Logística: Fredy Augusto Estepa Ortega, Coordinador Logístico y Almacén,
a sus dos correos (09/12/2026). Los demás contactos «Vehículos» del Directorio quedan inactivos (no se borran)."""
from django.db import migrations

NOMBRE = "Fredy Augusto Estepa Ortega · Coordinador Logístico y Almacén (Logística)"
CORREOS = ["f.estepa@seguridadjano.com", "glogistica.jano@gmail.com"]


def asignar(apps, schema_editor):
    Contacto = apps.get_model("cronograma", "Contacto")
    db = schema_editor.connection.alias
    Contacto.objects.using(db).filter(tipo="vehiculos").exclude(email__in=CORREOS).update(activo=False)
    for correo in CORREOS:
        c = Contacto.objects.using(db).filter(tipo="vehiculos", email__iexact=correo).first()
        if c is None:
            Contacto.objects.using(db).create(nombre=NOMBRE, email=correo, tipo="vehiculos", activo=True)
        else:
            c.nombre, c.activo = NOMBRE, True
            c.save(update_fields=["nombre", "activo"])


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0022_opciones_salida_horas_extras")]
    operations = [migrations.RunPython(asignar, migrations.RunPython.noop)]
