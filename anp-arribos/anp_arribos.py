#!/usr/bin/env python3
"""
Consulta de arribos de ANP (Uruguay) -> CSV.

No hay API pública: el script maneja el formulario web de SGP
(GeneXus) con Playwright, baja el PDF que genera el servidor y
lo convierte a una tabla con pdfplumber.

Uso:
    python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18
    python anp_arribos.py --desde 2026-12-01 --hasta 2027-03-31 --puerto montevideo --out mvd.csv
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
from dataclasses import dataclass, asdict, fields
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
                  solo_confirmados=False, solo_comercial=False,
                  headful=False, timeout_s=120) -> bytes:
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
        page.set_checked("[name=vDETALLEDEARRIBOS]", False)  # tabla simple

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
# Parseo del PDF (modo sin detalle)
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
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
    words.sort(key=lambda w: (w["top"], w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= Y_TOL:
            lines[-1].append(w)
        else:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
    return lines


def parsear_pdf(data: bytes) -> list[Arribo]:
    out: list[Arribo] = []
    puerto = ""
    with pdfplumber.open(BytesIO(data)) as pdf:
        for page in pdf.pages:
            for ln in _lineas(page):
                texto = " ".join(w["text"] for w in ln)
                if texto.startswith("Puerto de "):
                    puerto = texto.removeprefix("Puerto de ").strip()
                    continue
                first = ln[0]
                if not (FECHA_RE.match(first["text"]) and first["x0"] < 60):
                    continue  # encabezados, pie, etc.
                cols: dict[str, list[str]] = {}
                for w in ln:
                    cols.setdefault(_columna(w["x0"]), []).append(w["text"])
                row = {f.name: " ".join(cols.get(f.name, [])) for f in fields(Arribo) if f.name != "puerto"}
                row["arribo"] = _iso(row["arribo"])
                row["salida"] = _iso(row["salida"])
                out.append(Arribo(puerto=puerto, **row))
    return out


# --------------------------------------------------------------------------

def tramos(desde: date, hasta: date, dias: int = MAX_DIAS):
    cur = desde
    while cur <= hasta:
        fin = min(cur + timedelta(days=dias - 1), hasta)
        yield cur, fin
        cur = fin + timedelta(days=1)


def escribir_csv(rows: list[Arribo], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[x.name for x in fields(Arribo)])
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))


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
    ap.add_argument("--puerto", default="todos", help="nombre o id (montevideo, nueva palmira, ...)")
    ap.add_argument("--tipo", default="todas", help="tipo de buque (granelero, pesquero, ...)")
    ap.add_argument("--buque", default="", help="filtro por nombre de buque")
    ap.add_argument("--solo-confirmados", action="store_true")
    ap.add_argument("--solo-comercial", action="store_true", help="solo arribos con operación comercial")
    ap.add_argument("--out", type=Path, default=Path("arribos.csv"),
                    help="CSV de salida; si es relativo, va dentro de la carpeta de la ejecución")
    ap.add_argument("--guardar-pdf", type=Path,
                    help="carpeta para los PDF crudos; si es relativa, va dentro de la carpeta de la ejecución")
    ap.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "output",
                    help="carpeta base de resultados (default: output/ junto al script)")
    ap.add_argument("--from-pdf", type=Path, nargs="+", help="parsear PDFs locales en vez de consultar")
    ap.add_argument("--headful", action="store_true", help="mostrar el navegador (debug)")
    a = ap.parse_args(argv)

    if not a.from_pdf and (not (a.desde and a.hasta) or a.desde > a.hasta):
        ap.error("--desde y --hasta son obligatorios y desde <= hasta")

    # Cada ejecución en su propia carpeta con fecha y hora: nunca se pisa nada
    run_dir = crear_carpeta_ejecucion(a.output_dir)
    a.out = a.out if a.out.is_absolute() else run_dir / a.out
    if a.guardar_pdf and not a.guardar_pdf.is_absolute():
        a.guardar_pdf = run_dir / a.guardar_pdf
    print(f"Resultados en: {run_dir}", file=sys.stderr)

    rows: list[Arribo] = []
    if a.from_pdf:
        for p in a.from_pdf:
            rows += parsear_pdf(p.read_bytes())
    else:
        puerto = _lookup(PUERTOS, a.puerto, "Puerto")
        tipo = _lookup(TIPOS, a.tipo, "Tipo de buque")
        partes = list(tramos(a.desde, a.hasta))
        for i, (d, h) in enumerate(partes):
            print(f"[{i + 1}/{len(partes)}] {d} -> {h}", file=sys.stderr)
            pdf = descargar_pdf(d, h, puerto=puerto, tipo=tipo, buque=a.buque,
                                solo_confirmados=a.solo_confirmados,
                                solo_comercial=a.solo_comercial, headful=a.headful)
            if a.guardar_pdf:
                a.guardar_pdf.mkdir(parents=True, exist_ok=True)
                (a.guardar_pdf / f"arribos_{d}_{h}.pdf").write_bytes(pdf)
            rows += parsear_pdf(pdf)
            if i < len(partes) - 1:
                time.sleep(PAUSA_ENTRE_TRAMOS)

    # Un arribo puede aparecer en dos tramos: dedupe por puerto + escala + viaje
    # (una misma escala puede tener varios viajes, p.ej. ferries)
    seen, unicos = set(), []
    for r in rows:
        k = (r.puerto, r.escala, r.viaje) if r.escala else (r.puerto, r.buque, r.arribo)
        if k not in seen:
            seen.add(k)
            unicos.append(r)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    escribir_csv(unicos, a.out)
    print(f"{len(unicos)} arribos -> {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
