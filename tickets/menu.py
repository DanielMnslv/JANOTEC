"""Menú lateral según el rol (14/11/2026).

Cada persona ve desplegadas las áreas que trabaja; las demás a las que tiene permiso quedan dentro de «Más áreas»,
para abrirlas cuando las necesite. Así Miguel, el coordinador técnico o Yeiber, aunque tengan acceso a todo, ven primero lo suyo, y
Yuri o Sindy ven bodega y administrativa sin todo lo demás encima.

- Los permisos no cambian: un enlace sale si antes salía. Solo cambia dónde queda y si arranca abierto.
- «Lo suyo» sale del campo rol y de las marcas «también …» del usuario, también para los superusuarios
  (el superusuario sin área, el programador, lo tiene todo desplegado).
- Cada grupo se abre o se cierra con un toque y el navegador recuerda cómo lo dejó la persona (base.html).
- El grupo de la página abierta siempre se muestra desplegado.
- Íconos (09/12/2026): cada opción lleva su ícono en vez del número del paso (el orden de los pasos se conserva
  y el número queda como ayuda al pasar el mouse). «Clientes y sedes» pasó al área administrativa.
- Solo su área (09/12/2026): cada persona ve únicamente las áreas que trabaja (ya no hay «Más áreas»); solo el
  superusuario sin área (el administrador) ve todas. Los permisos no cambian: se oculta del menú, no se bloquea.
- Pestañas (09/12/2026): las etapas de una misma bandeja van en una sola opción del menú y se recorren con
  pestañas arriba de la página (base.html), para que el menú quede corto.
- Una sola área abierta a la vez y menú compacto de íconos (base.html).
- Áreas en tarjetas (10/12/2026): el menú lateral solo lleva «Mi día» y una opción por área (con su ícono y lo que
  tiene por gestionar). Al entrar al área se ven sus opciones como tarjetas, en el orden del paso a paso, cada una
  con su número de paso, una descripción corta y su contador (``tarjetas_area``).
- Paso a paso (18/11/2026): en cada área, las opciones van en el orden en que se hace el trabajo y llevan su número
  (recepcionar → asignar → programar…); las herramientas de apoyo quedan debajo, sin número.
"""
from dataclasses import dataclass, field

from django.urls import reverse

from .context_processors import MODULO_ADMINISTRATIVO

# Áreas que trabaja cada rol (las marcas «también …» suman otras)
AREAS_DEL_ROL = {
    "agente": {"tecnica"},
    "supervisor": {"tecnica", "gestion"},
    "direccion": {"gestion", "administrativa", "comercial"},  # aprueba propuestas y cubre comercial
    "comercial": {"comercial"},
    "bodega": {"bodega"},
    "administrativo": {"administrativa"},
    "financiera": {"financiera"},
    "central": {"central"},
    "sst": {"sst"},  # 11/12/2026: SST y SIG (acompañamientos HSE y sus documentos)
    "cliente": {"cliente"},
}


@dataclass
class Enlace:
    """Una opción del menú."""
    nombre: str
    url: str
    icono: str
    activo: bool = False
    contador: int = 0
    contador_clase: str = "warning"
    contador_ayuda: str = ""
    paso: int = 0  # su número en el paso a paso del área (0 = herramienta de apoyo, sin número)
    pestanas: list = field(default_factory=list)  # etapas que se muestran como pestañas arriba de la página
    ver_pestanas: bool = True  # False en páginas de detalle: la opción queda marcada pero sin la barra de pestañas


# Ícono de cada área: se ve en el menú compacto, en lugar del título
ICONOS_AREA = {"tecnica": "bi-tools", "comercial": "bi-briefcase", "administrativa": "bi-building-gear",
               "bodega": "bi-box-seam", "financiera": "bi-cash-coin", "gestion": "bi-speedometer2",
               "central": "bi-headset", "sst": "bi-shield-check", "cliente": "bi-person"}


@dataclass
class Grupo:
    """Un grupo del menú con su título; ``abierto`` es cómo arranca si la persona no lo ha cambiado."""
    clave: str
    titulo: str
    area: str
    enlaces: list = field(default_factory=list)
    abierto: bool = True

    @property
    def icono(self):
        return ICONOS_AREA.get(self.area, "bi-grid")

    @property
    def activo(self):
        return any(e.activo for e in self.enlaces)


