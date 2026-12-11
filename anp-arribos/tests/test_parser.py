"""Tests del parser con PDFs reales de ANP guardados en tests/ (no consultan el servidor).

    python -m unittest discover -s tests -v

- ejemplo_simple.pdf: reporte sin detalle, 01-11/12/2026, todos los puertos y tipos (420 arribos).
- ejemplo_detalle.pdf: reporte con detalle, Montevideo, pesqueros confirmados,
  01/10-01/12/2026 (277 arribos, 634 páginas).
"""

import csv
import sys
import tempfile
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

import anp_arribos as m  # noqa: E402

SIMPLE = AQUI / "ejemplo_simple.pdf"
DETALLE = AQUI / "ejemplo_detalle.pdf"


def _leer_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


class TestFormatos(unittest.TestCase):
    def test_numero(self):
        self.assertEqual(m._numero("3,20"), "3.20")
        self.assertEqual(m._numero("1.250,50"), "1250.50")
        self.assertEqual(m._numero("1000"), "1000")
        self.assertEqual(m._numero("NO"), "NO")

    def test_fecha_hora(self):
        self.assertEqual(m._fecha_hora("02/10/2026 13:00"), "2026-10-02 13:00")
        self.assertEqual(m._fecha_hora("02/10/2026"), "2026-10-02")
        self.assertEqual(m._fecha_hora("01/08/26"), "2026-08-01")
        self.assertEqual(m._fecha_hora("/ / 13:45"), "/ / 13:45")  # sin fecha: queda como viene


class TestTramos(unittest.TestCase):
    def test_tramos_de_15_dias(self):
        from datetime import date, timedelta
        t = list(m.tramos(date(2026, 9, 11), date(2026, 12, 11), 15))
        self.assertEqual(len(t), 7)
        self.assertEqual(t[0], (date(2026, 9, 11), date(2026, 9, 25)))
        self.assertEqual(t[-1], (date(2026, 12, 10), date(2026, 12, 11)))
        for (_, h), (d, _) in zip(t, t[1:]):
            self.assertEqual(d, h + timedelta(days=1))  # sin huecos ni solapamientos


