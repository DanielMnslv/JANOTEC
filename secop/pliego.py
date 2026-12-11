"""Texto de los documentos de un proceso (pliego, estudio previo, anexos) subidos en PDF.

Si el PDF es escaneado (casi sin texto), la revisión se lo envía a Claude como documento para que lo lea como imagen.
"""
MAX_MB = 30  # tamaño máximo de cada PDF que se acepta
MIN_CARACTERES_POR_PAGINA = 200  # por debajo, se trata como escaneado


class DocumentoNoLegible(Exception):
    """El PDF no se pudo leer (dañado, protegido o no es PDF)."""


def leer_pdf(archivo):
    """(texto, páginas) del PDF subido."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover — pypdf está en requirements.txt
        raise DocumentoNoLegible("Falta la librería pypdf en el servidor.") from e
    if getattr(archivo, "size", 0) > MAX_MB * 1024 * 1024:
        raise DocumentoNoLegible(f"El PDF pesa más de {MAX_MB} MB. Suba solo el pliego o el anexo técnico.")
    try:
        lector = PdfReader(archivo)
        if lector.is_encrypted:
            lector.decrypt("")
        paginas = lector.pages
        texto = "\n".join((p.extract_text() or "").strip() for p in paginas)
        total = len(paginas)
    except Exception as e:  # noqa: BLE001 — PDF dañado, protegido o que no es PDF
        raise DocumentoNoLegible("El archivo no se pudo leer como PDF.") from e
    finally:
        if hasattr(archivo, "seek"):
            archivo.seek(0)
    return texto.strip(), total


def es_escaneado(texto, paginas):
    return paginas > 0 and len(texto or "") < MIN_CARACTERES_POR_PAGINA * paginas * 0.5