# Las páginas de «Clientes y sedes» (para marcar el enlace del menú)
URLS_CLIENTES = ("clientes", "cliente_detalle", "cliente_nuevo_admin", "cliente_editar_admin", "encargado_nuevo",
                 "encargado_editar", "sede_detalle", "sede_plan_nuevo", "sede_plan_editar", "equipo_nuevo", "equipo_detalle",
                 "equipo_editar")


def areas_propias(usuario):
    """Las áreas que la persona trabaja; ``None`` = todas (superusuario sin área asignada)."""
    if usuario.is_superuser and usuario.rol in ("", "cliente"):
        return None
    areas = set(AREAS_DEL_ROL.get(usuario.rol, set()))
    # Dirección que también va a visitas: lo técnico queda en «Más áreas» (su trabajo diario es aprobar y gestionar)
    if usuario.tambien_tecnico and usuario.rol != "direccion":
        areas.add("tecnica")
    if getattr(usuario, "tambien_coordinador", False):
        areas |= AREAS_DEL_ROL["supervisor"]
    for marca, area in (("tambien_comercial", "comercial"),
                        ("tambien_administrativo", "administrativa"), ("tambien_financiera", "financiera")):
        if getattr(usuario, marca, False):
            areas.add(area)
    if getattr(usuario, "lleva_horas_extras", False):
        areas.add("administrativa")
    return areas


def _conteo_tecnica(usuario):
    """{estado: n} de la bandeja técnica y cuántos abiertos siguen sin técnico (los números del paso a paso)."""
    from django.db.models import Count

    from .models import Ticket
    from .permisos import tickets_visibles

    tecnica = tickets_visibles(usuario).filter(area=Ticket.Area.TECNICA)
    conteo = dict(tecnica.values_list("estado").annotate(n=Count("id")))
    pendientes = [*Ticket.ESTADOS_ABIERTOS, Ticket.Estado.VISITA_EJECUTADA]  # lo mismo que «Pendientes» del panel
    conteo["sin_tecnico"] = tecnica.filter(estado__in=pendientes, asignado_a=None).count()
    return conteo


