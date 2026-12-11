"""Pedro Andrés Martínez Amado entra a la plataforma con el rol SST y SIG (11/12/2026).

Es el Analista SIG encargado de SST (ya recibe las solicitudes HSE en el Directorio, ver cronograma 0026). Se crea
sin contraseña, como el resto del personal: él la define con «¿Olvidó su contraseña?» en el correo de abajo, o
coordinación se la asigna en Configuración. Si el usuario ya existe (mismo usuario o correo), solo se le pone el rol.
Queda en el historial del usuario (Configuración → Usuarios → Historial).
"""
from django.contrib.auth.hashers import make_password
from django.db import migrations

USUARIO = "pmartinez"
CORREO = "p.martinez@seguridadjano.com"
DATOS = {"first_name": "Pedro Andrés", "last_name": "Martínez Amado", "rol": "sst",
         "cargo": "Analista SIG encargado SST", "area": "SST y SIG"}
MENSAJE = "Rol SST y SIG: acompañamientos HSE y documentos para las autorizaciones de ingreso (11/12/2026)."


def crear(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    LogEntry = apps.get_model("admin", "LogEntry")
    ContentType = apps.get_model("contenttypes", "ContentType")
    db = schema_editor.connection.alias
    u = (Usuario.objects.using(db).filter(username__iexact=USUARIO).first()
         or Usuario.objects.using(db).filter(email__iexact=CORREO, is_superuser=False).first())
    nuevo = u is None
    if nuevo:
        u = Usuario(username=USUARIO, email=CORREO, password=make_password(None), is_active=True, **DATOS)
    else:
        u.rol, u.cargo, u.area = DATOS["rol"], DATOS["cargo"], DATOS["area"]
        u.email = u.email or CORREO
    u.is_staff = False  # el rol SST no entra a Configuración
    u.save(using=db)
    autor = Usuario.objects.using(db).filter(is_superuser=True).order_by("pk").first()
    if autor:
        tipo, _ = ContentType.objects.using(db).get_or_create(app_label="accounts", model="usuario")
        LogEntry.objects.using(db).create(user_id=autor.pk, content_type_id=tipo.pk, object_id=str(u.pk),
                                          object_repr=f"{u.first_name} {u.last_name}".strip()[:200],
                                          action_flag=1 if nuevo else 2, change_message=MENSAJE)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0024_rol_sst_sig"),
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(crear, migrations.RunPython.noop)]
