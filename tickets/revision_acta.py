"""Revisión del acta importada de SafetyTrack (26/12/2026).

El técnico llena el acta en campo, con prisa: errores de ortografía, frases sueltas y a veces contradicciones (en
INPARME la tabla decía «Balun, cantidad 2» y la observación «reemplazo de 3 pares de balun»). Al importar el acta:

1. **Reglas** (siempre, gratis): buscan contradicciones entre la cantidad, el nombre del equipo, las observaciones
   y el resultado (cantidad distinta, pilas AA contra AAA, voltaje o amperaje distinto, «Solucionado» con pendientes).
2. **IA** (si hay clave): corrige ortografía y redacción sin cambiar datos (números, marcas, seriales, «[reservada]»)
   y señala otras contradicciones. Si la IA cambia o pierde un número, ese campo se deja como lo escribió el técnico.
3. Se guarda todo en ``acta.revision``: el texto original del técnico, cada cambio (antes → después) y los puntos
   por revisar. Coordinación lo ve en el acta («Revisión del acta»), corrige lo que haga falta, marca la revisión
   como hecha o vuelve al texto del técnico.

Nunca se envían contraseñas ni IP a la IA: el texto del acta ya viene con «[reservada]».
"""
import logging
import os
import re
import unicodedata

from django.utils import timezone

log = logging.getLogger(__name__)

CLAVES = ("REDACCION_API_KEY", "PICOPLACA_API_KEY", "ASISTENTE_API_KEY")
NUMEROS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
           "ocho": 8, "nueve": 9, "diez": 10, "doce": 12}
RELLENO = {"de", "del", "la", "el", "los", "las", "para", "con", "en", "y", "tipo", "x", "marca"}


def _llano(t):
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()


def _raiz(palabra):
    """«pilas» → «pila», «cámaras» → «camara», «baluns» → «balun» (para comparar el equipo con la observación)."""
    p = _llano(palabra)
    for fin in ("es", "s"):
        if len(p) > 4 and p.endswith(fin):
            return p[: -len(fin)]
    return p


