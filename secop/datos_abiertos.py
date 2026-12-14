"""Procesos del SECOP II desde los datos abiertos de Colombia Compra Eficiente (datos.gov.co, API Socrata).

- Conjunto «SECOP II - Procesos de Contratación» (p6dx-8zbt): objeto, entidad, valor, fechas, modalidad, código
  UNSPSC principal y enlace al proceso. No trae los requisitos (pliego): esos se suben en PDF en la ficha del proceso.
- Conjunto «SECOP II - Archivos Descarga Desde 2025» (dmgg-8hin): los documentos publicados de un proceso, por su
  ID de portafolio (CO1.BDOS…). Llega con rezago y sobre todo con documentos de la ejecución (contrato, actas): para un
  proceso abierto casi siempre viene vacío. La página pública del proceso en el SECOP II, que sí lista el pliego, pide
  resolver un captcha de Google, así que la plataforma no la consulta (ver automatico.py).

Sin clave: la API es pública. Con SECOP_APP_TOKEN en el .env (token gratuito de datos.gov.co) el límite de consultas
es más alto; sin él funciona igual para el volumen de JANOTEC.
"""
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

log = logging.getLogger(__name__)

BASE = "https://www.datos.gov.co/resource/"
PROCESOS = "p6dx-8zbt"
ARCHIVOS = "dmgg-8hin"
LIMITE = 300  # procesos por consulta: alcanza para varias semanas de lo que le sirve a JANOTEC
ESTADOS_ABIERTOS = ("Publicado", "Abierto")
MODALIDADES_EXCLUIDAS = ("Contratación directa",)  # la entidad ya escogió al contratista


class DatosNoDisponibles(Exception):
    """No se pudo consultar datos.gov.co (sin internet, servicio caído, respuesta rara)."""


def _texto(valor):
    return (valor or "").replace("'", "''")


def _consultar(conjunto, parametros, timeout=60):
    url = f"{BASE}{conjunto}.json?{urllib.parse.urlencode(parametros)}"
    peticion = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "JANOTEC-plataforma"})
    token = os.environ.get("SECOP_APP_TOKEN")
    if token:
        peticion.add_header("X-App-Token", token)
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
            datos = json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        log.error("SECOP: datos.gov.co respondió %s", e.code)
        raise DatosNoDisponibles(f"datos.gov.co respondió con error {e.code}. Intente más tarde.")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DatosNoDisponibles("No hay conexión con datos.gov.co. Revise el internet e intente de nuevo.")
    except ValueError:
        raise DatosNoDisponibles("datos.gov.co devolvió una respuesta que no se pudo leer.")
    if not isinstance(datos, list):
        raise DatosNoDisponibles("datos.gov.co devolvió una respuesta inesperada.")
    return datos


def condiciones(desde, codigos=(), palabras=(), departamentos=(), solo_abiertos=True):
    """El $where de SoQL: publicados desde una fecha, que coincidan por código UNSPSC o por palabra en el objeto."""
    partes = [f"fecha_de_publicacion_del >= '{desde:%Y-%m-%dT00:00:00}'"]
    if solo_abiertos:
        estados = ", ".join(f"'{e}'" for e in ESTADOS_ABIERTOS)
        excluidas = ", ".join(f"'{m}'" for m in MODALIDADES_EXCLUIDAS)
        partes.append(f"estado_del_procedimiento in ({estados})")
        partes.append(f"modalidad_de_contratacion not in ({excluidas})")
        partes.append(f"(fecha_de_recepcion_de IS NULL OR fecha_de_recepcion_de >= '{timezone.localtime():%Y-%m-%dT%H:%M:%S}')")
    temas = []
    for c in codigos:
        c = "".join(ch for ch in str(c) if ch.isdigit())[:6]  # por clase (6 dígitos): trae los productos de esa clase
        if len(c) >= 4:
            temas.append(f"codigo_principal_de_categoria like 'V1.{c}%'")
    for p in palabras:
        p = _texto(p.strip().upper())
        if len(p) >= 3:
            temas.append(f"upper(descripci_n_del_procedimiento) like '%{p}%'")
            temas.append(f"upper(nombre_del_procedimiento) like '%{p}%'")
    if temas:
        partes.append("(" + " OR ".join(sorted(set(temas))) + ")")
    deptos = [d for d in departamentos if d.strip()]
    if deptos:
        partes.append("(" + " OR ".join(f"upper(departamento_entidad) like '%{_texto(d.strip().upper())}%'"
                                        for d in deptos) + ")")
    return " AND ".join(partes)


def buscar_procesos(dias=15, codigos=(), palabras=(), departamentos=(), solo_abiertos=True, limite=LIMITE):
    """Los registros de procesos publicados en los últimos ``dias`` que coinciden con lo que hace JANOTEC."""
    desde = timezone.localdate() - timedelta(days=dias)
    parametros = {
        "$where": condiciones(desde, codigos, palabras, departamentos, solo_abiertos),
        "$order": "fecha_de_publicacion_del DESC",
        "$limit": limite,
    }
    return _consultar(PROCESOS, parametros)