def _grupos(request, datos):
    """Todos los grupos a los que el usuario tiene permiso, en el orden del menú (mismos permisos que antes).

    Paso a paso (18/11/2026): dentro de cada área van primero los pasos de su trabajo en orden (1, 2, 3…, el número
    sale en el menú) y debajo las herramientas de apoyo, para que la persona vaya bajando a medida que avanza."""
    from inventario.templatetags.inventario_extras import menu_bodega

    from .models import Ticket

    E = Ticket.Estado
    usuario = request.user
    areas = areas_propias(usuario)

    def es_propia(area):
        return areas is None or area in areas
    coincidencia = getattr(request, "resolver_match", None)
    u = coincidencia.url_name if coincidencia else ""
    ns = coincidencia.namespace if coincidencia else ""
    ruta = request.get_full_path()
    get = request.GET
    por_pagar = datos.get("compras_por_pagar", 0)
    grupos = []

    def grupo(clave, titulo, area, *enlaces, abierto=True):
        enlaces = [e for e in enlaces if e]
        if enlaces:
            grupos.append(Grupo(clave, titulo, area, enlaces, abierto))

    def pasos(*enlaces):
        """Numera los pasos en el orden dado (los que no salen por permiso no cuentan)."""
        lista = [e for e in enlaces if e]
        for n, e in enumerate(lista, start=1):
            e.paso = n
        return lista

    def con_pestanas(nombre, url, icono, activo, pestanas, ver=True):
        """Una opción del menú que agrupa varias etapas; sus pestañas salen arriba de la página.
        El número suma lo que está por gestionar (rojo si alguna etapa urgente tiene algo)."""
        pestanas = [p for p in pestanas if p]
        pendientes = [p for p in pestanas if p.contador and p.contador_clase in ("danger", "warning")]
        clase = "danger" if any(p.contador_clase == "danger" for p in pendientes) else "warning"
        return Enlace(nombre, url, icono, activo or any(p.activo for p in pestanas),
                      sum(p.contador for p in pendientes), clase, "Por gestionar (vea las pestañas)",
                      pestanas=pestanas, ver_pestanas=ver)

    def en_panel(estado, asignado=""):
        """¿La bandeja técnica abierta es esta vista? (sin filtros = la vista por defecto de cada quien)."""
        if u != "panel" or ns or get.get("aplazados"):
            return False
        defecto = "abiertos" if usuario.es_supervisor else "por_atender"
        return get.get("estado", "" if get else defecto) == estado and get.get("asignado", "") == asignado

    panel = reverse("panel")
    asignados = Enlace("Asignados a mí", reverse("asignados"), "bi-person-check", u == "asignados")
    financiera = Enlace("Pagos y facturas", reverse("inventario:financiera"), "bi-cash-stack", u == "financiera", por_pagar,
                        "danger", "Órdenes de compra por pagar")
    es_pagina_viaticos = ns == "cronograma" and u.startswith("viaticos")
    viaticos = Enlace("Viáticos", reverse("cronograma:viaticos"), "bi-wallet2", es_pagina_viaticos)
    horas = Enlace("Horas extras", reverse("cronograma:horas_extras"), "bi-clock-history",
                   ns == "cronograma" and u in ("horas_extras", "horas_extras_corregir"))
    from .reportes import disponibles
    descargables = bool(disponibles(usuario)) and Enlace("Reportes en Excel", reverse("reportes_descargables"),
                                                        "bi-file-earmark-spreadsheet", u == "reportes_descargables")
    oportunidades = Enlace("Oportunidades", reverse("oportunidades"), "bi-graph-up-arrow", u == "oportunidades")
    # Contratación pública (11/12/2026): procesos del SECOP II, revisión de requisitos y lo que nos falta (secop/)
    from secop.permisos import ve_secop
    secop = ve_secop(usuario) and Enlace("Contratación pública (SECOP)", reverse("secop:procesos"), "bi-bank",
                                         ns == "secop")
    # Asistente del Coordinador TIC (11/12/2026): preguntar, alertas, informes de mejora y lo aprendido (asistente/)
    from asistente.permisos import ve_asistente
    asistente = ve_asistente(usuario) and Enlace("Asistente del coordinador", reverse("asistente:inicio"), "bi-robot",
                                                 ns == "asistente")

    def comercial_pasos():
        """Comercial: radicar → gestión → levantamiento → propuesta (administrativa) → seguimiento → aprobada."""
        bandeja = reverse("comercial:bandeja")
        vista = get.get("vista", "comercial") if (ns == "comercial" and u == "bandeja") else None
        etapas = ("gestion", "levantamiento", "administrativa", "enviada", "aprobada")
        etapas_bandeja = pasos(
            Enlace("Gestión comercial", bandeja + "?vista=gestion", "bi-telephone", vista == "gestion"),
            Enlace("Levantamiento técnico", bandeja + "?vista=levantamiento", "bi-rulers", vista == "levantamiento"),
            Enlace("Propuesta en elaboración", bandeja + "?vista=administrativa", "bi-calculator", vista == "administrativa"),
            Enlace("Seguimiento a enviadas", bandeja + "?vista=enviada", "bi-send", vista == "enviada"),
            Enlace("Aprobadas", bandeja + "?vista=aprobada", "bi-check2-circle", vista == "aprobada"))
        etapas_bandeja.append(Enlace("Todos", bandeja, "bi-briefcase", vista is not None and vista not in etapas))
        nuevo = usuario.gestiona_requerimientos and Enlace("Nuevo requerimiento", reverse("comercial:nuevo"), "bi-plus-circle",
                                                           ns == "comercial" and u == "nuevo")
        if nuevo:  # el paso a paso arranca radicando el requerimiento
            nuevo.paso = 1
            for e in etapas_bandeja:
                e.paso = e.paso + 1 if e.paso else 0
        return [
            nuevo,
            con_pestanas("Requerimientos", bandeja, "bi-briefcase",
                         ns == "comercial" and u not in (*MODULO_ADMINISTRATIVO, "nuevo"), etapas_bandeja,
                         ver=ns == "comercial" and u == "bandeja"),
            oportunidades, secop]

    def administrativa_pasos():
        """Administrativa: armar la propuesta → precios → aprobación de dirección → correcciones → enviadas."""
        propuestas = reverse("comercial:propuestas")
        etapas_propuesta = pasos(
            Enlace("Por armar", propuestas + "#por-armar", "bi-calculator"),
            Enlace("Por aprobar (dirección)", propuestas + "#por-aprobar", "bi-patch-check", False,
                   datos.get("propuestas_por_aprobar", 0), "warning", "Propuestas esperando su aprobación"),
            Enlace("Devueltas y cambios del cliente", propuestas + "#devueltas", "bi-arrow-counterclockwise"),
            Enlace("Enviadas al cliente", propuestas + "#enviadas", "bi-send"))
        return [
            con_pestanas("Propuestas", propuestas, "bi-file-earmark-text", u in ("propuestas", "cotizador"),
                         etapas_propuesta, ver=u == "propuestas"),
            Enlace("Catálogo de precios", reverse("comercial:catalogo"), "bi-tags", ns == "comercial" and u == "catalogo")]

    def bodega_pasos():
        """Bodega: ticket en bodega → validar la lista → comprar → recibir → entregar al técnico → cuadre y devoluciones."""
        ordenes = reverse("inventario:ordenes")
        recibir = ns == "inventario" and u == "ordenes" and get.get("estado") == "enviada"
        return pasos(
            Enlace("Tickets en bodega", reverse("inventario:bandeja"), "bi-inboxes", ns == "inventario" and u == "bandeja"),
            Enlace("Validar solicitudes de material", reverse("inventario:solicitudes"), "bi-clipboard-check",
                   ns == "inventario" and u in ("solicitudes", "solicitud")),
            Enlace("Comprar lo que falta", ordenes, "bi-cart", ns == "inventario" and u in ("ordenes", "orden") and not recibir),
            Enlace("Recibir compras", ordenes + "?estado=enviada", "bi-box-seam", recibir),
            Enlace("Entregar al técnico", reverse("inventario:entrega"), "bi-box-arrow-right", ns == "inventario" and u == "entrega"),
            Enlace("Devoluciones y cuadre", reverse("inventario:panel") + "?ver=tecnicos", "bi-box-arrow-in-left",
                   ns == "inventario" and u == "panel" and get.get("ver") == "tecnicos"))

    clientes = None  # «Clientes y sedes» se ubica al final (va en el área administrativa)
    if usuario.es_personal:
        if usuario.ve_inventario and not usuario.gestiona_inventario:
            material = Enlace("Mi material", reverse("inventario:mi_material"), "bi-boxes", ns == "inventario")
        elif not usuario.ve_inventario and usuario.es_coordinador:
            material = Enlace("Funcionarios", reverse("inventario:funcionarios"), "bi-people", ns == "inventario")
        else:
            material = None
        cronograma = Enlace("Cronograma", reverse("cronograma:semana"), "bi-calendar-week",
                            ns == "cronograma" and not es_pagina_viaticos
                            and u not in ("horas_extras", "horas_extras_corregir") and "mantenimiento" not in u)
        actas = Enlace("Actas", reverse("actas_lista"), "bi-clipboard-check", u in ("actas_lista", "acta_detalle"))
        # Clientes y sedes: sedes, mantenimiento por sistema, equipos instalados y su hoja de vida (tickets/clientes.py)
        clientes = Enlace("Clientes y sedes", reverse("clientes"), "bi-building", not ns and u in URLS_CLIENTES)
        if usuario.es_supervisor:
            # El paso a paso del ticket (tickets/pasos.py): recepcionar → asignar → programar → visita y acta → informe → cierre
            c = _conteo_tecnica(usuario)
            n = lambda *estados: sum(c.get(x, 0) for x in estados)  # noqa: E731
            # Las etapas de la bandeja van como pestañas arriba del panel; en el menú queda una sola opción
            etapas = [*pasos(
                Enlace("Recepcionar", panel + "?estado=generado", "bi-inbox", en_panel("generado"), n(E.GENERADO),
                       "danger", "Tickets por recepcionar"),
                Enlace("Asignar técnico", panel + "?estado=abiertos&asignado=sin", "bi-person-plus",
                       en_panel("abiertos", "sin"), c["sin_tecnico"], "warning", "Tickets abiertos sin técnico"),
                Enlace("Programar visita", panel + "?estado=por_programar", "bi-calendar-plus", en_panel("por_programar"),
                       n(*Ticket.ESTADOS_PROGRAMABLES), "warning", "Tickets por programar"),
                Enlace("Visitas por atender", panel + "?estado=por_atender", "bi-geo-alt", en_panel("por_atender"),
                       n(E.EN_CRONOGRAMA, E.AUTORIZADO), "secondary", "Programados que el técnico aún no atiende"),
                Enlace("Informe", panel + "?estado=visita_ejecutada", "bi-file-earmark-text", en_panel("visita_ejecutada"),
                       n(E.VISITA_EJECUTADA), "warning", "Visitas ejecutadas por informar"),
                Enlace("Confirmar y cerrar", panel + "?estado=informe", "bi-check2-square", en_panel("informe"),
                       n(E.INFORME), "secondary", "Esperando la confirmación del cliente")),
                Enlace("Todos los pendientes", panel + "?estado=abiertos", "bi-kanban", en_panel("abiertos")),
                Enlace("Cerrados", panel + "?estado=cerrado", "bi-archive", en_panel("cerrado")),
                Enlace("Todos", panel + "?estado=", "bi-list-ul", en_panel(""))]
            # 17/12/2026: correos de clientes por revisar (buzón del Coordinador TIC)
            correos = monitoreo = propuestas_correo = None
            if usuario.es_coordinador:
                from buzon.monitoreo import por_programar
                from buzon.permisos import por_revisar
                en_monitoreo = ns == "buzon" and u in ("monitoreo", "monitoreo_subir", "reporte", "novedad_gestionar")
                from buzon.propuestas import por_asignar
                en_propuestas = ns == "buzon" and u.startswith("propuesta")
                correos = Enlace("Correos de clientes", reverse("buzon:bandeja"), "bi-envelope-paper",
                                 ns == "buzon" and not en_monitoreo and not en_propuestas, por_revisar(), "danger",
                                 "Correos de clientes por revisar")
                # 26/12/2026: propuestas que salieron por correo y faltan en su ticket
                propuestas_correo = Enlace("Propuestas del correo", reverse("buzon:propuestas"), "bi-file-earmark-text",
                                           en_propuestas, por_asignar(), "warning", "Propuestas enviadas por correo por asignar")
                # 18/12/2026: sedes con fallas que reportó la central de monitoreo y aún no tienen ticket
                monitoreo = Enlace("Novedades de monitoreo", reverse("buzon:monitoreo"), "bi-camera-video", en_monitoreo,
                                   por_programar(), "warning", "Sedes con novedades de la central sin ticket")
            tecnica = [con_pestanas("Bandeja de tickets", panel, "bi-inboxes", u == "panel" and not ns, etapas),
                       cronograma, actas, material, correos, propuestas_correo, monitoreo]
        else:
            # El técnico: sus visitas → cronograma → acta → informe; luego sus horas y su material
            c = _conteo_tecnica(usuario)
            n = lambda *estados: sum(c.get(x, 0) for x in estados)  # noqa: E731
            etapas = [*pasos(
                Enlace("Mis visitas por atender", panel, "bi-geo-alt", en_panel("por_atender"),
                       n(E.EN_CRONOGRAMA, E.AUTORIZADO), "warning", "Visitas programadas por atender"),
                Enlace("Informes pendientes", panel + "?estado=visita_ejecutada", "bi-file-earmark-text",
                       en_panel("visita_ejecutada"), n(E.VISITA_EJECUTADA), "warning", "Visitas ejecutadas por informar")),
                Enlace("Pendientes", panel + "?estado=abiertos", "bi-kanban", en_panel("abiertos")),
                Enlace("Cerrados", panel + "?estado=cerrado", "bi-archive", en_panel("cerrado")),
                Enlace("Todos mis tickets", panel + "?estado=", "bi-list-ul", en_panel(""))]
            tecnica = [con_pestanas("Mis tickets", panel, "bi-geo-alt", u == "panel" and not ns, etapas),
                       cronograma, actas, not usuario.gestiona_horas_extras and horas, material]
        grupo("tecnica", "Área técnica", "tecnica", *tecnica)
        if usuario.ve_comercial:
            grupo("comercial", "Comercial", "comercial", *comercial_pasos())
        if usuario.ve_comercial and usuario.arma_propuestas:
            grupo("administrativa", "Área administrativa", "administrativa", *administrativa_pasos())
        if usuario.gestiona_inventario:
            grupo("bodega", "Bodega e inventario", "bodega", *bodega_pasos(),
                  Enlace("Todo el inventario", reverse("inventario:productos"), "bi-boxes", ns == "inventario" and u == "productos"),
                  not usuario.es_supervisor and descargables)
        if usuario.ve_comercial and usuario.ve_financiera:
            grupo("financiera", "Área financiera", "financiera", *pasos(financiera))
        if usuario.es_supervisor:
            grupo("gestion", "Gestión", "gestion",
                  asistente,
                  Enlace("Indicadores", reverse("indicadores_centro"), "bi-graph-up", u in ("indicadores_centro", "indicadores_metas")),
                  descargables,
                  not usuario.ve_comercial and secop,
                  Enlace("Ejemplos de redacción", reverse("redaccion_ejemplos"), "bi-mortarboard",
                         u in ("redaccion_ejemplos", "redaccion_ejemplo")),
                  Enlace("Configuración", reverse("admin:index"), "bi-gear"))
    elif usuario.es_bodega:
        # Primero su paso a paso (abierto); el resto de bodega en grupos que se abren con un toque
        propios = bodega_pasos()
        grupo("bodega-0", "Bodega", "bodega", *propios, asignados, descargables)
        en_pasos = {e.url for e in propios}  # lo que ya está en el paso a paso no se repite abajo
        for n, g in enumerate(menu_bodega()[1:], start=1):
            enlaces = [Enlace(o["nombre"], o["url"], o["icono"], ruta == o["url"]) for o in g["opciones"]
                       if o["url"] not in en_pasos]
            grupo(f"bodega-{n}", g["titulo"], "bodega", *enlaces, abierto=False)
        if usuario.es_administrativo:
            grupo("administrativa", "Área administrativa", "administrativa", *administrativa_pasos())
        if usuario.es_financiera:
            grupo("financiera", "Área financiera", "financiera", *pasos(financiera))
        if usuario.es_comercial:
            grupo("comercial", "Comercial", "comercial", *comercial_pasos())
    elif usuario.es_comercial:
        grupo("comercial", "Comercial", "comercial", *comercial_pasos(), asignados)
        grupo("soporte", "Soporte técnico", "comercial",
              Enlace("Solicitudes técnicas", reverse("mis_tickets"), "bi-tools", u in ("nuevo_ticket", "mis_tickets")))
    elif usuario.es_administrativo:
        grupo("administrativa", "Área administrativa", "administrativa", *administrativa_pasos(), asignados)
    elif usuario.es_financiera:
        grupo("financiera", "Área financiera", "financiera", *pasos(financiera))  # solo pagos y viáticos
    elif usuario.es_central:
        grupo("central", "Central de atención", "central",
              *pasos(Enlace("Registrar solicitud", reverse("nuevo_ticket"), "bi-plus-circle", u == "nuevo_ticket"),
                     Enlace("Solicitudes registradas", reverse("mis_tickets"), "bi-list-check", u == "mis_tickets")),
              asignados)
    elif usuario.es_sst:
        grupo("sst", "SST y SIG", "sst",
              *pasos(Enlace("Acompañamientos SST", reverse("cronograma:acompanamientos_sst"), "bi-shield-check",
                            ns == "cronograma" and u == "acompanamientos_sst"),
                     Enlace("Mis documentos", reverse("cronograma:mis_documentos"), "bi-person-vcard",
                            ns == "cronograma" and u in ("mis_documentos", "documentos_tecnico"))))
    else:
        grupo("cliente", "Mis servicios", "cliente",
              *pasos(Enlace("Radicar solicitud", reverse("nuevo_ticket"), "bi-plus-circle", u == "nuevo_ticket"),
                     Enlace("Mis solicitudes", reverse("mis_tickets"), "bi-list-check", u == "mis_tickets"),
                     Enlace("Historial de servicio", reverse("actas_lista"), "bi-clock-history",
                            u in ("actas_lista", "acta_detalle"))))
    def buscar(clave):
        return next((g for g in grupos if g.clave == clave), None)

    def poner(enlace, clave, titulo, al_inicio=False):
        existente = buscar(clave)
        if existente:
            existente.enlaces.insert(0, enlace) if al_inicio else existente.enlaces.append(enlace)
        else:
            grupo(clave, titulo, clave, enlace)

    # 09/12/2026: «Clientes y sedes», horas extras y viáticos son del área administrativa. Como cada persona ya solo
    # ve sus áreas, quien los usa sin tener esa área (el coordinador técnico) los ve dentro de lo suyo.
    administrativa_propia = es_propia("administrativa")
    if clientes:
        if administrativa_propia:
            poner(clientes, "administrativa", "Área administrativa", al_inicio=True)
        else:
            poner(clientes, "tecnica", "Área técnica")
    if usuario.gestiona_horas_extras:
        if administrativa_propia or not buscar("gestion"):
            poner(horas, "administrativa", "Área administrativa")
        else:
            poner(horas, "gestion", "Gestión")
    # Viáticos una sola vez, en el área que la persona ve (financiera primero)
    destinos = []
    if usuario.ve_financiera:
        destinos.append(("financiera", "Área financiera"))
    if usuario.es_administrativo or usuario.es_supervisor:
        destinos.append(("administrativa", "Área administrativa") if administrativa_propia or not buscar("gestion")
                        else ("gestion", "Gestión"))
    for clave, titulo in ([d for d in destinos if es_propia(d[0])] or destinos)[:1]:
        poner(viaticos, clave, titulo)
    return grupos


