from datetime import date, time
from unittest import mock

from django.test import TestCase

from accounts.models import Empresa, Sede
from cronograma import picoplaca
from cronograma.festivos import es_festivo
from cronograma.models import PicoPlaca


def regla_villavo(**extra):
    datos = dict(ciudad="Villavicencio", decreto="Decreto 015 de 2026", desde=date(2026, 1, 26), hasta=date(2026, 12, 22),
                 lunes="5,6", martes="7,8", miercoles="9,0", jueves="1,2", viernes="3,4",
                 franjas="06:30-09:30, 17:00-20:00")
    datos.update(extra)
    return PicoPlaca.objects.create(**datos)


class FestivosTests(TestCase):
    def test_festivos_2026(self):
        for d in [date(2026, 1, 1), date(2026, 1, 12), date(2026, 4, 3), date(2026, 5, 18), date(2026, 8, 7),
                  date(2026, 8, 17), date(2026, 12, 8), date(2026, 12, 25)]:
            self.assertTrue(es_festivo(d), d)
        self.assertFalse(es_festivo(date(2026, 12, 15)))


class ReglaTests(TestCase):
    def setUp(self):
        regla_villavo()

    def test_martes_placa_8_en_la_manana(self):
        b, _ = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(7, 0), time(8, 0), time(12, 0))
        self.assertEqual(len(b), 1)
        self.assertIn("JSN758 tiene pico y placa en Villavicencio el martes 15/12/2026", b[0])

    def test_fuera_de_franja_no_bloquea(self):
        b, _ = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(9, 45), time(10, 0), time(16, 0))
        self.assertEqual(b, [])

    def test_otra_placa_ese_dia_libre_y_se_sugiere(self):
        b, _ = picoplaca.revisar("JSP949", date(2026, 12, 15), None, time(7, 0), time(8, 0), time(12, 0))
        self.assertEqual(b, [])
        s = picoplaca.sugerencias("JSN758", date(2026, 12, 15), None, time(7, 0), time(8, 0), time(12, 0))
        self.assertTrue(any("JSP949" in x and "libre" in x for x in s))

    def test_festivo_y_fin_de_vigencia(self):
        self.assertEqual(picoplaca.revisar("JSP949", date(2026, 12, 8), None, time(7, 0), time(8, 0), time(12, 0))[0], [])
        self.assertEqual(picoplaca.revisar("JSP949", date(2026, 12, 23), None, time(7, 0), time(8, 0), time(12, 0))[0], [])

    def test_viaje_a_otra_ciudad_solo_cuenta_la_salida(self):
        # Sale a las 10 de Villavicencio hacia Yopal (sin regla allá): no hay bloqueo aunque la visita sea en la franja
        b, avisos = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(10, 0), time(14, 0), time(16, 0), "Yopal")
        self.assertEqual(b, [])
        self.assertTrue(any("regresar" in a for a in avisos))
        b, _ = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(6, 0), time(9, 0), time(16, 0), "Yopal")
        self.assertEqual(b, [])
        b, _ = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(7, 0), time(9, 0), time(16, 0), "Yopal")
        self.assertEqual(len(b), 1)

    def test_exenta_y_sin_aprobar(self):
        PicoPlaca.objects.update(placas_exentas="JSN758")
        self.assertEqual(picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(7, 0), time(8, 0), time(12, 0))[0], [])
        PicoPlaca.objects.update(placas_exentas="", aprobada=False)
        self.assertEqual(picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(7, 0), time(8, 0), time(12, 0))[0], [])

    def test_destino_desde_la_sede(self):
        e = Empresa.objects.create(razon_social="Gases del Cusiana", nit="900")
        Sede.objects.create(empresa=e, nombre="EDS María Paz", ciudad="Yopal")
        self.assertEqual(picoplaca.ciudad_destino(None, "EDS María Paz"), "Yopal")


