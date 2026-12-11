"""Juan Daniel Guana Pineda (jguana) ya no trabaja en Jano Tec (11/12/2026): todo lo suyo pasa a Daniel Felipe
Jiménez Loaiza, el Coordinador TIC, y el usuario de Guana se elimina para que no pueda volver a entrar.

* Se recorren TODOS los campos que apuntan a un usuario (tickets, seguimientos, actas, cronograma, informes, inventario,
  compras, comercial, historial de Configuración…) y los de Guana pasan a Daniel. Así no se pierde nada: el borrado
  en cascada o el «dejar vacío» de Django no alcanza a tocar ningún registro.
* Lo que es personal de Guana NO pasa a Daniel, porque diría algo falso de él: sus horas extras trabajadas, sus
  viáticos y sus documentos personales (cédula, seguridad social, alturas). Si Guana tiene alguno, el usuario no se
  borra (se perderían o quedarían sin dueño): queda inactivo, sin contraseña y sin permisos, así tampoco puede entrar.
* Las entradas del historial de Configuración hechas por Guana quedan a nombre de Daniel, con «Hecho por Juan Daniel
  Guana Pineda» al comienzo del mensaje, para no perder quién hizo el cambio.
* El resumen (cuántos registros pasaron por tipo y si se eliminó) queda en el historial del usuario de Daniel
  (Configuración → Usuarios → Daniel → Historial) y se imprime al correr ``migrate``.
"""
import json
import unicodedata

from django.db import migrations

GUANA = "jguana"
NOMBRE_GUANA = "Juan Daniel Guana Pineda"
# (app, modelo, campo) que son de la persona misma: no se reasignan
PERSONALES = {
    ("cronograma", "reportehorasextra", "colaborador"),
    ("cronograma", "solicitudviaticos", "solicitada_por"),
    ("cronograma", "documentopersonal", "usuario"),
}
# Relaciones propias del usuario que se van con él (no son registros de la plataforma)
PROPIAS = {("accounts", "usuario_groups"), ("accounts", "usuario_user_permissions")}


def _normal(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    return " ".join("".join(c for c in texto if not unicodedata.combining(c)).lower().split())


def _daniel(Usuario):
    candidatos = [u for u in Usuario.objects.exclude(username__iexact=GUANA).exclude(username__startswith="prueba.")
                  if "daniel felipe" in _normal(f"{u.first_name} {u.last_name}")
                  and any(a in _normal(u.last_name) for a in ("jimenez", "monsalve"))]
    return candidatos[0] if len(candidatos) == 1 else None


def _texto_log(raw):
    """El mensaje del historial en texto (el admin lo guarda a veces como JSON)."""
    try:
        json.loads(raw)
    except (TypeError, ValueError):
        return raw or ""
    from django.contrib.admin.models import LogEntry  # solo para mostrar el JSON como texto
    return LogEntry(change_message=raw).get_change_message() or ""


def campos_a_usuario(apps):
    """[(modelo, campo)] de todas las llaves foráneas a accounts.Usuario en el estado de esta migración."""
    Usuario = apps.get_model("accounts", "Usuario")
    campos = []
    for modelo in apps.get_models(include_auto_created=True):
        meta = modelo._meta
        if (meta.app_label, meta.model_name) in PROPIAS:
            continue
        for campo in meta.get_fields(include_hidden=True):
            if (getattr(campo, "concrete", False) and campo.is_relation and not campo.many_to_many
                    and campo.related_model is Usuario):
                campos.append((modelo, campo))
    return campos


def reasignar(apps, schema_editor, imprimir=True):
    Usuario = apps.get_model("accounts", "Usuario")
    LogEntry = apps.get_model("admin", "LogEntry")
    ContentType = apps.get_model("contenttypes", "ContentType")
    guana = Usuario.objects.filter(username__iexact=GUANA).first()
    daniel = _daniel(Usuario)
    if not guana or not daniel or guana.pk == daniel.pk:
        return {}

    conteo, personales = {}, 0
    for modelo, campo in campos_a_usuario(apps):
        meta = modelo._meta
        clave = (meta.app_label, meta.model_name, campo.name)
        filas = modelo.objects.filter(**{campo.attname: guana.pk})
        if clave in PERSONALES:
            personales += filas.count()
            continue
        nombre = f"{meta.verbose_name_plural} ({campo.verbose_name})"
        if meta.auto_created:  # tabla intermedia de un «muchos a muchos» (p. ej. encargados de una actividad)
            nombre = f"{meta.auto_created._meta.verbose_name_plural} ({campo.name})"
            otro = next(f for f in meta.get_fields() if f.is_relation and f.name != campo.name)
            ya = set(modelo.objects.filter(**{campo.attname: daniel.pk}).values_list(otro.attname, flat=True))
            repetidas = filas.filter(**{f"{otro.attname}__in": ya})
            n_rep = repetidas.count()
            repetidas.delete()  # Daniel ya estaba en esa actividad: queda una sola vez
            n = filas.update(**{campo.attname: daniel.pk}) + n_rep
        elif modelo is LogEntry:
            n = 0
            for entrada in filas:
                entrada.change_message = f"Hecho por {NOMBRE_GUANA}. {_texto_log(entrada.change_message)}".strip()
                entrada.user_id = daniel.pk
                entrada.save(update_fields=["change_message", "user"])
                n += 1
        else:
            n = filas.update(**{campo.attname: daniel.pk})
        if n:
            conteo[nombre] = conteo.get(nombre, 0) + n

    if personales:
        guana.is_active, guana.is_superuser, guana.is_staff = False, False, False
        guana.password = "!sin-acceso-ya-no-trabaja-en-jano-tec"  # contraseña inutilizable (empieza con «!»)
        guana.save(update_fields=["is_active", "is_superuser", "is_staff", "password"])
        guana.groups.clear()
        guana.user_permissions.clear()
        final = (f"El usuario {GUANA} quedó inactivo y sin acceso, no eliminado: conserva {personales} registro(s) "
                 "personales suyos (horas extras, viáticos o documentos).")
    else:
        guana.groups.clear()
        guana.user_permissions.clear()
        guana.delete()
        final = f"El usuario {GUANA} quedó eliminado."

    total = sum(conteo.values())
    detalle = "; ".join(f"{k}: {v}" for k, v in sorted(conteo.items()))
    mensaje = (f"Recibe lo de {NOMBRE_GUANA}, que ya no trabaja en Jano Tec (11/12/2026): {total} registro(s). "
               f"{detalle}. {final}")
    tipo, _ = ContentType.objects.get_or_create(app_label="accounts", model="usuario")
    LogEntry.objects.create(user_id=daniel.pk, content_type_id=tipo.pk, object_id=str(daniel.pk),
                            object_repr=(f"{daniel.first_name} {daniel.last_name}".strip() or daniel.username)[:200],
                            action_flag=2, change_message=mensaje)
    if imprimir:
        print(f"\n  {mensaje}")
    return {"conteo": conteo, "personales": personales, "eliminado": not personales}


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0025_pedro_martinez_sst_sig"),
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("tickets", "0051_actasoporte_envio_campo"),
        ("cronograma", "0026_sst_pedro_martinez_dos_correos"),
        ("inventario", "0024_evidencia_herramienta"),
        ("comercial", "0020_aviso_sin_respuesta"),
    ]

    # Sin vuelta atrás: el usuario de Guana ya no existe para devolverle sus registros
    operations = [migrations.RunPython(reasignar, migrations.RunPython.noop)]