# Lo que se ve debajo del nombre en cada tarjeta del área (10/12/2026)
DESCRIPCIONES = {
    "Recepcionar": "Tickets nuevos: revise, asigne prioridad e impacto.",
    "Asignar técnico": "Tickets abiertos que aún no tienen técnico.",
    "Programar visita": "Recepcionados o pendientes de nueva visita: póngalos en el cronograma.",
    "Visitas por atender": "Programados que el técnico aún no atiende.",
    "Informe": "Visitas ejecutadas a las que les falta el informe técnico.",
    "Confirmar y cerrar": "Esperando la confirmación del cliente para cerrar.",
    "Todos los pendientes": "Todo lo abierto del área técnica.",
    "Cerrados": "Tickets ya cerrados.",
    "Todos": "La lista completa, con búsqueda y filtros.",
    "Mis visitas por atender": "Sus visitas programadas.",
    "Informes pendientes": "Visitas que hizo y les falta el informe.",
    "Pendientes": "Todo lo que tiene abierto.",
    "Todos mis tickets": "La lista completa de sus tickets.",
    "Correos de clientes": "Lo que los clientes piden por correo al Coordinador TIC: créelo como ticket.",
    "Novedades de monitoreo": "Fallas que reporta cada día la central de monitoreo, cruzadas con correos y tickets.",
    "Cronograma": "La semana técnica: programar visitas, autorizaciones y correos.",
    "Actas": "Actas de soporte y mantenimiento de las visitas.",
    "Mi material": "Material que bodega le entregó y lo que debe devolver.",
    "Funcionarios": "Equipos y material a cargo de cada funcionario.",
    "Clientes y sedes": "Empresas, sedes, encargados y equipos instalados.",
    "Horas extras": "Registro y aprobación de horas extras.",
    "Viáticos": "Solicitudes de viáticos de las visitas.",
    "Nuevo requerimiento": "Radicar un requerimiento comercial.",
    "Gestión comercial": "Contactar al cliente y calificar el requerimiento.",
    "Levantamiento técnico": "Visita técnica para tomar las necesidades.",
    "Propuesta en elaboración": "La propuesta que arma el área administrativa.",
    "Seguimiento a enviadas": "Propuestas enviadas que esperan respuesta del cliente.",
    "Aprobadas": "Propuestas que el cliente aprobó.",
    "Requerimientos": "Todos los requerimientos comerciales.",
    "Oportunidades": "Clientes con posibilidades de nuevos negocios.",
    "Por armar": "Requerimientos listos para armar la propuesta.",
    "Por aprobar (dirección)": "Propuestas que esperan la aprobación de dirección.",
    "Devueltas y cambios del cliente": "Propuestas por corregir.",
    "Enviadas al cliente": "Propuestas ya enviadas.",
    "Propuestas": "Todas las propuestas.",
    "Catálogo de precios": "Precios de equipos y servicios para cotizar.",
    "Contratación pública (SECOP)": "Procesos del SECOP II donde podemos participar y qué nos falta para cumplir.",
    "Asistente del coordinador": "Pregunte cómo funciona la plataforma, vea alertas y las mejoras de cada semana.",
    "Tickets en bodega": "Tickets que necesitan material.",
    "Validar solicitudes de material": "Revise lo que pide el área técnica.",
    "Comprar lo que falta": "Órdenes de compra a proveedores.",
    "Recibir compras": "Órdenes enviadas por recibir en bodega.",
    "Entregar al técnico": "Entregue el material con su acta.",
    "Devoluciones y cuadre": "Lo que los técnicos deben devolver.",
    "Todo el inventario": "Existencias, movimientos y productos.",
    "Pagos y facturas": "Órdenes de compra por pagar y facturas.",
    "Indicadores": "Cómo va el área: tiempos, metas y resultados.",
    "Reportes en Excel": "Descargue la información en Excel.",
    "Ejemplos de redacción": "Ejemplos para redactar informes y actas.",
    "Configuración": "Usuarios, empresas y ajustes de la plataforma.",
    "Por aprobar": "Informes, propuestas, órdenes de compra y salidas de material que esperan su firma.",
    "Asignados a mí": "Tickets que le asignaron.",
    "Solicitudes técnicas": "Solicitudes al área técnica.",
    "Registrar solicitud": "Registre la solicitud de un cliente.",
    "Solicitudes registradas": "Las solicitudes que ha registrado.",
    "Radicar solicitud": "Cree una nueva solicitud de servicio.",
    "Mis solicitudes": "Vea cómo van sus solicitudes.",
    "Historial de servicio": "Las visitas y actas de sus sedes.",
    "Acompañamientos SST": "Visitas programadas que piden acompañamiento SST (HSE).",
    "Mis documentos": "Identidad, seguridad social y alturas: van con cada autorización de ingreso.",
}
TITULOS_AREA = {"tecnica": "Área técnica", "comercial": "Comercial", "administrativa": "Área administrativa",
                "bodega": "Bodega e inventario", "financiera": "Área financiera", "gestion": "Gestión",
                "central": "Central de atención", "sst": "SST y SIG", "cliente": "Mis servicios"}