def _cantidad(texto):
    m = re.search(r"\d+(?:[.,]\d+)?", texto or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def _magnitudes(texto, unidad):
    """Voltios o amperios mencionados: «12V 7.5» → {12.0} para V; «7,5 amperios» → {7.5} para A."""
    t = _llano(texto).replace(",", ".")
    if unidad == "V":
        patron = r"(\d+(?:\.\d+)?)\s*(?:v\b|vol|vdc|vac)"
    else:
        patron = r"(\d+(?:\.\d+)?)\s*(?:a\b|ah\b|amp)"
    return {float(x) for x in re.findall(patron, t)}


def alertas_reglas(acta):
    """[{'equipo': índice 1.. o None, 'texto': …}] con las contradicciones que se ven sin IA."""
    alertas = []
    texto_acta = f"{acta.diagnostico} {acta.observaciones}"
    for i, e in enumerate(acta.equipos.order_by("id"), 1):
        nombre = e.equipo or "equipo"
        palabras = [w for w in re.findall(r"[a-záéíóúñ]+", nombre.lower()) if w not in RELLENO and len(w) > 2]
        cantidad = _cantidad(e.cantidad)
        # 1) cantidad de la tabla contra el número que dice la observación («3 pares de balun»)
        if palabras and cantidad is not None:
            raiz = _raiz(palabras[0])
            tokens = re.findall(r"[0-9]+|[a-záéíóúñ]+", (e.observaciones or "").lower())
            for k, tok in enumerate(tokens):
                n = int(tok) if tok.isdigit() else NUMEROS.get(tok)
                if not n:
                    continue
                siguientes = tokens[k + 1:k + 4]
                if raiz not in [_raiz(w) for w in siguientes]:
                    continue
                es_par = any(w in ("par", "pares") for w in siguientes[:siguientes.index(next(w for w in siguientes if _raiz(w) == raiz))])
                if n == cantidad or (es_par and n * 2 == cantidad):
                    break
                frase = " ".join(tokens[k:k + 1 + [_raiz(w) for w in siguientes].index(raiz) + 1])
                alertas.append({"equipo": i, "texto": f"«{nombre}»: la cantidad es {e.cantidad}, pero la observación "
                                                     f"dice «{frase}». ¿Cuál es la correcta?"})
                break
        # 2) pilas AA contra AAA (en la observación del equipo o en las del acta)
        if re.search(r"\bpilas?\b", _llano(nombre)):
            tipo = "AAA" if re.search(r"\bAAA\b", nombre, re.I) else ("AA" if re.search(r"\bAA\b", nombre, re.I) else "")
            for donde, texto in (("la observación del equipo dice", e.observaciones), ("las observaciones del acta dicen", texto_acta)):
                otro = ("AA" if re.search(r"\b(?:doble\s+AA|AA)\b(?!A)", texto or "", re.I) and not re.search(r"\bAAA\b", texto or "", re.I)
                        else ("AAA" if re.search(r"\b(?:triple\s+A|AAA)\b", texto or "", re.I) else ""))
                if tipo and otro and otro != tipo:
                    alertas.append({"equipo": i, "texto": f"«{nombre}» dice pilas {tipo}, pero {donde} pilas {otro}. ¿Cuáles son?"})
                    break
        # 3) voltaje o amperaje distinto entre el nombre y la observación
        for unidad, etiqueta in (("V", "voltaje"), ("A", "amperaje")):
            a, b = _magnitudes(nombre, unidad), _magnitudes(e.observaciones, unidad)
            if a and b and not (a & b):
                alertas.append({"equipo": i, "texto": f"«{nombre}»: el {etiqueta} del nombre y el de la observación no "
                                                     "coinciden. Revise el dato."})
    # 4) «Solucionado» pero quedan pendientes
    if acta.resultado == "solucionado" and re.search(r"\b(queda pendiente|pendiente|se requiere|falta)\b", _llano(texto_acta)):
        alertas.append({"equipo": None, "texto": "El resultado dice «Solucionado», pero las observaciones mencionan algo "
                                                 "pendiente o requerido. Confirme el resultado o deje claro el pendiente."})
    return alertas


# --- IA ---------------------------------------------------------------------------------------------------------

SISTEMA = (
    "Eres el revisor de calidad de las actas de soporte técnico de JANOTEC, una empresa colombiana de seguridad "
    "electrónica (CCTV, alarmas, control de acceso, redes). Los técnicos llenan el acta en campo y con prisa. "
    "Tu trabajo: 1) corregir ortografía, tildes, mayúsculas, puntuación y redacción para que quede clara y profesional "
    "en español de Colombia, en tercera persona impersonal («se realiza», «se cambia»); 2) encontrar contradicciones "
    "o datos dudosos. REGLAS ESTRICTAS: no inventes nada ni agregues hechos; conserva EXACTAMENTE todos los números, "
    "cantidades, medidas, marcas, modelos, seriales, nombres propios, zonas y el texto «[reservada]»; no cambies "
    "cantidades aunque parezcan erradas (eso va como alerta); no resumas ni quites información. En «equipo» deja solo "
    "el nombre del equipo o material bien escrito (p. ej. «Disco en fallo sectores en fallo 90%» → «Disco duro») y "
    "pasa lo que sobre al inicio de su observación. Si un texto ya está bien, devuélvelo igual. Las alertas son "
    "contradicciones concretas entre cantidad, nombre del equipo, observaciones, diagnóstico y resultado (por ejemplo "
    "«la cantidad es 2 pero la observación dice 3 pares»), o datos que faltan y son necesarios para el informe; "
    "escríbelas como pregunta corta para el coordinador. Máximo 8 alertas; si no hay, lista vacía."
)

ESQUEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["diagnostico", "observaciones", "equipos", "alertas"],
    "properties": {
        "diagnostico": {"type": "string"},
        "observaciones": {"type": "string"},
        "equipos": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["i", "equipo", "observaciones"],
            "properties": {"i": {"type": "integer"}, "equipo": {"type": "string"}, "observaciones": {"type": "string"}}}},
        "alertas": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["equipo", "texto"],
            "properties": {"equipo": {"type": ["integer", "null"]}, "texto": {"type": "string"}}}},
    },
}


def clave():
    from config import ia

    return next((c for c in CLAVES if ia.disponible(c)), None)


def _numeros(texto):
    return sorted(re.findall(r"\d+(?:[.,]\d+)?", texto or ""))


def _seguro(antes, despues):
    """La corrección es aceptable si conserva los números y los «[reservada]» y no recorta demasiado el texto."""
    if not (despues or "").strip():
        return False
    norm = lambda t: sorted(x.replace(",", ".") for x in _numeros(t))  # noqa: E731
    if norm(antes) != norm(despues):
        return False
    if (antes or "").count("[reservada]") != (despues or "").count("[reservada]"):
        return False
    return len(despues) >= 0.6 * len(antes or "")


def _pedir_ia(acta, equipos):
    import json

    from config import ia

    variable = clave()
    if not variable:
        return None
    datos = {"actividad": acta.actividad, "sistema": acta.sistema, "resultado": acta.get_resultado_display(),
             "diagnostico": acta.diagnostico, "observaciones": acta.observaciones,
             "equipos": [{"i": i, "clase": e.get_clase_display(), "equipo": e.equipo, "marca": e.marca,
                          "serial": e.serial, "cantidad": e.cantidad, "observaciones": e.observaciones}
                         for i, e in equipos]}
    r = ia.pedir(variable, sistema=SISTEMA, modelo=os.environ.get("REVISION_ACTA_MODELO", "claude-sonnet-5-5"),
                 mensajes=[{"role": "user", "content": json.dumps(datos, ensure_ascii=False)}],
                 max_tokens=8000, esquema=ESQUEMA, quien="Revisión de actas", timeout=180.0)
    return r.datos


