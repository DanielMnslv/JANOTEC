"""10/12/2026: unificar clientes repetidos (tres «Bioagrícola») y sedes repetidas sin perder historial."""
from datetime import date

from django.urls import reverse

from accounts.models import Empresa, Sede, Usuario
from cronograma.models import EquipoInstalado, PlanMantenimiento

from . import unificar
from .models import Ticket
from .tests import BaseTickets


class UnificarClientesTests(BaseTickets):
    def setUp(self):
        super().setUp()
        self.bio = Empresa.objects.create(razon_social="BIOAGRICOLA DEL LLANO S.A. EMPRESA DE SERVICIOS PUBLICOS BIC")
        self.bio2 = Empresa.objects.create(razon_social="BIOAGRÍCOLA DEL LLANO S.A. E.S.P. BICDEL LLANO SA ESP",
                                           nit="822000268-9", ciudad="Villavicencio")
        self.bio3 = Empresa.objects.create(razon_social="BIOAGRICOLA DEL LLANO SA ESP")
        self.coralina = Sede.objects.create(empresa=self.bio, nombre="Bioagrícola Coralina", abonado="6219")
        self.estero = Sede.objects.create(empresa=self.bio, nombre="Bioagrícola Estero")
        self.coralina2 = Sede.objects.create(empresa=self.bio2, nombre="BIOAGRICOLA SEDE CORALINA", abonado="7129",
                                             direccion="CALLE 3 NO. 32-30")
        self.kirpas = Sede.objects.create(empresa=self.bio, nombre="Bioagrícola Kirpas (Gaviotas)", abonado="6195")
        self.kirpas2 = Sede.objects.create(empresa=self.bio2, nombre="BIOAGRICOLA SEDE KIRPAS", abonado="6195")
        self.almacen = Sede.objects.create(empresa=self.bio, nombre="Pert Almacen", abonado="7126")
        self.almacen2 = Sede.objects.create(empresa=self.bio2, nombre="PER OFICINAS PRINCIPALES ALMACEN BIOAGRICOLA", abonado="7126")
        self.nueva = Sede.objects.create(empresa=self.bio3, nombre="BIOAGRICOLA SEDE BARZAL")
        self.t = self.crear_ticket(empresa=self.bio, sede=self.coralina)
        self.t2 = self.crear_ticket(empresa=self.bio2, sede=self.coralina2)
        EquipoInstalado.objects.create(sede=self.kirpas2, sistema="cctv", tipo="Cámara", serial="X1")
        PlanMantenimiento.objects.create(sede=self.coralina, sistema="cctv", proxima=date(2027, 1, 1))
        PlanMantenimiento.objects.create(sede=self.coralina2, sistema="cctv", proxima=date(2027, 2, 1),
                                         ultimo_realizado=date(2026, 8, 1))
        self.usuario = Usuario.objects.create_user("lya", "lya@bio.co", "Clave-segura-1", rol="cliente", empresa=self.bio3)

    def test_vista_previa_y_unificar(self):
        self.client.force_login(self.supervisor)
        # El listado avisa que hay repetidos
        r = self.client.get(reverse("clientes"))
        self.assertContains(r, "Clientes que parecen repetidos")
        url = reverse("cliente_unificar", args=[self.bio.pk])
        r = self.client.get(url + f"?origen={self.bio2.pk}&origen={self.bio3.pk}")
        plan = r.context["plan"]
        self.assertEqual((plan["sedes_antes"], plan["sedes_despues"]), (8, 5))
        self.assertEqual(Empresa.objects.filter(razon_social__icontains="bioagr").count(), 3)  # la vista previa no cambia nada
        r = self.client.post(url, {"origen": [self.bio2.pk, self.bio3.pk], "confirmar": "1",
                                   "grupo": [str(i) for i in range(len(plan["grupos"]))]})
        self.assertRedirects(r, reverse("cliente_detalle", args=[self.bio.pk]))
        self.assertEqual(list(Empresa.objects.filter(razon_social__icontains="bioagr")), [self.bio])
        self.bio.refresh_from_db()
        self.assertEqual((self.bio.nit, self.bio.ciudad), ("822000268-9", "Villavicencio"))  # se completan los datos
        self.assertEqual(self.bio.sedes.count(), 5)
        self.coralina.refresh_from_db()
        self.assertEqual(self.coralina.abonado, "7129")  # vale el de la importación más reciente
        self.assertEqual(self.coralina.direccion, "CALLE 3 NO. 32-30")
        self.assertEqual(Ticket.objects.filter(sede=self.coralina).count(), 2)  # ningún ticket se pierde
        self.assertEqual(PlanMantenimiento.objects.get(sede=self.coralina).ultimo_realizado, date(2026, 8, 1))
        # Kirpas: queda la que tiene el equipo instalado (más historial), ya dentro del cliente que queda
        kirpas = self.bio.sedes.get(abonado="6195")
        self.assertEqual(EquipoInstalado.objects.get().sede, kirpas)
        self.assertTrue(Sede.objects.filter(pk=self.almacen.pk).exists())
        self.assertFalse(Sede.objects.filter(pk=self.almacen2.pk).exists())
        self.usuario.refresh_from_db()
        self.assertEqual(self.usuario.empresa, self.bio)
        self.assertEqual(Ticket.objects.get(pk=self.t2.pk).empresa, self.bio)

    def test_sede_con_el_mismo_nombre_exacto_no_choca(self):
        # En MySQL «BIOAGRICOLA BODEGA…» y «Bioagrícola Bodega…» cuentan como el mismo nombre: las que llegan se
        # marcan un momento para no chocar antes de juntarse (aquí con el nombre idéntico)
        Sede.objects.create(empresa=self.bio2, nombre="Bioagrícola Estero", abonado="6213")
        Sede.objects.create(empresa=self.bio2, nombre="Pert Almacen", abonado="9999")
        plan = unificar.plan_clientes(self.bio, [self.bio2])
        grupos = [[x.pk for x in g] for g in plan["grupos"] if g[0].nombre != "Pert Almacen"]
        unificar.unificar_clientes(self.bio, [self.bio2], grupos)
        nombres = sorted(self.bio.sedes.values_list("nombre", flat=True))
        self.assertEqual(nombres.count("Bioagrícola Estero"), 1)
        self.assertIn("Pert Almacen (2)", nombres)  # no se juntó (se desmarcó): queda aparte, sin chocar
        self.assertFalse(any("·" in n for n in nombres))

    def test_desmarcar_un_grupo_lo_deja_separado(self):
        plan = unificar.plan_clientes(self.bio, [self.bio2])
        grupos = [[s.pk for s in g] for g in plan["grupos"] if g[0].pk != self.almacen.pk]
        unificar.unificar_clientes(self.bio, [self.bio2], grupos)
        self.assertTrue(Sede.objects.filter(pk=self.almacen2.pk, empresa=self.bio).exists())

    def test_sedes_repetidas_dentro_del_cliente_y_a_mano(self):
        otra = Sede.objects.create(empresa=self.bio, nombre="CORALINA", abonado="7129")
        self.client.force_login(self.supervisor)
        url = reverse("sedes_unificar", args=[self.bio.pk])
        r = self.client.get(url)
        self.assertEqual(len(r.context["grupos"]), 1)  # Coralina (las de otros clientes no cuentan)
        self.client.post(url, {"grupo": ["0"]})
        self.assertFalse(Sede.objects.filter(pk=otra.pk).exists())
        self.client.post(url, {"queda": self.estero.pk, "sobra": self.almacen.pk})
        self.assertFalse(Sede.objects.filter(pk=self.almacen.pk).exists())
