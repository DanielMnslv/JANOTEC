"""Búsqueda y revisión automática del SECOP II: lo que corre solo, en horario fijo (python manage.py secop_automatico).

En cada corrida:
1. Trae de los datos abiertos (datos.gov.co) los procesos abiertos que coinciden con el perfil y les calcula la afinidad.
2. A los procesos abiertos más afines les busca documentos en los datos abiertos y baja solo los que parecen pliego,
   estudio previo o anexo técnico (nunca cédulas, RUT, planillas, contratos ni actas: esos traen datos personales).
3. Revisa con Claude los que aún no tienen revisión, y vuelve a revisar los que recibieron documentos después de su
   última revisión (bajados solos o subidos a mano). Respeta el tope por corrida y el tope diario.
4. Deja el resumen en EjecucionAutomatica, que se muestra arriba de la lista de procesos.

Lo que no se puede hacer solo: la página pública de cada proceso en el SECOP II (donde está el pliego de un proceso
abierto) pide resolver un captcha de Google antes de mostrarse. La plataforma no lo rodea: para esos procesos la
revisión queda hecha con los datos publicados y la ficha avisa «Falta el pliego», con el enlace al SECOP para que una
persona lo descargue y lo suba; la siguiente corrida lo vuelve a revisar con el pliego.

Variables del .env (todas opcionales):
- SECOP_AFINIDAD_MINIMA (30): desde qué afinidad un proceso se revisa solo.
- SECOP_REVISIONES_POR_CORRIDA (15): cuántas revisiones como máximo en cada corrida.
- SECOP_REVISIONES_POR_DIA (40): tope diario, compartido con las revisiones a mano.
"""
import logging
import os
import re
import unicodedata
import urllib.error
import urllib.request
from datetime import timedelta
from io import BytesIO

from django.core.files.base import ContentFile
from django.db.models import Q
from django.utils import timezone

from . import datos_abiertos, pliego, revision

log = logging.getLogger(__name__)

MAX_DOCUMENTOS_POR_PROCESO = 5
HORAS_MINIMAS_ANTES_DEL_CIERRE = 1  # no gastar revisiones en procesos que cierran ya

# Nombres de archivo que sí sirven para revisar requisitos
UTILES = ("PLIEGO", "CONDICIONES", "ESTUDIO PREVIO", "ESTUDIOS PREVIOS", "INVITACION", "ANEXO TECNICO",
          "FICHA TECNICA", "ESPECIFICACIONES", "REQUISITOS", "TERMINOS DE REFERENCIA", "AVISO DE CONVOCATORIA",
          "CONVOCATORIA", "ADENDA", "MATRIZ DE RIESGO")
# Nombres de archivo que nunca se bajan: documentos de personas o de la ejecución del contrato
EXCLUIDOS = ("CEDULA", "C.C", "RUT", "PLANILLA", "SEGURIDAD SOCIAL", "HOJA DE VIDA", "ANTECEDENTE", "CONTRATO",
             "ACTA", "BANCARIA", "POLIZA", "FACTURA", "CUENTA DE COBRO", "INFORME", "EJECUC", "PAGO", "LIBRETA",
             "TARJETA PROFESIONAL", "DIPLOMA", "CERTIFICADO DE EXISTENCIA", "CAMARA DE COMERCIO", "PROPUESTA",
             "OFERTA DE", "AFILIACION", "EXAMEN", "DECLARACION", "NOMINA", "TALENTO HUMANO")


def _normal(texto):
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[_\-]+", " ", texto.upper())


def _entero(variable, por_defecto):
    try:
        return max(0, int(os.environ.get(variable, por_defecto)))
    except ValueError:
        return por_defecto


def afinidad_minima():
    return _entero("SECOP_AFINIDAD_MINIMA", 30)


def revisiones_por_corrida():
    return _entero("SECOP_REVISIONES_POR_CORRIDA", 15)


def sirve(documento):
    """True si el documento publicado parece pliego, estudio previo o anexo técnico, en PDF y de tamaño razonable."""
    nombre = _normal(documento.get("nombre"))
    if documento.get("extension") and documento["extension"] != "pdf":
        return False
    if not documento.get("extension") and not nombre.endswith(".PDF"):
        return False
    if documento.get("tamano", 0) > pliego.MAX_MB * 1024 * 1024:
        return False
    if any(x in nombre for x in EXCLUIDOS):
        return False
    return any(x in nombre for x in UTILES)


