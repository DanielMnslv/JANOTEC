"""La plataforma aprende de los informes hechos por fuera (19/12/2026).

Cuando coordinación entrega un informe técnico que hizo aparte (PDF o Word) en lugar del que redactó la plataforma, se
comparan los dos: qué secciones trae el informe subido que el de la plataforma no tenía, cuántas filas de equipos y
materiales y cuánto más detalle. Lo subido queda como ejemplo de redacción por revisar («lo que escribió la plataforma»
frente a «cómo debía quedar»): cuando coordinación lo aprueba en «Ejemplos de redacción», el botón «Mejorar redacción»
de los informes imita su estructura, su nivel de detalle y su tono. Así, informe a informe, la plataforma escribe más
completo. Nunca frena la entrega: si el archivo no se puede leer, simplemente no se aprende de él.
"""
import re
import unicodedata
import zipfile

from .aprendizaje import palabras, parecido

LARGO_MINIMO = 400  # un archivo con menos texto (foto, escaneo) no sirve de ejemplo
MAXIMO_ORIGINAL = 11500
MAXIMO_SUBIDO = 12000
MUY_PARECIDO = 0.9  # es el mismo informe de la plataforma pasado a PDF: no hay nada que aprender

CAMPOS = [("Asunto", "asunto"), ("Introducción", "introduccion"), ("Actividades realizadas", "actividades"),
          ("Justificación", "justificacion"), ("Conclusiones", "conclusiones"), ("Recomendaciones", "recomendaciones"),
          ("Equipos y materiales requeridos", "suministros"), ("Servicios", "servicios")]
TITULO = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2})?)\.?\s+([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ0-9 ,.()/-]{3,80})\s*$")
FILA = re.compile(r"^\s*\d{1,3}\s+\d+(?:[.,]\d+)?\s*(?:m|mts?|und|un)?\s+\S", re.I)


def _llano(texto):
    sin = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    return " ".join(sin.lower().split())


# --- Lo que escribió la plataforma ----------------------------------------------------------------
def texto_plataforma(ticket, borrador=None):
    """El texto del borrador de la plataforma (o el que generaría hoy si no hay borrador), por secciones."""
    from . import informe as inf

    if borrador is not None:
        datos = {k: getattr(borrador, k, "") for _, k in CAMPOS}
    else:
        tipo = inf.tipo_sugerido(ticket)
        try:
            datos = (inf.textos_estudio(ticket) if tipo == "estudio"
                     else inf.textos_entrega(ticket) if tipo == "entrega" else inf.textos(ticket))
        except Exception:  # noqa: BLE001 — sin acta no hay borrador que comparar
            return ""
        if not datos.get("suministros"):
            datos["suministros"] = "\n".join(inf.requeridos_de_actas(ticket))
    return "\n\n".join(f"{nombre}:\n{(datos.get(k) or '').strip()}" for nombre, k in CAMPOS
                       if (datos.get(k) or "").strip())


# --- Lo que trae el archivo subido -------------------------------------------------------------------
def _texto_docx(archivo):
    with zipfile.ZipFile(archivo) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>|</w:tc>", " | ", xml)
    texto = re.sub(r"<[^>]+>", "", xml)
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'")):
        texto = texto.replace(a, b)
    return texto


def texto_archivo(archivo, nombre):
    """El texto del informe subido (PDF o Word); vacío si no se puede leer."""
    from .lectura_informe import texto_pdf

    try:
        archivo.seek(0)
        extension = nombre.lower().rsplit(".", 1)[-1]
        texto = texto_pdf(archivo) if extension == "pdf" else _texto_docx(archivo) if extension == "docx" else ""
    except Exception:  # noqa: BLE001
        texto = ""
    finally:
        try:
            archivo.seek(0)
        except Exception:  # noqa: BLE001
            pass
    lineas = [" ".join(l.split()) for l in texto.splitlines()]
    # fuera los encabezados repetidos de cada página («JNT-2026-000099 · Página 3»)
    lineas = [l for l in lineas if l and not re.search(r"p[aá]gina \d+$", l, re.I)]
    return "\n".join(lineas)


# --- La comparación ------------------------------------------------------------------------------------
def secciones(texto):
    """Los títulos numerados del texto («3. DIAGNÓSTICO POR SEDE», «5.2 Sede Villanueva»…)."""
    vistos = []
    for linea in (texto or "").splitlines():
        m = TITULO.match(linea)
        if m and m.group(2).strip() not in vistos:
            vistos.append(f"{m.group(1)} {m.group(2).strip()}")
    return vistos


def comparar(plataforma, subido):
    """Qué trae el informe subido que el de la plataforma no: secciones, filas de la tabla y detalle."""
    llano_plataforma = _llano(plataforma)
    nuevas = []
    for s in secciones(subido):
        clave = _llano(s.split(" ", 1)[1])
        principal = next((p for p in re.findall(r"\w{4,}", clave)), "")
        if principal and principal not in llano_plataforma:
            nuevas.append(s.split(" ", 1)[1].capitalize())
    filas_subido = sum(1 for l in subido.splitlines() if FILA.match(l))
    filas_plataforma = len([l for l in plataforma.split("Equipos y materiales requeridos:", 1)[-1].splitlines()
                            if l.strip()]) if "Equipos y materiales requeridos:" in plataforma else 0
    return {
        "secciones_nuevas": nuevas,
        "filas_subido": filas_subido,
        "filas_plataforma": filas_plataforma,
        "largo_subido": len(subido),
        "largo_plataforma": len(plataforma),
        "parecido": parecido(palabras(plataforma), palabras(subido)),
    }


def resumen(dif):
    partes = []
    if dif["secciones_nuevas"]:
        partes.append("secciones que el de la plataforma no tenía: " + ", ".join(dif["secciones_nuevas"][:8]))
    if dif["filas_subido"] > dif["filas_plataforma"]:
        partes.append(f"{dif['filas_subido']} filas de equipos y servicios (la plataforma tenía {dif['filas_plataforma']})")
    if dif["largo_plataforma"] and dif["largo_subido"] > 1.3 * dif["largo_plataforma"]:
        partes.append(f"{round(dif['largo_subido'] / dif['largo_plataforma'], 1)} veces más detalle")
    return "; ".join(partes)


def aprender(ticket, borrador, archivo, nombre, usuario):
    """Compara el informe subido con el de la plataforma y lo deja como ejemplo por revisar. Devuelve el resumen de
    diferencias (texto) o «» si no había nada que aprender."""
    from .models import EjemploRedaccion, Seguimiento

    subido = texto_archivo(archivo, nombre)
    plataforma = texto_plataforma(ticket, borrador)
    if len(subido) < LARGO_MINIMO or not plataforma:
        return ""
    dif = comparar(plataforma, subido)
    if dif["parecido"] >= MUY_PARECIDO:
        return ""
    texto = resumen(dif) or "otra redacción y estructura"
    EjemploRedaccion.objects.update_or_create(
        titulo=f"Informe subido · {ticket.radicado}"[:120], origen=EjemploRedaccion.Origen.CORRECCION,
        defaults=dict(aplica=EjemploRedaccion.Aplica.INFORME, original=plataforma[:MAXIMO_ORIGINAL],
                      mejorado=subido[:MAXIMO_SUBIDO], activo=False, creado_por=usuario),
    )
    Seguimiento.objects.create(
        ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
        mensaje=(f"La plataforma comparó el informe subido ({nombre}) con el que ella redactó. El subido trae {texto}. "
                 "Quedó en «Ejemplos de redacción» para aprobarlo y que los próximos informes salgan así."))
    return texto
