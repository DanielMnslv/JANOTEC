"""23/12/2026: el correo principal de Pedro Andrés Martínez Amado (SST y SIG) es sst@janotec.app; p.martinez@seguridadjano.com
queda como secundario (sigue en el Directorio del cronograma y recibe las mismas solicitudes SST). Entra a la plataforma con
el usuario «pmartinez» igual que antes; la recuperación de contraseña llega ahora a sst@janotec.app.
"""
from django.db import migrations

USUARIO = "pmartinez"
PRINCIPAL = "sst@janotec.app"
SECUNDARIO = "p.martinez@seguridadjano.com"


def cambiar(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    LogEntry = apps.get_model("admin", "LogEntry")
    ContentType = apps.get_model("contenttypes", "ContentType")
    db = schema_editor.connection.alias
    pedro = (Usuario.objects.using(db).filter(username__iexact=USUARIO).first()
             or Usuario.objects.using(db).filter(email__iexact=SECUNDARIO).first())
    if not pedro or Usuario.objects.using(db).filter(email__iexact=PRINCIPAL).exclude(pk=pedro.pk).exists():
        return
    pedro.email = PRINCIPAL
    pedro.save(using=db, update_fields=["email"])
    autor = Usuario.objects.using(db).filter(is_superuser=True).order_by("pk").first()
    if autor:
        tipo, _ = ContentType.objects.using(db).get_or_create(app_label="accounts", model="usuario")
        LogEntry.objects.using(db).create(user_id=autor.pk, content_type_id=tipo.pk, object_id=str(pedro.pk),
                                          object_repr=f"{pedro.first_name} {pedro.last_name}".strip()[:200], action_flag=2,
                                          change_message=f"Correo principal: {PRINCIPAL} (secundario: {SECUNDARIO}).")


def volver(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    Usuario.objects.using(schema_editor.connection.alias).filter(username__iexact=USUARIO, email__iexact=PRINCIPAL).update(email=SECUNDARIO)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0027_lleva_cronograma"),
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]
    operations = [migrations.RunPython(cambiar, volver)]