def _bajar(url, timeout=120):
    """Los bytes del PDF, o None si el SECOP no lo entrega (captcha, error, no es PDF)."""
    peticion = urllib.request.Request(url, headers={"User-Agent": "JANOTEC-plataforma"})
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
            datos = respuesta.read(pliego.MAX_MB * 1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    if len(datos) > pliego.MAX_MB * 1024 * 1024 or not datos.startswith(b"%PDF"):
        return None  # una página del captcha o de error, no el archivo
    return datos


def bajar_documentos(proceso):
    """Baja los documentos útiles que los datos abiertos publican para el proceso. Devuelve cuántos guardó."""
    from .models import DocumentoProceso

    if not proceso.id_portafolio:
        return 0
    publicados = [d for d in datos_abiertos.documentos_publicados(proceso.id_portafolio) if sirve(d)]
    ya = set(proceso.documentos.exclude(id_documento_secop="").values_list("id_documento_secop", flat=True))
    guardados = 0
    for d in publicados[:MAX_DOCUMENTOS_POR_PROCESO]:
        if d["id"] and d["id"] in ya:
            continue
        datos = _bajar(d["url"])
        if not datos:
            continue
        try:
            texto, paginas = pliego.leer_pdf(BytesIO(datos))
        except pliego.DocumentoNoLegible:
            continue
        nombre = d["nombre"][:200]
        documento = DocumentoProceso(proceso=proceso, nombre=nombre, texto=texto, paginas=paginas,
                                     id_documento_secop=d["id"])
        documento.archivo.save(re.sub(r"[^\w.\-]+", "_", nombre)[-120:] or "documento.pdf", ContentFile(datos),
                               save=True)
        guardados += 1
    return guardados


def candidatos():
    """Procesos abiertos, afines y activos, del más afín al menos afín."""
    from .models import Proceso

    limite = timezone.now() + timedelta(hours=HORAS_MINIMAS_ANTES_DEL_CIERRE)
    return (Proceso.objects
            .filter(seguimiento__in=[Proceso.Seguimiento.NUEVO, Proceso.Seguimiento.EN_REVISION,
                                     Proceso.Seguimiento.PREPARANDO],
                    afinidad__gte=max(1, afinidad_minima()))
            .filter(Q(fecha_cierre__isnull=True) | Q(fecha_cierre__gt=limite))
            .order_by("-afinidad", "fecha_cierre"))


def necesita_revision(proceso):
    """Sin revisión, o con documentos nuevos después de la última."""
    ultima = proceso.ultima_evaluacion
    if not ultima:
        return True
    return proceso.documentos.filter(subido__gt=ultima.creada).exists()


def perfil_completo(perfil):
    """La revisión solo sirve si el perfil tiene con qué comparar."""
    return perfil.codigos.exists() and (perfil.experiencias.exists() or perfil.certificaciones.exists()
                                        or bool(perfil.rup_vigente_hasta))


def correr(dias=3, revisar=True, salida=None):
    """Una corrida completa. Devuelve la EjecucionAutomatica con el resumen."""
    from .models import EjecucionAutomatica, PerfilEmpresa

    def avisar(texto):
        ejecucion.avisos.append(texto)
        if salida:
            salida(texto)

    ejecucion = EjecucionAutomatica.objects.create()
    try:
        ejecucion.nuevos, ejecucion.actualizados = datos_abiertos.traer(dias=dias)
    except datos_abiertos.DatosNoDisponibles as e:
        avisar(f"No se pudieron traer procesos nuevos: {e}")

    perfil = PerfilEmpresa.actual()
    puede_revisar = revisar
    if revisar and not revision.ia_disponible():
        avisar("La revisión con IA no está activada (falta SECOP_API_KEY en el .env): solo se trajeron procesos.")
        puede_revisar = False
    elif revisar and not perfil_completo(perfil):
        avisar("El perfil de la empresa está incompleto (faltan códigos del RUP y experiencia o certificaciones): "
               "no se revisó nada para no gastar saldo en revisiones sin con qué comparar.")
        puede_revisar = False

    cupo = revisiones_por_corrida()
    fallas_seguidas = 0
    for proceso in candidatos():
        try:
            ejecucion.documentos += bajar_documentos(proceso)
        except datos_abiertos.DatosNoDisponibles as e:
            log.warning("SECOP: no se pudieron consultar los documentos de %s: %s", proceso.id_proceso, e)
        if not puede_revisar or not necesita_revision(proceso):
            continue
        if ejecucion.revisados >= cupo:
            ejecucion.pendientes += 1
            continue
        try:
            revision.revisar(proceso)
        except revision.RevisionNoDisponible as e:
            ejecucion.pendientes += 1
            if "revisiones de hoy" in str(e):
                cupo = ejecucion.revisados  # tope diario: el resto queda para mañana
                continue
            avisar(f"{proceso.id_proceso}: {e}")
            fallas_seguidas += 1
            if fallas_seguidas >= 2:  # sin saldo, sin conexión…: no insistir con cada proceso
                avisar("Se pararon las revisiones de esta corrida después de dos fallas seguidas.")
                puede_revisar = False
            continue
        fallas_seguidas = 0
        ejecucion.revisados += 1
    if ejecucion.pendientes:
        avisar(f"{ejecucion.pendientes} procesos quedaron para la siguiente corrida por el tope de revisiones.")
    ejecucion.fin = timezone.now()
    ejecucion.save()
    return ejecucion
