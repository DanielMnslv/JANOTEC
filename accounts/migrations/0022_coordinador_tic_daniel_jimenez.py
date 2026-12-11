"""Coordinador TIC (11/12/2026): Daniel Felipe Jiménez Loaiza pasa a coordinar el área técnica y Juan Daniel Guana
Pineda (jguana) deja de serlo.

Daniel sigue como administrador (superusuario) y técnico, y suma la coordinación con la marca nueva
«también coordinador técnico»: así tiene las tres funciones sin perder el menú completo del administrador.
A jguana se le quita solo la coordinación: el rol coordinador pasa a técnico (Encargado) y el cargo «Coordinador TIC»
queda vacío. Lo demás de su usuario (correo, documentos, historial, superusuario) no se toca.
Queda también en el historial de cada usuario (Configuración → Usuarios → Historial).
"""
import unicodedata

from django.db import migrations, models

CARGO = "Coordinador TIC"
GRUPO = "Área administrativa"  # accounts.grupos.GRUPO_AREA_ADMINISTRATIVA
MENSAJE_DANIEL = "Pasa a ser Coordinador TIC además de administrador y técnico (11/12/2026)."
MENSAJE_GUANA = "Deja de ser Coordinador TIC: pasa de coordinador a técnico (11/12/2026)."


def _normal(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    return " ".join("".join(c for c in texto if not unicodedata.combining(c)).lower().split())


def daniel(Usuario):
    """Daniel Felipe Jiménez Loaiza (antes Monsalve Loaiza); ``None`` si no hay exactamente uno."""
    candidatos = [u for u in Usuario.objects.exclude(username__iexact="jguana").exclude(username__startswith="prueba.")
                  if "daniel felipe" in _normal(f"{u.first_name} {u.last_name}")
                  and any(a in _normal(u.last_name) for a in ("jimenez", "monsalve"))]
    return candidatos[0] if len(candidatos) == 1 else None


def _historial(apps, usuario, mensaje):
    Usuario = apps.get_model("accounts", "Usuario")
    LogEntry = apps.get_model("admin", "LogEntry")
    ContentType = apps.get_model("contenttypes", "ContentType")
    autor = Usuario.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
    if not autor:
        return
    tipo, _ = ContentType.objects.get_or_create(app_label="accounts", model="usuario")
    LogEntry.objects.create(user_id=autor.pk, content_type_id=tipo.pk, object_id=str(usuario.pk),
                            object_repr=(f"{usuario.first_name} {usuario.last_name}".strip() or usuario.username)[:200],
                            action_flag=2, change_message=mensaje)


def aplicar(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    Group = apps.get_model("auth", "Group")
    grupo = Group.objects.filter(name=GRUPO).first()

    nuevo = daniel(Usuario)
    if nuevo:
        nuevo.tambien_coordinador, nuevo.tambien_tecnico, nuevo.is_staff = True, True, True
        nuevo.cargo = CARGO
        nuevo.save(update_fields=["tambien_coordinador", "tambien_tecnico", "is_staff", "cargo"])
        if grupo:
            nuevo.groups.add(grupo)
        _historial(apps, nuevo, MENSAJE_DANIEL)

    for anterior in Usuario.objects.filter(username__iexact="jguana"):
        if anterior.rol == "supervisor":
            anterior.rol = "agente"
            if not anterior.is_superuser:
                anterior.is_staff = False  # el acceso a Configuración lo daba el rol de coordinador
                if grupo:
                    anterior.groups.remove(grupo)
        if _normal(anterior.cargo) == _normal(CARGO):
            anterior.cargo = ""
        anterior.save(update_fields=["rol", "is_staff", "cargo"])
        _historial(apps, anterior, MENSAJE_GUANA)


def revertir(apps, schema_editor):
    Usuario = apps.get_model("accounts", "Usuario")
    Group = apps.get_model("auth", "Group")
    grupo = Group.objects.filter(name=GRUPO).first()
    nuevo = daniel(Usuario)
    if nuevo:
        nuevo.tambien_coordinador = False
        if nuevo.cargo == CARGO:
            nuevo.cargo = ""
        nuevo.save(update_fields=["tambien_coordinador", "cargo"])
    for anterior in Usuario.objects.filter(username__iexact="jguana", rol="agente"):
        anterior.rol, anterior.is_staff, anterior.cargo = "supervisor", True, anterior.cargo or CARGO
        anterior.save(update_fields=["rol", "is_staff", "cargo"])
        if grupo:
            anterior.groups.add(grupo)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0021_sigue_propuestas"),
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.AddField(
            model_name="usuario", name="tambien_coordinador",
            field=models.BooleanField(default=False, help_text="Además de su rol (p. ej. administrador de la plataforma), coordina el área técnica: recibe los avisos de coordinación, firma los informes técnicos y aplaza visitas. Solo lo asigna un superusuario.", verbose_name="también coordinador técnico (Coordinador TIC)"),
        ),
        migrations.RunPython(aplicar, revertir),
    ]