def revisar(acta, usuario=None, usar_ia=True):
    """Revisa el acta y guarda el resultado en ``acta.revision``. Devuelve el dict de la revisión."""
    equipos = list(enumerate(acta.equipos.order_by("id"), 1))
    previa = acta.revision or {}
    # El texto del técnico se guarda la primera vez; si ya había revisión, se parte del original
    original = previa.get("original") or {
        "diagnostico": acta.diagnostico, "observaciones": acta.observaciones,
        "equipos": {str(e.pk): {"equipo": e.equipo, "observaciones": e.observaciones} for _, e in equipos},
    }
    cambios, alertas_ia, por = [], [], "reglas"
    datos = None
    if usar_ia:
        try:
            datos = _pedir_ia(acta, equipos)
        except Exception as e:  # noqa: BLE001 — la revisión ayuda; si falla, el acta queda igual
            log.warning("Revisión de acta %s: la IA no respondió (%s)", acta.numero, e)
    if datos:
        por = "ia"
        for campo, etiqueta in (("diagnostico", "Diagnóstico"), ("observaciones", "Observaciones del resultado")):
            antes, despues = getattr(acta, campo), (datos.get(campo) or "").strip()
            if despues and despues != antes and _seguro(antes, despues):
                cambios.append({"campo": campo, "etiqueta": etiqueta, "antes": antes, "despues": despues})
                setattr(acta, campo, despues)
        por_indice = {d.get("i"): d for d in datos.get("equipos", [])}
        for i, e in equipos:
            d = por_indice.get(i)
            if not d:
                continue
            nuevo_eq, nueva_obs = (d.get("equipo") or "").strip(), (d.get("observaciones") or "").strip()
            antes_total, despues_total = f"{e.equipo} {e.observaciones}", f"{nuevo_eq} {nueva_obs}"
            if (nuevo_eq, nueva_obs) != (e.equipo, e.observaciones) and nuevo_eq and _seguro(antes_total, despues_total):
                cambios.append({"campo": f"equipo:{e.pk}", "etiqueta": f"Equipo {i}",
                                "antes": f"{e.equipo} — {e.observaciones}".strip(" —"),
                                "despues": f"{nuevo_eq} — {nueva_obs}".strip(" —")})
                e.equipo, e.observaciones = nuevo_eq[:200], nueva_obs
                e.save(update_fields=["equipo", "observaciones"])
        alertas_ia = [{"equipo": a.get("equipo"), "texto": (a.get("texto") or "").strip()}
                      for a in datos.get("alertas", []) if (a.get("texto") or "").strip()][:8]
    alertas = alertas_reglas(acta)
    vistos = {(a["equipo"], _llano(a["texto"])[:40]) for a in alertas}
    for a in alertas_ia:  # la IA puede repetir lo que ya vieron las reglas: se deja una sola vez por equipo
        if a["equipo"] is not None and any(x["equipo"] == a["equipo"] for x in alertas):
            continue
        if (a["equipo"], _llano(a["texto"])[:40]) not in vistos:
            alertas.append(a)
    acta.revision = {
        "original": original, "cambios": cambios, "alertas": alertas, "por": por,
        "estado": "pendiente" if (alertas or cambios) else "revisada",
        "fecha": timezone.now().isoformat(), "usuario": getattr(usuario, "pk", None),
    }
    acta.save(update_fields=["diagnostico", "observaciones", "revision"])
    return acta.revision


def restaurar(acta):
    """Vuelve al texto del técnico (lo que traía el PDF) y deja la revisión como hecha."""
    original = (acta.revision or {}).get("original")
    if not original:
        return False
    acta.diagnostico, acta.observaciones = original.get("diagnostico", ""), original.get("observaciones", "")
    for pk, valores in (original.get("equipos") or {}).items():
        acta.equipos.filter(pk=pk).update(equipo=valores.get("equipo", "")[:200], observaciones=valores.get("observaciones", ""))
    acta.revision = {**acta.revision, "cambios": [], "estado": "revisada", "restaurada": True}
    acta.save(update_fields=["diagnostico", "observaciones", "revision"])
    return True


def pendientes(acta):
    """Cuántos puntos por revisar tiene el acta (0 si ya se revisó)."""
    r = acta.revision or {}
    return len(r.get("alertas", [])) if r.get("estado") == "pendiente" else 0