def _pendiente(e):
    """Lo que la opción tiene por gestionar (los contadores grises son informativos)."""
    return e.contador if e.contador_clase in ("danger", "warning") else 0


def _areas(propios, request):
    """Una entrada del menú lateral por área: los grupos de la misma área (p. ej. los de bodega) van juntos."""
    areas = {}
    for g in propios:
        a = areas.setdefault(g.area, {"area": g.area, "titulo": TITULOS_AREA.get(g.area, g.titulo), "icono": g.icono,
                                      "url": reverse("area", args=[g.area]), "grupos": [], "activo": False,
                                      "contador": 0, "clase": "warning"})
        a["grupos"].append(g)
        a["activo"] = a["activo"] or g.activo
        for e in g.enlaces:
            for x in (e.pestanas or [e]):
                a["contador"] += _pendiente(x)
                if _pendiente(x) and x.contador_clase == "danger":
                    a["clase"] = "danger"
    coincidencia = getattr(request, "resolver_match", None)
    if coincidencia and coincidencia.url_name in ("area", "area_pendientes"):
        for a in areas.values():
            a["activo"] = a["area"] == coincidencia.kwargs.get("clave")
    return list(areas.values())


def tarjetas_area(menu, clave):
    """Las secciones de tarjetas de un área: primero el paso a paso (las etapas de la bandeja se abren en tarjetas,
    cada una con su número) y luego las herramientas de apoyo. ``None`` si la persona no tiene esa área."""
    area = next((a for a in menu["areas"] if a["area"] == clave), None)
    if area is None:
        return None
    secciones = []
    for g in area["grupos"]:
        pasos, apoyo, listas = [], [], []  # listas: las vistas de la bandeja (todos, cerrados…) van al final
        for e in g.enlaces:
            for x in (e.pestanas or [e]):
                x.descripcion = DESCRIPCIONES.get(x.nombre, x.contador_ayuda)
                (pasos if x.paso else listas if e.pestanas else apoyo).append(x)
        pasos.sort(key=lambda x: x.paso)
        apoyo += listas
        if pasos:
            secciones.append({"titulo": "Paso a paso" if len(area["grupos"]) == 1 else g.titulo, "tarjetas": pasos,
                              "pasos": True})
        if apoyo:
            secciones.append({"titulo": "Más opciones" if pasos else g.titulo, "tarjetas": apoyo, "pasos": False})
    return {"area": area, "secciones": secciones}


