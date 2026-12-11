#!/usr/bin/env python3
"""
Consulta de arribos de ANP (Uruguay) -> CSV.

No hay API pública: el script maneja el formulario web de SGP
(GeneXus) con Playwright, baja el PDF que genera el servidor y
lo convierte a una tabla con pdfplumber.

Uso:
    python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18      # Montevideo, tipos por defecto, con detalle
    python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18 --sin-detalle   # solo arribos.csv (liviano)
    python anp_arribos.py --desde 2026-12-01 --hasta 2027-03-31 --puerto todos --tipo todas
    python anp_arribos.py --from-pdf reporte.pdf          # solo parsear un PDF ya bajado

Rangos de más de 90 días se parten solos en tramos de 90.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, asdict, field, fields
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pdfplumber

BASE = "https://aplicaciones.anp.com.uy/SGPMP_Consultas/servlet/"
FORM_URL = BASE + "com.anp.sgp.consultas.narribosprevistos"
REPORT_URL = BASE + "com.anp.sgp.consultas.ararribosprevistos"

MAX_DIAS = 90          # límite del sistema (24 meses solo para CRUCERO)
PAUSA_ENTRE_TRAMOS = 5  # segundos, para no castigar el servidor

# Valores del <select> del formulario (relevados dic-2026).
PUERTOS = {
    "todos": "0", "montevideo": "1", "paysandu": "3", "nueva palmira": "4",
    "fray bentos": "5", "juan lacaze": "6", "salto": "7", "la paloma": "8",
}
TIPOS = {
    "todas": "0", "balizador": "21", "barcaza": "15", "buque tanque": "23",
    "cablero": "19", "cabotaje": "1", "carga general": "9", "cientifico": "13",
    "contenedores": "2", "crucero": "3", "de guerra": "11", "dique": "18",
    "draga": "14", "embar.deportiva": "22", "fluvial pasajeros": "12",
    "gangul": "24", "granelero": "4", "grua flotante": "16", "lancha": "25",
    "offshore": "26", "pesca congelada": "20", "pesquero": "5", "petrolero": "6",
    "ponton": "27", "reefer": "10", "remolcador": "7", "ro-ro": "8",
    "trafico bahia": "17",
}

# Los tipos que consultaba el script PowerShell original
TIPOS_DEFAULT = ["pesquero", "pesca congelada", "reefer", "carga general"]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.strip().lower()


def _lookup(table: dict[str, str], value: str, what: str) -> str:
    if value.isdigit():
        return value
    key = _norm(value)
    if key not in table:
        raise SystemExit(f"{what} desconocido: {value!r}. Opciones: {', '.join(table)}")
    return table[key]


# --------------------------------------------------------------------------
# Descarga (Playwright)
# --------------------------------------------------------------------------

def _fill_fecha(page, name: str, dt: datetime) -> None:
    """El campo tiene máscara GeneXus; tipear como un usuario es lo más estable."""
    sel = f"[name={name}]"
    page.click(sel, click_count=3)
    page.keyboard.type(dt.strftime("%d/%m/%y %H:%M"), delay=30)
    page.keyboard.press("Tab")
    got = page.input_value(sel)
    if not got.startswith(dt.strftime("%d/%m/%Y")):
        raise RuntimeError(f"No se pudo cargar la fecha en {name}: quedó {got!r}")


def descargar_pdf(desde: date, hasta: date, *, puerto="0", tipo="0", buque="",
                  solo_confirmados=False, solo_comercial=False, detalle=False,
                  headful=False, timeout_s=300) -> bytes:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful)
        ctx = browser.new_context(locale="es-UY")
        # El form abre el reporte con window.open; lo anulamos y lo bajamos
        # nosotros con la misma sesión.
        ctx.add_init_script("window.open = () => null;")
        page = ctx.new_page()
        page.set_default_timeout(timeout_s * 1000)
        page.goto(FORM_URL, wait_until="networkidle")

        page.select_option("[name=vPUEID]", puerto)
        page.select_option("[name=vTIPOBUQUEID]", tipo)
        _fill_fecha(page, "vVIAETA", datetime.combine(desde, datetime.min.time()))
        _fill_fecha(page, "vVIAETAFIN", datetime.combine(hasta, datetime.max.time().replace(second=0, microsecond=0)))
        if buque:
            page.fill("[name=vBUQNOM]", buque)
        page.set_checked("[name=vCOMERCIAL]", solo_comercial)
        page.set_checked("[name=vCONFIRMADOS]", solo_confirmados)
        page.set_checked("[name=vDETALLEDEARRIBOS]", detalle)

        with page.expect_response(
            lambda r: "narribosprevistos" in r.url and r.request.method == "POST"
        ):
            page.click("[name=BTNCONFIRMAR]")
        page.wait_for_load_state("networkidle")

        resp = ctx.request.get(REPORT_URL, timeout=timeout_s * 1000)
        body = resp.body()
        ctype = resp.headers.get("content-type", "")
        if "pdf" not in ctype or not body.startswith(b"%PDF"):
            # Probablemente un error de validación en el form
            msg = page.locator("body").inner_text()[:500]
            browser.close()
            raise RuntimeError(f"El servidor no devolvió un PDF ({ctype}). Página:\n{msg}")
        browser.close()
        return body


# --------------------------------------------------------------------------
# Parseo del PDF: fila principal (igual en el reporte con y sin detalle)
# --------------------------------------------------------------------------

@dataclass
class Arribo:
    puerto: str
    arribo: str          # ISO yyyy-mm-dd
    salida: str
    buque: str
    tipo_buque: str
    escala: str
    viaje: str
    agente: str
    manifiesto_anio: str
    manifiesto_nro: str


# Límites izquierdos de cada columna, en puntos (x0 del PDF).
# Relevados del reporte "Consulta de arribos" sin detalle.
COLUMNAS = [
    (0, "arribo"), (78, "salida"), (130, "buque"), (262, "tipo_buque"),
    (390, "escala"), (450, "viaje"), (472, "agente"),
    (770, "manifiesto_anio"), (810, "manifiesto_nro"),
]
FECHA_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
Y_TOL = 3  # buque y tipo vienen 1 pt desfasados respecto al resto de la fila


def _columna(x0: float) -> str:
    col = COLUMNAS[0][1]
    for lim, name in COLUMNAS:
        if x0 >= lim:
            col = name
    return col


def _iso(d: str) -> str:
    return datetime.strptime(d, "%d/%m/%Y").date().isoformat() if FECHA_RE.match(d) else d


def _lineas(page):
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False,
                               extra_attrs=["fontname"])
    words.sort(key=lambda w: (w["top"], w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        w["bold"] = "bold" in w["fontname"].lower()
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= Y_TOL:
            lines[-1].append(w)
        else:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
    return lines


def _fila_principal(ln, puerto: str) -> Arribo:
    cols: dict[str, list[str]] = {}
    for w in ln:
        cols.setdefault(_columna(w["x0"]), []).append(w["text"])
    row = {f.name: " ".join(cols.get(f.name, [])) for f in fields(Arribo) if f.name != "puerto"}
    row["arribo"] = _iso(row["arribo"])
    row["salida"] = _iso(row["salida"])
    return Arribo(puerto=puerto, **row)


# --------------------------------------------------------------------------
# Parseo del PDF (modo con detalle)
#
# Después de la fila principal de cada arribo vienen secciones opcionales.
# Las etiquetas están en negrita y los valores no. "Datos de viaje" y
# "Datos de movimientos" son pares etiqueta/valor en dos columnas; el resto
# son tablas. Una sección puede seguir en la página siguiente.
# --------------------------------------------------------------------------

@dataclass
class Detalle:
    agente_buque: str = ""
    senal: str = ""                 # señal distintiva (IRCS)
    bandera: str = ""
    calado_max: str = ""
    planta_amoniaco: str = ""
    estado_escala: str = ""
    eta: str = ""
    cta: str = ""
    rta: str = ""
    ets: str = ""
    cts: str = ""
    rts: str = ""
    agente_arribo: str = ""
    avituallamiento: str = ""
    combustible: str = ""
    pasajeros_a_bordo: str = ""
    pasajeros_desembarcan: str = ""
    pasajeros_embarcan: str = ""
    calado_entrada: str = ""
    calado_salida: str = ""
    reparacion: str = ""
    movimientos: list = field(default_factory=list)
    puertos: list = field(default_factory=list)
    servicios: list = field(default_factory=list)
    operaciones: list = field(default_factory=list)


CAMPOS_DETALLE = [f.name for f in fields(Detalle)
                  if f.name not in ("movimientos", "puertos", "servicios", "operaciones")]

# Etiqueta (normalizada, prefijo) -> campo
ETIQUETAS_VIAJE = [
    ("n de viaje", None), ("escala", None),  # ya están en la fila principal
    ("estado de la escala", "estado_escala"),
    ("eta", "eta"), ("cta", "cta"), ("rta", "rta"),
    ("ets", "ets"), ("cts", "cts"), ("rts", "rts"),
    ("agente del arribo", "agente_arribo"),
    ("avituallamiento", "avituallamiento"), ("combustible", "combustible"),
    ("cantidad de pasajeros a bordo", "pasajeros_a_bordo"),
    ("cantidad de pasajeros que desemb", "pasajeros_desembarcan"),
    ("cantidad de pasajeros que embarc", "pasajeros_embarcan"),
    ("calado estimado de entrada", "calado_entrada"),
    ("calado estimado de salida", "calado_salida"),
    ("reparacion", "reparacion"),
]
ETIQUETAS_MOV = [
    ("numero", "numero"), ("lugar", "lugar"),
    ("cta", "cta"), ("rta", "rta"), ("cts", "cts"), ("rts", "rts"),
    ("bita inicial", "bita_inicial"), ("bita final", "bita_final"),
    ("forma de atraque", "forma_atraque"),
]
CAMPOS_MOV = [c for _, c in ETIQUETAS_MOV]

# Límites izquierdos (x0) de las columnas de cada tabla
COLS_BUQUE = [(0, "agente_buque"), (280, "senal"), (415, "bandera"),
              (615, "calado_max"), (685, "planta_amoniaco")]
COLS_PUERTOS = [(0, "fecha"), (120, "pais"), (220, "localidad")]
COLS_SERVICIOS = [(0, "servicio"), (185, "cantidad"), (305, "unidad"), (425, "operador")]
COLS_OPERACIONES = [(0, "operador"), (120, "operacion"), (210, "rubro"),
                    (340, "cantidad"), (405, "peso")]

# Títulos y encabezados de tabla (todo en negrita) -> estado del parser
TITULOS = [
    ("datos de viaje", "viaje"), ("datos de movimientos", "mov"),
    ("puertos anteriores", "anterior"), ("puertos siguientes", "siguiente"),
    ("datos de servicios", "servicios"),
    ("servicio cantidad unidad operador", "servicios"),
    ("operador operacion rubro cantidad peso", "operaciones"),
    ("fecha salida pais localidad", None),        # sigue en anterior/siguiente
    ("agente de buque", "buque"), ("senal bandera", "buque"),
    ("manifiesto", "skip"), ("ano nro", "skip"), ("arribo salida buque", "skip"),
    ("opip", "skip"), ("telefonos", "skip"),
]
MARGEN_SUP = 65  # encabezado de página (filtros de la consulta)


def _por_columnas(ln, cols) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    for w in ln:
        name = cols[0][1]
        for lim, n in cols:
            if w["x0"] >= lim:
                name = n
        out.setdefault(name, []).append(w["text"])
    return {n: " ".join(out.get(n, [])) for _, n in cols}


def _etiqueta(texto: str, tabla) -> str | None:
    t = _norm(texto)
    for pref, campo in tabla:
        if t == pref or t.startswith(pref + " ") or (len(pref) > 6 and t.startswith(pref)):
            return campo
    return "?"


def _pares(ln, tabla) -> list[tuple[str | None, str]]:
    """Línea de dos columnas etiqueta/valor -> [(campo, valor), ...].

    Columna izquierda: etiqueta en negrita a la izquierda. Columna derecha: etiqueta
    en negrita desde x=530; su valor va alineado a la derecha, después de la etiqueta.
    """
    izq = [w for w in ln if w["bold"] and w["x0"] < 530]
    der = [w for w in ln if w["bold"] and w["x0"] >= 530]
    fin_der = max((w["x1"] for w in der), default=None)
    val_izq, val_der = [], []
    for w in ln:
        if w["bold"]:
            continue
        (val_der if fin_der is not None and w["x0"] > fin_der else val_izq).append(w["text"])
    out = []
    if izq:
        out.append((_etiqueta(" ".join(w["text"] for w in izq), tabla), " ".join(val_izq)))
    if der:
        out.append((_etiqueta(" ".join(w["text"] for w in der), tabla), " ".join(val_der)))
    return out


def _fecha_hora(s: str) -> str:
    s = s.strip()
    for fmt, out in (("%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M"), ("%d/%m/%Y", "%Y-%m-%d"),
                     ("%d/%m/%y", "%Y-%m-%d")):
        try:
            return datetime.strptime(s, fmt).strftime(out)
        except ValueError:
            pass
    return s  # p.ej. "/ / 13:45" (sin fecha): se deja como viene


def _numero(s: str) -> str:
    """'3,20' -> '3.20', '1.250,50' -> '1250.50'. Lo demás, igual."""
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(\.\d{3})*,\d+|\d+,\d+", s):
        return s.replace(".", "").replace(",", ".")
    return s


TOTAL_RE = re.compile(r"Cantidad total de registros listados:\s*(\d+)")


def _parsear(data: bytes) -> tuple[list[tuple[Arribo, Detalle]], int | None, list[str]]:
    """Lee el PDF (con o sin detalle).

    Devuelve [(arribo, detalle)], el total que declara el PDF y las líneas de
    detalle que no se pudieron interpretar (para avisar si ANP cambia el formato).
    """
    out: list[tuple[Arribo, Detalle]] = []
    total = None
    no_leidas: list[str] = []
    puerto = ""
    estado = "skip"
    det: Detalle | None = None
    mov: dict | None = None

    with pdfplumber.open(BytesIO(data)) as pdf:
        for page in pdf.pages:
            for ln in _lineas(page):
                texto = " ".join(w["text"] for w in ln)
                if m := TOTAL_RE.search(texto):
                    total = (total or 0) + int(m.group(1))
                    continue
                if ln[0]["top"] < MARGEN_SUP or texto.startswith("Emitido:"):
                    continue
                if texto.startswith("Puerto de "):
                    puerto = texto.removeprefix("Puerto de ").strip()
                    continue
                first = ln[0]
                if FECHA_RE.match(first["text"]) and first["x0"] < 60:
                    det, mov, estado = Detalle(), None, "skip"
                    out.append((_fila_principal(ln, puerto), det))
                    continue
                if all(w["bold"] for w in ln):
                    t = _norm(texto)
                    nuevo = next((e for pref, e in TITULOS if t.startswith(pref)), "?")
                    if nuevo != "?":
                        if nuevo is not None:
                            estado = nuevo
                        continue
                if det is None or estado == "skip":
                    continue

                if estado == "buque":
                    v = _por_columnas(ln, COLS_BUQUE)
                    for k, val in v.items():
                        setattr(det, k, _numero(val) if k == "calado_max" else val)
                    estado = "skip"
                elif estado == "viaje":
                    for campo, val in _pares(ln, ETIQUETAS_VIAJE):
                        if campo == "?":
                            no_leidas.append(texto)
                        elif campo:
                            if campo in ("eta", "cta", "rta", "ets", "cts", "rts"):
                                val = _fecha_hora(val)
                            elif campo.startswith("calado"):
                                val = _numero(val)
                            setattr(det, campo, val)
                elif estado == "mov":
                    for campo, val in _pares(ln, ETIQUETAS_MOV):
                        if campo == "?":
                            no_leidas.append(texto)
                            continue
                        if campo == "numero" or mov is None:
                            mov = dict.fromkeys(CAMPOS_MOV, "")
                            det.movimientos.append(mov)
                        mov[campo] = _fecha_hora(val) if campo in ("cta", "rta", "cts", "rts") else val
                elif estado in ("anterior", "siguiente"):
                    v = _por_columnas(ln, COLS_PUERTOS)
                    v["fecha"] = _fecha_hora(v["fecha"])
                    det.puertos.append({"sentido": estado, **v})
                elif estado == "servicios":
                    v = _por_columnas(ln, COLS_SERVICIOS)
                    v["cantidad"] = _numero(v["cantidad"])
                    det.servicios.append(v)
                elif estado == "operaciones":
                    v = _por_columnas(ln, COLS_OPERACIONES)
                    v["cantidad"] = _numero(v["cantidad"])
                    v["peso"] = _numero(v["peso"])
                    det.operaciones.append(v)
    return out, total, no_leidas


def parsear_pdf(data: bytes) -> list[Arribo]:
    return [a for a, _ in _parsear(data)[0]]


# --------------------------------------------------------------------------

def tramos(desde: date, hasta: date, dias: int = MAX_DIAS):
    cur = desde
    while cur <= hasta:
        fin = min(cur + timedelta(days=dias - 1), hasta)
        yield cur, fin
        cur = fin + timedelta(days=1)


def escribir_csv(rows: list[Arribo], path: Path) -> None:
    _csv(path, [x.name for x in fields(Arribo)], (asdict(r) for r in rows))


def _csv(path: Path, columnas: list[str], filas) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columnas)
        w.writeheader()
        w.writerows(filas)


CLAVE = ["puerto", "escala", "viaje", "buque"]


def escribir_detalle(pares: list[tuple[Arribo, Detalle]], carpeta: Path) -> dict[str, int]:
    """detalle_arribos.csv (una fila por arribo) + una tabla por cada sección repetible."""
    def clave(a: Arribo) -> dict:
        return {k: getattr(a, k) for k in CLAVE}

    def resumen(items, keys) -> str:
        return " | ".join(" ".join(i[k] for k in keys if i[k]) for i in items)

    filas = []
    for a, d in pares:
        fila = {**asdict(a), **{k: getattr(d, k) for k in CAMPOS_DETALLE}}
        fila["puertos_anteriores"] = resumen([p for p in d.puertos if p["sentido"] == "anterior"],
                                             ["fecha", "pais", "localidad"])
        fila["puertos_siguientes"] = resumen([p for p in d.puertos if p["sentido"] == "siguiente"],
                                             ["fecha", "pais", "localidad"])
        fila["operaciones"] = resumen(d.operaciones, ["operacion", "rubro", "peso"])
        filas.append(fila)
    cols = ([x.name for x in fields(Arribo)] + CAMPOS_DETALLE
            + ["puertos_anteriores", "puertos_siguientes", "operaciones"])
    _csv(carpeta / "detalle_arribos.csv", cols, filas)

    tablas = {
        "movimientos": CAMPOS_MOV,
        "puertos": ["sentido"] + [n for _, n in COLS_PUERTOS],
        "servicios": [n for _, n in COLS_SERVICIOS],
        "operaciones": [n for _, n in COLS_OPERACIONES],
    }
    cantidades = {"detalle_arribos": len(filas)}
    for nombre, campos in tablas.items():
        items = [{**clave(a), **i} for a, d in pares for i in getattr(d, nombre)]
        _csv(carpeta / f"{nombre}.csv", CLAVE + campos, items)
        cantidades[nombre] = len(items)
    return cantidades


def crear_carpeta_ejecucion(base: Path) -> Path:
    """output/AAAAMMDD-HHMMSS; si ya existe (dos corridas en el mismo segundo) agrega sufijo."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = base / stamp
    n = 1
    while True:
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
            return run_dir
        except FileExistsError:
            n += 1
            run_dir = base / f"{stamp}_{n}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Consulta de arribos ANP -> CSV")
    ap.add_argument("--desde", type=date.fromisoformat, help="YYYY-MM-DD")
    ap.add_argument("--hasta", type=date.fromisoformat, help="YYYY-MM-DD (incluido)")
    ap.add_argument("--puerto", default="montevideo",
                    help="nombre o id (montevideo, nueva palmira, ..., todos). Default: montevideo")
    ap.add_argument("--tipo", nargs="+", default=TIPOS_DEFAULT,
                    help="uno o más tipos de buque (pesquero, \"pesca congelada\", ..., todas). "
                         "Default: los que usaba el script PowerShell: " + ", ".join(TIPOS_DEFAULT))
    ap.add_argument("--buque", default="", help="filtro por nombre de buque")
    ap.add_argument("--solo-confirmados", action="store_true")
    ap.add_argument("--solo-comercial", action="store_true", help="solo arribos con operación comercial")
    det = ap.add_mutually_exclusive_group()
    det.add_argument("--detalle", dest="detalle", action="store_const", const=True, default=None,
                     help="(default) pedir el reporte con detalle (bandera, señal, puertos, servicios, "
                          "operaciones) y generar los CSV de detalle")
    det.add_argument("--sin-detalle", dest="detalle", action="store_const", const=False,
                     help="pedir solo el reporte simple (mucho más liviano): genera solo arribos.csv")
    ap.add_argument("--out", type=Path, default=Path("arribos.csv"),
                    help="CSV de salida; si es relativo, va dentro de la carpeta de la ejecución")
    ap.add_argument("--guardar-pdf", type=Path,
                    help="carpeta para los PDF crudos; si es relativa, va dentro de la carpeta de la ejecución")
    ap.add_argument("--tramo-dias", type=int, default=MAX_DIAS,
                    help=f"partir el rango en consultas de N días (1-{MAX_DIAS}, default {MAX_DIAS}). "
                         "Útil con detalle para rangos largos")
    ap.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "output",
                    help="carpeta base de resultados (default: output/ junto al script)")
    ap.add_argument("--from-pdf", type=Path, nargs="+", help="parsear PDFs locales en vez de consultar")
    ap.add_argument("--headful", action="store_true", help="mostrar el navegador (debug)")
    a = ap.parse_args(argv)

    if not a.from_pdf and (not (a.desde and a.hasta) or a.desde > a.hasta):
        ap.error("--desde y --hasta son obligatorios y desde <= hasta")
    if not 1 <= a.tramo_dias <= MAX_DIAS:
        ap.error(f"--tramo-dias tiene que estar entre 1 y {MAX_DIAS}")

    # Validar antes de crear la carpeta de la ejecución
    puerto = _lookup(PUERTOS, a.puerto, "Puerto")
    tipos = {_lookup(TIPOS, t, "Tipo de buque") for t in a.tipo}
    if "0" in tipos:
        tipos = {"0"}
    # Un solo tipo: lo filtra ANP. Varios: una sola consulta con todos y se filtra acá.
    tipo_consulta = next(iter(tipos)) if len(tipos) == 1 else "0"
    nombres_tipo = {_norm(n) for n, i in TIPOS.items() if i in tipos}
    if len(tipos) > 1 and len(nombres_tipo) < len(tipos):
        ap.error("con varios tipos, usar nombres o ids conocidos (ver --help)")
    nombre_puerto = next((_norm(n) for n, i in PUERTOS.items() if i == puerto), None)

    # Cada ejecución en su propia carpeta con fecha y hora: nunca se pisa nada
    run_dir = crear_carpeta_ejecucion(a.output_dir)
    a.out = a.out if a.out.is_absolute() else run_dir / a.out
    if a.guardar_pdf and not a.guardar_pdf.is_absolute():
        a.guardar_pdf = run_dir / a.guardar_pdf
    print(f"Resultados en: {run_dir}", file=sys.stderr)

    pares: list[tuple[Arribo, Detalle]] = []
    no_leidas: list[str] = []

    validacion: list[dict] = []

    def procesar(pdf: bytes, origen: str, desde="", hasta="", tipo="") -> None:
        """Parsea y valida: lo leído tiene que cerrar con el total que declara el PDF."""
        leidos, total, malas = _parsear(pdf)
        pares.extend(leidos)
        no_leidas.extend(malas)
        # Un PDF sin arribos no trae la línea de total
        ok = (total == len(leidos) if total is not None else not leidos) and not malas
        validacion.append({
            "origen": origen, "desde": desde, "hasta": hasta, "tipo": tipo,
            "total_pdf": "" if total is None else total, "leidos": len(leidos),
            "lineas_sin_interpretar": len(malas),
            "movimientos": sum(len(d.movimientos) for _, d in leidos),
            "puertos": sum(len(d.puertos) for _, d in leidos),
            "servicios": sum(len(d.servicios) for _, d in leidos),
            "operaciones": sum(len(d.operaciones) for _, d in leidos),
            "ok": "SI" if ok else "NO",
        })
        estado = "OK" if ok else "NO CIERRA"
        print(f"    {estado}: PDF declara {total if total is not None else 0}, leídos {len(leidos)}"
              + (f", {len(malas)} líneas sin interpretar" if malas else ""), file=sys.stderr)

    if a.from_pdf:
        for p in a.from_pdf:
            procesar(p.read_bytes(), p.name)
    else:
        # El reporte con detalle es pesado: con varios tipos, una consulta por tipo
        # en vez de pedir todos y filtrar.
        a.detalle = a.detalle is not False  # default: con detalle
        tipos_consulta = sorted(tipos) if a.detalle and len(tipos) > 1 else [tipo_consulta]
        consultas = [(d, h, t) for d, h in tramos(a.desde, a.hasta, a.tramo_dias) for t in tipos_consulta]
        for i, (d, h, t) in enumerate(consultas):
            print(f"[{i + 1}/{len(consultas)}] {d} -> {h} tipo={t}", file=sys.stderr)
            pdf = descargar_pdf(d, h, puerto=puerto, tipo=t, buque=a.buque,
                                solo_confirmados=a.solo_confirmados,
                                solo_comercial=a.solo_comercial, detalle=a.detalle,
                                headful=a.headful)
            if a.guardar_pdf:
                a.guardar_pdf.mkdir(parents=True, exist_ok=True)
                sufijo = f"_tipo{t}" if len(tipos_consulta) > 1 else ""
                (a.guardar_pdf / f"arribos_{d}_{h}{sufijo}.pdf").write_bytes(pdf)
            nombre_tipo = next((n for n, i in TIPOS.items() if i == t), t)
            procesar(pdf, f"{d}->{h} {nombre_tipo}", d.isoformat(), h.isoformat(), nombre_tipo)
            if i < len(consultas) - 1:
                time.sleep(PAUSA_ENTRE_TRAMOS)

    # Filtro local (necesario con varios tipos, y con --from-pdf)
    if puerto != "0" and nombre_puerto:
        pares = [(r, d) for r, d in pares if _norm(r.puerto) == nombre_puerto]
    if tipos != {"0"} and nombres_tipo:
        pares = [(r, d) for r, d in pares if _norm(r.tipo_buque) in nombres_tipo]

    # Un arribo puede aparecer en dos tramos: dedupe por puerto + escala + viaje
    # (una misma escala puede tener varios viajes, p.ej. ferries)
    seen, unicos = set(), []
    for r, d in pares:
        k = (r.puerto, r.escala, r.viaje) if r.escala else (r.puerto, r.buque, r.arribo)
        if k not in seen:
            seen.add(k)
            unicos.append((r, d))

    a.out.parent.mkdir(parents=True, exist_ok=True)
    escribir_csv([r for r, _ in unicos], a.out)
    print(f"{len(unicos)} arribos -> {a.out}", file=sys.stderr)

    # Consultando: el detalle es el default. Con --from-pdf depende de lo que traiga el PDF.
    tiene_detalle = any(d.senal or d.estado_escala for _, d in unicos)
    if a.from_pdf and a.detalle is not False and unicos and not tiene_detalle:
        if a.detalle:
            print("AVISO: el PDF no tiene detalle (¿se bajó con --sin-detalle?)", file=sys.stderr)
        else:
            print("El PDF no tiene detalle: solo se genera arribos.csv", file=sys.stderr)
    elif a.detalle is not False:
        cant = escribir_detalle(unicos, a.out.parent)
        print("detalle -> " + ", ".join(f"{k}.csv: {v}" for k, v in cant.items()), file=sys.stderr)
    if no_leidas:
        print(f"AVISO: {len(no_leidas)} líneas de detalle sin interpretar, p.ej.: {no_leidas[:3]}",
              file=sys.stderr)

    _csv(a.out.parent / "validacion.csv", list(validacion[0]) if validacion else ["origen"], validacion)
    malas = [v for v in validacion if v["ok"] != "SI"]
    if malas:
        print(f"ERROR: {len(malas)} de {len(validacion)} consultas no cierran: "
              + "; ".join(v["origen"] for v in malas) + " (ver validacion.csv)", file=sys.stderr)
        return 1
    print(f"Validación OK: {len(validacion)} consultas cierran con el total de su PDF "
          f"(ver validacion.csv)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