class IATests(TestCase):
    def test_propone_regla_nueva_sin_aprobar_y_no_repite(self):
        regla_villavo()
        respuesta = {"hay_medida": True, "decreto": "Decreto 010 de 2027", "desde": "2027-01-25", "hasta": "2027-12-21",
                     "lunes": "1,2", "martes": "3,4", "miercoles": "5,6", "jueves": "7,8", "viernes": "9,0",
                     "sabado": "", "domingo": "", "franjas": "06:30-09:30, 17:00-20:00", "aplica_festivos": False,
                     "fuente": "https://villavicencio.gov.co/x", "notas": "Polígono del centro", "confianza": "alta"}
        from config.ia import Respuesta
        import json

        falso = Respuesta(texto="Según la alcaldía: " + json.dumps(respuesta), modelo="m", tokens_entrada=10, tokens_salida=5)
        with mock.patch("cronograma.picoplaca.clave", return_value="X"), \
                mock.patch("config.ia.pedir", return_value=falso), \
                mock.patch("cronograma.picoplaca.avisar_propuestas") as aviso:
            r = picoplaca.revisar_con_ia(["Villavicencio"], hoy=date(2026, 12, 24))
            self.assertIn("NUEVA", r[0][1])
            aviso.assert_called_once()
            p = PicoPlaca.objects.get(propuesta_ia=True)
            self.assertFalse(p.aprobada)
            # La propuesta no bloquea hasta aprobarla
            self.assertEqual(picoplaca.revisar("JSP949", date(2027, 2, 3), None, time(7, 0), time(8, 0), time(9, 0))[0], [])
            r = picoplaca.revisar_con_ia(["Villavicencio"], hoy=date(2026, 12, 25))
            self.assertIn("sin cambios", r[0][1])
        p.aprobada = True
        p.save()
        self.assertEqual(len(picoplaca.revisar("JSP949", date(2027, 2, 2), None, time(7, 0), time(8, 0), time(9, 0))[0]), 0)
        self.assertEqual(len(picoplaca.revisar("JSP949", date(2027, 2, 5), None, time(7, 0), time(8, 0), time(9, 0))[0]), 1)


class CiudadesTests(TestCase):
    def test_todos_los_municipios_de_sedes_con_plazos(self):
        from django.utils import timezone

        from cronograma.models import RevisionPicoPlaca

        e = Empresa.objects.create(razon_social="Gases del Cusiana", nit="900")
        Sede.objects.create(empresa=e, nombre="EDS María Paz", ciudad="Yopal", departamento="Casanare")
        Sede.objects.create(empresa=e, nombre="Aguazul", ciudad="Aguazul, Casanare", departamento="Casanare")
        Sede.objects.create(empresa=e, nombre="Cabuyaro", ciudad="Cabuyaro", departamento="Meta")
        hoy = date(2026, 12, 24)
        lista = picoplaca.ciudades_a_revisar(hoy)
        self.assertEqual(lista[0], ("Villavicencio", ""))
        self.assertIn(("Yopal", "Casanare"), lista)
        self.assertIn(("Aguazul", "Casanare"), lista)
        # Revisado hace 3 días sin medida: no se repite (cada 30 días)
        RevisionPicoPlaca.objects.create(clave="cabuyaro", ciudad="Cabuyaro", revisada=timezone.now() - timezone.timedelta(days=3),
                                         hay_medida=False)
        self.assertNotIn(("Cabuyaro", "Meta"), picoplaca.ciudades_a_revisar(hoy))
        self.assertIn(("Cabuyaro", "Meta"), picoplaca.ciudades_a_revisar(hoy, todas=True))
        self.assertEqual(len(picoplaca.ciudades_a_revisar(hoy, maximo=2)), 2)

    def test_aviso_si_el_destino_no_se_ha_revisado(self):
        _, avisos = picoplaca.revisar("JSN758", date(2026, 12, 28), None, time(6, 0), time(9, 0), time(12, 0), "Acacías")
        self.assertTrue(any("Acacías todavía no se ha revisado" in a for a in avisos))


class ParImparTests(TestCase):
    def test_bogota_par_impar(self):
        PicoPlaca.objects.create(ciudad="Bogotá", desde=date(2026, 12, 1), modo="par_impar", pares="1,2,3,4,5",
                                 impares="6,7,8,9,0", dias_sin_medida="2026-12-31", franjas="06:00-21:00")
        # martes 15/12 (impar): no circulan 6-0 → JSN758 (8) restringido en Bogotá; JSP949 (9) también
        b, _ = picoplaca.revisar("JSN758", date(2026, 12, 15), None, time(4, 0), time(10, 0), time(15, 0), "Bogotá D.C.")
        self.assertTrue(b and "Bogotá" in b[0])
        # miércoles 16/12 (par): no circulan 1-5 → libres los dos
        self.assertEqual(picoplaca.revisar("JSN758", date(2026, 12, 16), None, time(4, 0), time(10, 0), time(15, 0), "Bogotá")[0], [])
        # 31/12 (impar) se levanta; sábado 19 no aplica
        self.assertEqual(picoplaca.revisar("JSN758", date(2026, 12, 31), None, time(4, 0), time(10, 0), time(15, 0), "Bogotá")[0], [])
        self.assertEqual(picoplaca.revisar("JSN758", date(2026, 12, 19), None, time(4, 0), time(10, 0), time(15, 0), "Bogotá")[0], [])
