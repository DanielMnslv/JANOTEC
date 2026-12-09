"""Menú lateral según el rol (tickets/menu.py).

09/12/2026: cada persona ve solo las áreas que trabaja (sin «Más áreas»; el administrador sin área ve todo), una sola
área abierta a la vez, íconos en vez de números y las etapas de cada bandeja como pestañas arriba de la página.
"""
from django.test import TestCase
from django.urls import reverse

from accounts.models import Usuario


def usuario(nombre, **campos):
    return Usuario.objects.create_user(nombre, f"{nombre}@x.co", "clave-prueba-123", **campos)


def nombres(grupo):
    return [e.nombre for e in grupo.enlaces]


class MenuPorRolTests(TestCase):
    def menu(self, u, url="mi_dia", **params):
        self.client.force_login(u)
        return self.client.get(reverse(url), params).context["menu"]

    def grupos(self, u, url="mi_dia", **params):
        return {g.clave: g for g in self.menu(u, url, **params)["propios"]}

    def test_direccion_ve_solo_sus_areas(self):
        m = self.menu(usuario("miguel", rol="direccion", tambien_tecnico=True))
        self.assertEqual([g.clave for g in m["propios"]], ["comercial", "administrativa", "gestion"])
        self.assertEqual(m["otros"], [])

    def test_superusuario_con_rol_de_coordinador_ve_solo_lo_tecnico(self):
        u = usuario("guana", rol="supervisor", is_superuser=True)
        g = self.grupos(u)
        self.assertEqual(list(g), ["tecnica", "gestion"])
        r = self.client.get(reverse("mi_dia"))
        self.assertNotContains(r, "Más áreas")
        self.assertNotContains(r, reverse("inventario:productos"))  # oculto del menú
        # Lo administrativo que el coordinador usa queda dentro de lo suyo
        self.assertIn("Clientes y sedes", nombres(g["tecnica"]))
        self.assertIn("Horas extras", nombres(g["gestion"]))
        self.assertIn("Viáticos", nombres(g["gestion"]))

    def test_solo_ocultar_no_bloquea(self):
        u = usuario("guana2", rol="supervisor", is_superuser=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse("inventario:productos")).status_code, 200)

    def test_financiera_solo_pagos_y_viaticos(self):
        g = self.grupos(usuario("sindy", rol="financiera"))
        self.assertEqual(list(g), ["financiera"])
        self.assertEqual(nombres(g["financiera"]), ["Pagos y facturas", "Viáticos"])

    def test_administrativa_ve_propuestas_y_catalogo(self):
        g = self.grupos(usuario("adm", rol="administrativo"))
        self.assertEqual(list(g), ["administrativa"])
        self.assertEqual(nombres(g["administrativa"])[:3], ["Propuestas", "Catálogo de precios", "Asignados a mí"])

    def test_bodega_y_administrativa(self):
        g = self.grupos(usuario("yuri", rol="bodega", tambien_administrativo=True))
        self.assertIn("bodega-0", g)
        self.assertIn("administrativa", g)
        self.assertTrue(all(k.startswith("bodega-") or k == "administrativa" for k in g))

    def test_superusuario_sin_area_lo_ve_todo(self):
        g = self.grupos(usuario("programador", is_superuser=True))
        for clave in ("tecnica", "comercial", "administrativa", "bodega", "financiera", "gestion"):
            self.assertIn(clave, g)
        self.assertEqual(nombres(g["administrativa"])[0], "Clientes y sedes")
        viaticos = [c for c, grupo in g.items() if "Viáticos" in nombres(grupo)]
        self.assertEqual(viaticos, ["financiera"])  # una sola vez

    def test_tecnico_sin_mas_areas(self):
        self.client.force_login(usuario("tec", rol="agente"))
        r = self.client.get(reverse("mi_dia"))
        self.assertNotContains(r, "Más áreas")
        self.assertEqual([g.clave for g in r.context["menu"]["propios"]], ["tecnica"])

    def test_una_sola_area_abierta(self):
        u = usuario("prog2", is_superuser=True)
        abiertos = [g.clave for g in self.menu(u)["propios"] if g.abierto]
        self.assertEqual(len(abiertos), 1)
        abiertos = [g.clave for g in self.menu(u, "inventario:productos")["propios"] if g.abierto]
        self.assertEqual(abiertos, ["bodega"])


