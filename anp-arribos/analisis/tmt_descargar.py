"""Descarga la Combined IUU Vessel List de TMT (iuu-vessels.org) con el historial de cada buque.

Uso: python tmt_descargar.py [carpeta]   (por defecto anp-arribos/output/tmt)

1. Busca en /Home/Search los buques listados y, aparte, listados + deslistados, de todas las OROP.
2. Escribe iuu_vessels_org.csv (id, estado, nombres, imo, ircs actuales).
3. Baja la ficha de cada buque (/Vessel/GetVessel/<id>) a fichas/<id>.html, 1,5 s entre pedidos.
   Las que ya están se reutilizan: para refrescarlas, borrar la carpeta fichas/.
4. Parsea las fichas a fichas_tmt.json: nombres, señales (IRCS) y banderas históricos, arte,
   historial de listados por OROP y comentario. La tabla de búsqueda solo trae la señal actual;
   el historial está solo en la ficha.

Usa las páginas públicas; no usa la descarga en Excel, que pide nombre, correo y organización.
"""
import csv
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://iuu-vessels.org"
UA = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}  # sin Accept, la búsqueda responde 500
OROPS = ["CCAMLR", "IATTC", "ICCAT", "IOTC", "NAFO", "NEAFC", "SEAFO", "WCPFC", "SPRFMO", "GFCM", "NPFC", "SIOFA", "CCSBT"]
FILA = re.compile(r'<a href="/Vessel/GetVessel/([0-9a-f-]+)">(.*?)</a></td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>', re.S)


def pedir(url, datos=None):
    body = urllib.parse.urlencode(datos).encode() if datos else None
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=UA), timeout=60) as r:
        return r.read().decode("utf-8", errors="replace")


def buscar(deslistados):
    """Sin deslistados: la página por defecto (listados de todas las OROP). Con deslistados: el formulario."""
    if not deslistados:
        return pedir(f"{BASE}/Home/Search")
    datos = [("SearchString", ""), ("Listed", "true"), ("Listed", "false"), ("Delisted", "true"), ("Delisted", "false")]
    for o in OROPS:
        datos += [(o, "true"), (o, "false")]
    return pedir(f"{BASE}/Home/Search", datos)


def filas(pagina):
    return [{"id": i, "nombres": [n.strip() for n in html.unescape(nm).split(",") if n.strip()],
             "imo": html.unescape(imo).strip(), "ircs": html.unescape(ircs).strip()}
            for i, nm, imo, ircs in FILA.findall(pagina)]


def texto(fragmento):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragmento))).strip()


def tabla(h, titulo):
    m = re.search(r"<h3>\s*" + re.escape(titulo) + r"\s*</h3>.*?<table.*?</table>", h, re.S)
    if not m:
        return []
    return [[texto(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            for tr in re.findall(r"<tr>(.*?)</tr>", m.group(0), re.S)[1:]]


def campo(h, etiqueta):
    m = re.search(r"<label>\s*" + re.escape(etiqueta) + r"\s*</label>\s*</td>\s*<td[^>]*>(.*?)</td>", h, re.S)
    return texto(m.group(1)) if m else ""


def ficha(r, h):
    nombres = set(r["nombres"])
    for row in tabla(h, "Name History"):
        nombres.update(n.strip() for n in row[-1].split(",") if n.strip())
    ircs = {x.strip() for x in re.split(r"[,/;]", r["ircs"]) if x.strip()}
    for row in tabla(h, "IRCS History"):
        ircs.update(x.strip() for x in row[-1].split(",") if x.strip())
    com = re.search(r'id="commentPanel"[^>]*>(.*?)</', h, re.S)
    return {
        "id": r["id"], "estado": r["estado"], "nombres": sorted(nombres), "ircs": sorted(ircs), "imo": r["imo"],
        "tipo": campo(h, "Vessel Type"), "arte": campo(h, "Gear Type"), "bandera_actual": campo(h, "Current Flag"),
        "banderas": [row[-1] for row in tabla(h, "Flag History") if row and row[-1]],
        "rfmo": [{"rfmo": row[0], "estado": row[1], "listado": row[2], "motivo": row[3][:300], "deslistado": row[4]}
                 for row in tabla(h, "RFMO History") if len(row) >= 5],
        "comentario": texto(com.group(1))[:900] if com else "",
        "url": f"{BASE}/Vessel/GetVessel/{r['id']}",
    }


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "output" / "tmt"
    (out / "fichas").mkdir(parents=True, exist_ok=True)

    listados = {r["id"] for r in filas(buscar(False))}
    todos = filas(buscar(True))
    if not listados or not todos:
        sys.exit("La búsqueda de iuu-vessels.org no devolvió buques: ¿cambió la página?")
    for r in todos:
        r["estado"] = "listado" if r["id"] in listados else "deslistado"
    with open(out / "iuu_vessels_org.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "estado", "nombres", "imo", "ircs"])
        for r in todos:
            w.writerow([r["id"], r["estado"], " | ".join(r["nombres"]), r["imo"], r["ircs"]])
    print(f"{len(listados)} listados, {len(todos)} con deslistados")

    fichas, fallidas = [], []
    for n, r in enumerate(todos, 1):
        f = out / "fichas" / f"{r['id']}.html"
        if not f.exists() or f.stat().st_size < 5000:
            try:
                f.write_text(pedir(f"{BASE}/Vessel/GetVessel/{r['id']}"), encoding="utf-8")
            except OSError as e:
                print(f"  {r['id']}: {e}")
            time.sleep(1.5)
            if n % 25 == 0:
                print(f"  {n}/{len(todos)} fichas")
        h = f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""
        if len(h) < 5000:
            fallidas.append(r["id"])
            continue
        fichas.append(ficha(r, h))
    (out / "fichas_tmt.json").write_text(json.dumps(fichas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(fichas)} fichas en {out / 'fichas_tmt.json'}")
    if fallidas:
        print(f"{len(fallidas)} fichas no se pudieron bajar; volver a correr para reintentarlas: {', '.join(fallidas)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