class TestReporteSimple(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pares, cls.total, cls.no_leidas = m._parsear(SIMPLE.read_bytes())

    def test_total_coincide_con_el_pdf(self):
        self.assertEqual(self.total, 420)
        self.assertEqual(len(self.pares), 420)

    def test_campos_completos(self):
        for a, _ in self.pares:
            for f in ("puerto", "arribo", "salida", "buque", "tipo_buque", "escala", "viaje", "agente"):
                self.assertTrue(getattr(a, f), f"{f} vacío en {a}")

    def test_sin_detalle(self):
        self.assertFalse(any(d.senal or d.estado_escala for _, d in self.pares))

    def test_misma_escala_varios_viajes(self):
        # El ferry FRANCISCO hace 21 viajes (1..21) dentro de la misma escala
        francisco = [a for a, _ in self.pares if a.buque == "FRANCISCO" and a.escala == "20263525"]
        self.assertEqual(sorted(int(a.viaje) for a in francisco), list(range(1, 22)))

    def test_main_filtros_por_defecto(self):
        with tempfile.TemporaryDirectory() as tmp:
            m.main(["--from-pdf", str(SIMPLE), "--output-dir", tmp])
            run = next(Path(tmp).iterdir())
            filas = _leer_csv(run / "arribos.csv")
            self.assertEqual(len(filas), 56)  # Montevideo: 48 pesqueros + 8 carga general
            self.assertEqual({f["puerto"] for f in filas}, {"MONTEVIDEO"})
            self.assertFalse((run / "detalle_arribos.csv").exists())  # el PDF no trae detalle

    def test_main_todo_conserva_viajes(self):
        with tempfile.TemporaryDirectory() as tmp:
            m.main(["--from-pdf", str(SIMPLE), "--puerto", "todos", "--tipo", "todas", "--output-dir", tmp])
            run = next(Path(tmp).iterdir())
            self.assertEqual(len(_leer_csv(run / "arribos.csv")), 420)


class TestReporteDetalle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pares, cls.total, cls.no_leidas = m._parsear(DETALLE.read_bytes())
        cls.por_escala = {a.escala: (a, d) for a, d in cls.pares}

    def test_total_coincide_con_el_pdf(self):
        self.assertEqual(self.total, 277)
        self.assertEqual(len(self.pares), 277)

    def test_todas_las_lineas_interpretadas(self):
        self.assertEqual(self.no_leidas, [])

    def test_cantidades_por_seccion(self):
        # Contadas sobre el texto plano del PDF
        self.assertEqual(sum(len(d.movimientos) for _, d in self.pares), 390)
        self.assertEqual(sum(len(d.puertos) for _, d in self.pares), 1024)
        self.assertEqual(sum(len(d.servicios) for _, d in self.pares), 480)
        self.assertEqual(sum(len(d.operaciones) for _, d in self.pares), 271)

    def test_todos_con_senal_y_bandera(self):
        for a, d in self.pares:
            self.assertTrue(d.senal, a.buque)
            self.assertTrue(d.bandera, a.buque)

    def test_registro_completo(self):
        # LU QING YUAN YU 207: secciones repartidas en las páginas 120-122
        a, d = self.por_escala["20262526"]
        self.assertEqual(a.buque, "LU QING YUAN YU 207")
        self.assertEqual((d.senal, d.bandera, d.calado_max, d.planta_amoniaco), ("BZYI2", "CHINA", "7.00", "NO"))
        self.assertEqual(d.estado_escala, "Transferida")
        self.assertEqual((d.eta, d.cta, d.rts), ("2026-10-02", "2026-10-02 13:00", "2026-10-20 17:10"))
        self.assertEqual((d.avituallamiento, d.combustible, d.reparacion), ("SI", "NO", "SI"))
        self.assertEqual((d.calado_entrada, d.calado_salida), ("5", "5"))
        self.assertEqual(d.agente_arribo, "TIDEMAN S.A.")

        self.assertEqual(len(d.movimientos), 2)
        self.assertEqual(d.movimientos[1], {
            "numero": "2", "lugar": "ATRAQUE 13-MUELLE C", "cta": "2026-10-14 13:00",
            "rta": "2026-10-14 17:30", "cts": "2026-11-29 08:00", "rts": "2026-10-20 17:10",
            "bita_inicial": "153", "bita_final": "154", "forma_atraque": "Popa"})

        anteriores = [p for p in d.puertos if p["sentido"] == "anterior"]
        siguientes = [p for p in d.puertos if p["sentido"] == "siguiente"]
        self.assertEqual(len(anteriores), 10)
        self.assertEqual(siguientes, [{"sentido": "siguiente", "fecha": "2026-11-30",
                                       "pais": "ZONA", "localidad": "ALTA MAR"}])

        self.assertEqual(len(d.servicios), 4)
        self.assertEqual(d.servicios[1], {"servicio": "AVITUALLAMIENTO", "cantidad": "5",
                                          "unidad": "Toneladas", "operador": "ALIMENTOS DEL SUR S.A."})
        self.assertEqual(d.operaciones, [{"operador": "WALTOK S.A.", "operacion": "Carga",
                                          "rubro": "PERTRECHOS", "cantidad": "3", "peso": "3.00"}])

    def test_escribir_detalle(self):
        with tempfile.TemporaryDirectory() as tmp:
            cant = m.escribir_detalle(self.pares, Path(tmp))
            self.assertEqual(cant, {"detalle_arribos": 277, "movimientos": 390, "puertos": 1024,
                                    "servicios": 480, "operaciones": 271})
            filas = _leer_csv(Path(tmp) / "detalle_arribos.csv")
            fila = next(f for f in filas if f["escala"] == "20262526")
            self.assertEqual(fila["operaciones"], "Carga PERTRECHOS 3.00")
            self.assertEqual(fila["puertos_siguientes"], "2026-11-30 ZONA ALTA MAR")
            movs = _leer_csv(Path(tmp) / "movimientos.csv")
            self.assertEqual(list(movs[0])[:4], ["puerto", "escala", "viaje", "buque"])


if __name__ == "__main__":
    unittest.main()
