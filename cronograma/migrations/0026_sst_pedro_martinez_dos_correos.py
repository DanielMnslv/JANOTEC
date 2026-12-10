"""Las solicitudes de acompañamiento HSE van a Pedro Andrés Martínez Amado, Analista SIG encargado SST, a sus dos
correos (10/12/2026). Los demás contactos «SST» del Directorio quedan inactivos (no se borran)."""
from django.db import migrations

NOMBRE = "Pedro Andrés Martínez Amado · Analista SIG encargado SST"
CORREOS = ["p.martinez@seguridadjano.com", "sst@janotec.app"]


def asignar(apps, schema_editor):
    Contacto = apps.get_model("cronograma", "Contacto")
    db = schema_editor.connection.alias
    Contacto.objects.using(db).filter(tipo="sst").exclude(email__in=CORREOS).update(activo=False)
    for correo in CORREOS:
        c = Contacto.objects.using(db).filter(tipo="sst", email__iexact=correo).first()
        if c is None:
            Contacto.objects.using(db).create(nombre=NOMBRE, email=correo, tipo="sst", activo=True)
        else:
            c.nombre, c.activo = NOMBRE, True
            c.save(update_fields=["nombre", "activo"])


class Migration(migrations.Migration):
    dependencies = [("cronograma", "0025_actividad_fecha_hasta")]
    operations = [migrations.RunPython(asignar, migrations.RunPython.noop)]