def buscar_por_id(id_proceso):
    """El registro de un proceso por su ID (CO1.REQ…)."""
    registros = _consultar(PROCESOS, {"id_del_proceso": id_proceso.strip(), "$limit": 1})
    return registros[0] if registros else None


def documentos_publicados(id_portafolio):
    """[{nombre, fecha, url, id, extension, tamano}] de los documentos que el SECOP publica para el portafolio (CO1.BDOS…)."""
    if not id_portafolio:
        return []
    registros = _consultar(ARCHIVOS, {"proceso": id_portafolio, "$limit": 100, "$order": "fecha_carga DESC"})
    documentos = []
    for r in registros:
        url = (r.get("url_descarga_documento") or {}).get("url", "")
        if url.startswith("https://community.secop.gov.co/"):  # solo enlaces del propio SECOP
            try:
                tamano = int(r.get("tamanno_archivo") or 0)
            except (TypeError, ValueError):
                tamano = 0
            documentos.append({"nombre": r.get("nombre_archivo") or r.get("descripci_n") or "Documento",
                               "fecha": _fecha(r.get("fecha_carga")), "url": url,
                               "id": str(r.get("id_documento") or "")[:40],
                               "extension": (r.get("extensi_n") or "").lower().strip("."), "tamano": tamano})
    return documentos


def _fecha(valor):
    if not valor:
        return None
    try:
        fecha = datetime.fromisoformat(valor.replace("Z", ""))
    except ValueError:
        return None
    return timezone.make_aware(fecha) if timezone.is_naive(fecha) else fecha


def _decimal(valor):
    try:
        return Decimal(str(valor)).quantize(Decimal("1"))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _limpio(valor):
    valor = (valor or "").strip()
    return "" if valor.lower() in ("no definido", "no definida") else valor


def campos_de(registro):
    """Lo que se guarda en Proceso a partir de un registro de datos abiertos."""
    url = (registro.get("urlproceso") or {}).get("url", "") if isinstance(registro.get("urlproceso"), dict) else ""
    if not url.startswith("https://community.secop.gov.co/"):
        url = ""
    duracion = " ".join(x for x in (registro.get("duracion", ""), _limpio(registro.get("unidad_de_duracion"))) if x)
    return {
        "referencia": _limpio(registro.get("referencia_del_proceso"))[:200],
        "id_portafolio": _limpio(registro.get("id_del_portafolio"))[:40],
        "entidad": (registro.get("entidad") or "Entidad sin nombre")[:300],
        "nit_entidad": _limpio(registro.get("nit_entidad"))[:30],
        "departamento": _limpio(registro.get("departamento_entidad"))[:100],
        "ciudad": _limpio(registro.get("ciudad_entidad"))[:100],
        "nombre": _limpio(registro.get("nombre_del_procedimiento"))[:500],
        "descripcion": _limpio(registro.get("descripci_n_del_procedimiento")),
        "modalidad": _limpio(registro.get("modalidad_de_contratacion"))[:150],
        "tipo_contrato": _limpio(registro.get("tipo_de_contrato"))[:150],
        "fase": _limpio(registro.get("fase"))[:150],
        "estado": _limpio(registro.get("estado_del_procedimiento"))[:60],
        "precio_base": _decimal(registro.get("precio_base")),
        "duracion": duracion[:60],
        "fecha_publicacion": _fecha(registro.get("fecha_de_publicacion_del")),
        "fecha_cierre": _fecha(registro.get("fecha_de_recepcion_de")),
        "codigo_unspsc": _limpio(registro.get("codigo_principal_de_categoria"))[:20],
        "categorias_adicionales": _limpio(registro.get("categorias_adicionales")),
        "url": url,
        "datos": registro,
    }


def guardar(registros):
    """Crea o actualiza los procesos; devuelve (nuevos, actualizados). El seguimiento interno no se toca."""
    from . import prefiltro
    from .models import PerfilEmpresa, Proceso

    perfil = PerfilEmpresa.actual()
    nuevos = actualizados = 0
    for r in registros:
        id_proceso = (r.get("id_del_proceso") or "").strip()
        if not id_proceso:
            continue
        proceso, creado = Proceso.objects.update_or_create(id_proceso=id_proceso[:40], defaults=campos_de(r))
        prefiltro.calificar(proceso, perfil)
        nuevos += creado
        actualizados += not creado
    return nuevos, actualizados


def traer(dias=15, departamentos=(), solo_abiertos=True):
    """Trae de datos.gov.co lo que coincide con el perfil (códigos UNSPSC y palabras) y lo guarda.

    Por defecto trae todo el país: los departamentos del perfil solo suben la afinidad (prefiltro.py)."""
    from .models import PerfilEmpresa

    perfil = PerfilEmpresa.actual()
    codigos = list(perfil.codigos.values_list("codigo", flat=True))
    palabras = perfil.lista("palabras_clave")
    if not codigos and not palabras:
        raise DatosNoDisponibles("Primero registre en el perfil los códigos UNSPSC del RUP o las palabras de búsqueda.")
    registros = buscar_procesos(dias, codigos, palabras, departamentos, solo_abiertos)
    return guardar(registros)