class MenuPestanasTests(TestCase):
    """Las etapas de una bandeja son una sola opción del menú y se recorren con pestañas arriba de la página."""

    def test_coordinador_menu_corto_y_pestanas_del_paso_a_paso(self):
        u = usuario("coord", rol="supervisor")
        self.client.force_login(u)
        r = self.client.get(reverse("panel"), {"estado": "por_programar"})
        tecnica = next(g for g in r.context["menu"]["propios"] if g.clave == "tecnica")
        self.assertEqual(nombres(tecnica)[:3], ["Bandeja de tickets", "Cronograma", "Actas"])
        pestanas = r.context["menu"]["pestanas"]
        self.assertEqual([p.nombre for p in pestanas][:3], ["Recepcionar", "Asignar técnico", "Programar visita"])
        self.assertEqual([p.paso for p in pestanas][:6], [1, 2, 3, 4, 5, 6])
        self.assertEqual([p.nombre for p in pestanas if p.activo], ["Programar visita"])
        activos = [e.nombre for g in r.context["menu"]["propios"] for e in g.enlaces if e.activo]
        self.assertEqual(activos, ["Bandeja de tickets"])
        self.assertContains(r, 'class="pestanas-area')
        self.assertNotContains(r, 'class="menu-paso"')
        self.assertNotContains(r, 'class="etiquetas-filtro')  # las etiquetas del panel sobran con las pestañas

    def test_sin_pestanas_fuera_de_la_bandeja(self):
        self.client.force_login(usuario("coord2", rol="supervisor"))
        r = self.client.get(reverse("mi_dia"))
        self.assertEqual(r.context["menu"]["pestanas"], [])
        self.assertNotContains(r, 'class="pestanas-area')

    def test_tecnico_comercial_y_administrativa(self):
        self.client.force_login(usuario("tec", rol="agente"))
        r = self.client.get(reverse("panel"))
        tecnica = r.context["menu"]["propios"][0]
        self.assertEqual(nombres(tecnica)[:3], ["Mis tickets", "Cronograma", "Actas"])
        self.assertEqual(r.context["menu"]["pestanas"][0].nombre, "Mis visitas por atender")

        self.client.force_login(usuario("ases", rol="comercial"))
        r = self.client.get(reverse("comercial:bandeja"), {"vista": "enviada"})
        comercial = next(g for g in r.context["menu"]["propios"] if g.clave == "comercial")
        self.assertEqual(nombres(comercial)[:3], ["Nuevo requerimiento", "Requerimientos", "Oportunidades"])
        self.assertEqual([p.nombre for p in r.context["menu"]["pestanas"] if p.activo], ["Seguimiento a enviadas"])

        self.client.force_login(usuario("adm", rol="administrativo"))
        r = self.client.get(reverse("comercial:propuestas"))
        self.assertEqual([p.nombre for p in r.context["menu"]["pestanas"]],
                         ["Por armar", "Por aprobar (dirección)", "Devueltas y cambios del cliente", "Enviadas al cliente"])

    def test_bodega_conserva_su_paso_a_paso(self):
        self.client.force_login(usuario("bod", rol="bodega"))
        menu = self.client.get(reverse("mi_dia")).context["menu"]
        bodega = {g.clave: g for g in menu["propios"]}
        self.assertEqual([e.nombre for e in bodega["bodega-0"].enlaces if e.paso],
                         ["Tickets en bodega", "Validar solicitudes de material", "Comprar lo que falta", "Recibir compras",
                          "Entregar al técnico", "Devoluciones y cuadre"])