def construir(request, datos):
    """{"propios": [Grupo], "pestanas": [Enlace]}: solo las áreas que la persona trabaja (09/12/2026: ya no hay
    «Más áreas»; el superusuario sin área ve todas) y las pestañas de la opción abierta, si las tiene.

    Una sola área abierta a la vez: la de la página abierta, o si no la primera (base.html recuerda la última que
    la persona abrió). Se conservan las claves «otros» y «otros_activo» vacías por compatibilidad."""
    grupos = _grupos(request, datos)
    areas = areas_propias(request.user)
    propios = [g for g in grupos if areas is None or g.area in areas]
    if not propios:  # p. ej. un rol sin área en la tabla: no se esconde todo
        propios = grupos
    gestion = next((g for g in propios if g.area == "gestion"), None)
    if gestion and request.user.es_direccion:  # 10/12/2026: lo que espera la firma de dirección (antes en «Mi día»)
        gestion.enlaces.insert(0, Enlace("Por aprobar", reverse("area_pendientes", args=["gestion", "por_aprobar"]), "bi-patch-check",
                                         contador=datos.get("por_aprobar_total", 0), contador_clase="danger",
                                         contador_ayuda="esperan su firma"))
    abierto = next((g for g in propios if g.activo), propios[0] if propios else None)
    for g in propios:
        g.abierto = g is abierto
    pestanas = next((e.pestanas for g in propios for e in g.enlaces if e.pestanas and e.activo and e.ver_pestanas), [])
    areas = _areas(propios, request)
    return {"propios": propios, "otros": [], "otros_activo": False, "pestanas": pestanas, "areas": areas,
            "area_activa": next((a for a in areas if a["activo"]), None)}
