"""Informe IUU en PDF a partir de los datasets de informe_datos.py.

Uso: python informe_pdf.py <carpeta_informe> [salida.pdf]
  carpeta_informe: la salida de informe_datos.py (entradas.json, buques.json, alertas.json, ...)
  salida.pdf:      por defecto <carpeta_informe>/informe_iuu.pdf

Arma un HTML (también queda como informe_iuu.html) y lo imprime con Chromium vía Playwright.
"""
import html
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

DIR = Path(sys.argv[1])
PDF = Path(sys.argv[2]) if len(sys.argv) > 2 else DIR / "informe_iuu.pdf"
MESES = {"09": "Setiembre*", "10": "Octubre", "11": "Noviembre", "12": "Diciembre*"}


def cargar(nombre):
    return json.loads((DIR / f"{nombre}.json").read_text(encoding="utf-8"))["rows"]


E, B, A, C, G, D = (cargar(n) for n in ("entradas", "buques", "alertas", "cruce_iuu", "grupos", "descargas_grandes"))
esc = lambda v: html.escape("" if v is None else str(v))


def n(v, dec=0):
    if v is None or v == "":
        return "—"
    s = f"{float(v):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s[:-2] if dec == 1 and s.endswith(",0") else s


def tabla(cols, filas, num=(), nw=("fecha", "senal")):
    cl = lambda c: ("n " if c in num else "") + ("nw" if c in nw else "")
    th = "".join(f'<th class="{cl(c)}">{esc(t)}</th>' for c, t in cols)
    trs = "".join("<tr>" + "".join(f'<td class="{cl(c)}">{f[c]}</td>' for c, _ in cols) + "</tr>" for f in filas)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>"


def barras(filas, label, series, colores=("#3b6ea8", "#e0a030")):
    mx = max((f[k] for f in filas for k, _ in series), default=1) or 1
    out = []
    for f in filas:
        bs = "".join(f'<div class="bar"><i style="width:{100 * f[k] / mx:.1f}%;background:{colores[j]}"></i><span>{n(f[k])}</span></div>'
                     for j, (k, _) in enumerate(series))
        out.append(f'<div class="brow"><div class="bl">{esc(f[label])}</div><div class="bb">{bs}</div></div>')
    ley = "".join(f'<span><i style="background:{colores[j]}"></i>{esc(t)}</span>' for j, (_, t) in enumerate(series)) if len(series) > 1 else ""
    return f'<div class="legend">{ley}</div><div class="bars">{"".join(out)}</div>'


# ---------- cálculos (los mismos que la página) ----------
ext = [b for b in B if b["origen"] == "Extranjera"]
uy = [b for b in B if b["origen"] == "Uruguay"]
vinc = {(c["buque"], c["senal"]) for c in C}
banderas = defaultdict(lambda: {"buques": 0, "entradas": 0})
for b in B:
    banderas[b["bandera"]]["buques"] += 1
for e in E:
    banderas[e["bandera"]]["entradas"] += 1
banderas = sorted(({"bandera": k, **v} for k, v in banderas.items()), key=lambda r: (-r["buques"], -r["entradas"]))
mensual = defaultdict(lambda: {"uy": 0, "ext": 0})
for e in E:
    mensual[e["mes"]]["uy" if e["origen"] == "Uruguay" else "ext"] += 1
mensual = [{"mes": MESES.get(k[5:], k), **v} for k, v in sorted(mensual.items())]
frec = [{"entradas": str(i), "uy": sum(1 for b in uy if b["entradas"] == i), "ext": sum(1 for b in ext if b["entradas"] == i)}
        for i in range(0, max(b["entradas"] for b in B) + 1)]
frec = [f for f in frec if f["uy"] or f["ext"]]


def estad(o):
    bs = [b for b in B if b["origen"] == o and b["entradas"] > 0]
    iv = [b["intervalo_mediana"] for b in bs if b["intervalo_mediana"] is not None]
    es = [e["estadia_dias"] for e in E if e["origen"] == o and e["estadia_dias"] is not None]
    return {"origen": o, "buques": n(len(bs)), "eb": n(st.median([b["entradas"] for b in bs]), 1),
            "iv": n(st.median(iv), 1) if iv else "—", "es": n(st.median(es), 1) if es else "—"}


tipos = [{"tipo": t, "uy": n(sum(1 for b in uy if b["tipo_anp"] == t)), "ext": n(sum(1 for b in ext if b["tipo_anp"] == t)),
          "ent": n(sum(1 for e in E if e["tipo_anp"].lower() == t.lower()))} for t in ("Pesquero", "Reefer")]
ind = Counter(k for k, _, _ in {(a["indicador"], a["buque"], a["senal"]) for a in A})
indicadores = [{"indicador": k, "buques": v} for k, v in ind.most_common()]
revisar = [b for b in B if b["puntaje"] > 0]
cnt_aten = Counter(b["atencion"] for b in revisar)

# ---------- HTML ----------
tag = lambda a: f'<span class="tag {esc(a)}">{esc(a)}</span>' if a else ""
link = lambda u: f'<a href="{esc(u)}">{esc(u.replace("https://", ""))}</a>' if str(u).startswith(("https://", "http://")) else esc(u)

H = f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Buques pesqueros en Montevideo: análisis IUU</title>
<style>
@page {{ size: A4; margin: 16mm 14mm 18mm; }}
body {{ font-family: "Segoe UI", Arial, sans-serif; font-size: 9.5pt; color: #1d1d1b; line-height: 1.45; }}
h1 {{ font-family: Georgia, serif; font-weight: 400; font-size: 21pt; margin: 0 0 4pt; line-height: 1.2; }}
h2 {{ font-size: 13pt; margin: 18pt 0 6pt; border-bottom: 1px solid #ccc; padding-bottom: 3pt; break-after: avoid; }}
h3 {{ font-size: 10.5pt; margin: 12pt 0 4pt; break-after: avoid; }}
p {{ margin: 0 0 6pt; }}
.muted, .note {{ color: #666; font-size: 8.5pt; }}
.lead {{ font-size: 11pt; }}
.kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8pt; margin: 10pt 0; }}
.kpi {{ border: 1px solid #ddd; border-radius: 6px; padding: 8pt; }}
.kpi b {{ display: block; font-family: Georgia, serif; font-weight: 400; font-size: 20pt; }}
.kpi span {{ color: #666; font-size: 8.5pt; }}
table {{ border-collapse: collapse; width: 100%; font-size: 8pt; margin: 4pt 0 8pt; }}
thead {{ display: table-header-group; }}
tr {{ break-inside: avoid; }}
th, td {{ text-align: left; padding: 3pt 5pt; border-bottom: 1px solid #e3e3e3; vertical-align: top; }}
th {{ color: #555; font-weight: 600; background: #f5f5f3; }}
.n {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.alert {{ border-left: 3px solid #b3261e; padding-left: 8pt; }}
.tag {{ padding: 0 5pt; border-radius: 8px; border: 1px solid #bbb; font-size: 7.5pt; }}
.tag.Alta {{ color: #b3261e; border-color: #b3261e; }} .tag.Media {{ color: #a66a00; border-color: #a66a00; }}
.legend {{ display: flex; gap: 12pt; font-size: 8pt; color: #555; margin: 2pt 0 4pt; }}
.legend i {{ display: inline-block; width: 8pt; height: 8pt; margin-right: 3pt; vertical-align: -1pt; }}
.bars {{ break-inside: avoid; }}
.brow {{ display: flex; align-items: center; gap: 6pt; margin: 2pt 0; }}
.bl {{ width: 32%; text-align: right; font-size: 8.5pt; }}
.bb {{ flex: 1; }}
.bar {{ display: flex; align-items: center; gap: 4pt; height: 9pt; font-size: 7.5pt; color: #555; }}
.bar i {{ display: block; height: 7pt; min-width: 1px; }}
.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14pt; }}
ul {{ margin: 0 0 6pt; padding-left: 14pt; }} li {{ margin-bottom: 3pt; }}
a {{ color: #2a5d9f; text-decoration: none; word-break: break-all; }}
.pb {{ break-before: page; }}
.nw {{ white-space: nowrap; }}
.keep {{ break-inside: avoid; }}
</style></head><body>

<h1>Buques pesqueros en el puerto de Montevideo: análisis orientado a pesca INDNR</h1>
<p class="muted">Arribos del 11 de setiembre al 10 de diciembre de 2026 (ANP, consulta de arribos con detalle), cruzados con la Combined IUU Vessel List de TMT (iuu-vessels.org). Generado el {date.today().strftime('%d/%m/%Y')}.</p>

<p class="lead">En estos tres meses entraron <b>{n(len(B))}</b> pesqueros y reefers distintos, que hicieron <b>{n(len(E))}</b> entradas reales.
<b>{n(len(ext))}</b> buques son extranjeros, de <b>{n(len({b['bandera'] for b in ext}))}</b> banderas.
<b>{n(len(vinc))}</b> buques tienen algún vínculo con la lista IUU (una señal distintiva histórica o una serie de nombres), y ninguno coincide con un buque listado hoy por nombre y señal.</p>

<div class="kpis">
<div class="kpi"><b>{n(len(B))}</b><span>buques (pesqueros y reefers)</span></div>
<div class="kpi"><b>{n(len(E))}</b><span>entradas reales al puerto</span></div>
<div class="kpi"><b>{n(len(ext))}</b><span>buques extranjeros</span></div>
<div class="kpi"><b>{n(len(vinc))}</b><span>buques con vínculo a la lista IUU</span></div>
</div>

<h2>Coincidencias con la lista IUU de TMT</h2>
<div class="alert">
<p class="note">Cruce por señal distintiva (IRCS) y nombre, usando el historial de cada buque listado o deslistado ({n(371)} fichas), y por series de nombres con buques en la lista.</p>
{tabla([("buque", "Buque en Montevideo"), ("senal", "Señal"), ("bandera", "Bandera"), ("tipo", "Coincide por"), ("iuu_nombre", "Buque de la lista IUU"), ("iuu_estado", "Estado TMT"), ("iuu_listados", "Listados por OROP")],
       [{k: esc(c[k]) for k in ("buque", "senal", "bandera", "tipo", "iuu_nombre", "iuu_estado", "iuu_listados")} for c in C])}
<p><b>HAI XING 1</b> (Tanzania) usa la señal 5IM615, que fue de HALELUYA, un palangrero listado por ICCAT entre 2021 y 2023 y que sigue en las listas de GFCM, SIOFA, CCSBT y NEAFC.
<b>KRIOS</b> (Uruguay) usa CXVZ, que fue de CAPTAIN NAS 2 cuando tenía bandera uruguaya: lo más probable es que Uruguay haya reasignado la señal.
Cuatro buques de la serie <b>LU RONG YUAN YU</b> entraron a Montevideo; TMT tiene buques de esa serie en la lista, incluidos casos de dos cascos usando el mismo nombre.
En todos los casos hay que confirmar con el IMO y el registro de bandera si se trata del mismo casco.</p>
<p class="note">Fichas: {" · ".join(link(c["url"]) for c in C if "GetVessel" in c["url"])}</p>
</div>

<div class="keep"><h2>Nacionalidades</h2>
<p>La flota uruguaya hace la mayoría de las entradas. Entre las extranjeras predominan España, China y Corea; Tanzania, Vanuatu y Chipre son registros abiertos que la ITF considera banderas de conveniencia.</p>
{barras(banderas, "bandera", [("buques", "Buques"), ("entradas", "Entradas reales")])}
</div>

<h2>Tipo de buque</h2>
<p>ANP clasifica solo como PESQUERO o REEFER; no informa el arte de pesca. Para saber si un buque es arrastrero, palangrero o potero hay que cruzarlo con los registros de las OROP o con Global Fishing Watch. Las series chinas LU QING YUAN YU y LU RONG YUAN YU son probablemente poteros o arrastreros de altura, pero es una hipótesis.</p>
{tabla([("tipo", "Tipo ANP"), ("uy", "Uruguayos"), ("ext", "Extranjeros"), ("ent", "Entradas reales")], tipos, num=("uy", "ext", "ent"))}

<h2>Frecuencia de entrada</h2>
<p>Los uruguayos hacen mareas cortas y vuelven a Montevideo. Los extranjeros entran casi siempre una sola vez en el período y se quedan más tiempo, para descargar, reparar o abastecerse.</p>
<div class="two">
<div><h3>Entradas reales por mes</h3>{barras(mensual, "mes", [("uy", "Uruguay"), ("ext", "Extranjeros")])}
<p class="note">* Setiembre empieza el 11 y diciembre llega al 10.</p></div>
<div><h3>Cuántas veces entró cada buque</h3>{barras(frec, "entradas", [("uy", "Uruguay"), ("ext", "Extranjeros")])}
<p class="note">"0": buques uruguayos amarrados todo el período, que solo tienen las escalas administrativas que ANP abre cada mes.</p></div>
</div>
<h3>Estadía e intervalo entre entradas (medianas)</h3>
{tabla([("origen", "Origen"), ("buques", "Buques"), ("eb", "Entradas por buque"), ("iv", "Días entre entradas"), ("es", "Días en puerto por escala")],
       [estad("Uruguay"), estad("Extranjera")], num=("buques", "eb", "iv", "es"))}

<h2 class="pb">Indicadores de pesca ilegal, no declarada o no reglamentada</h2>
<p>Ningún indicador prueba pesca INDNR: sirven para ordenar qué buques revisar primero. Los datos de ANP los declara el agente del buque.
De los {n(len(revisar))} buques con algún indicador, {n(cnt_aten['Alta'])} tienen atención alta, {n(cnt_aten['Media'])} media y {n(cnt_aten['Baja'])} baja.</p>
<div class="two">
<div><h3>Buques por indicador</h3>{barras(indicadores, "indicador", [("buques", "Buques")])}</div>
<div><h3>Llegadas coordinadas</h3><p class="note">Extranjeros de la misma bandera y agencia que llegaron con dos días o menos de diferencia.</p>
{tabla([("fecha", "Fecha"), ("bandera", "Bandera"), ("buques", "Buques")], [{k: esc(g[k]) for k in ("fecha", "bandera", "buques")} for g in G])}</div>
</div>

<h3>Patrones que vale la pena seguir</h3>
<ul>
<li><b>Flota china con perfil de apoyo en altamar.</b> Los LU QING YUAN YU (agencia TIDEMAN) llegaron en grupos, se repararon y estuvieron semanas en puerto sin descargar pesca ni cargar combustible. Encaja con buques que trasbordan y se abastecen en el mar: conviene revisar su AIS en la milla 200.</li>
<li><b>Banderas de registro abierto con nombres chinos.</b> Todos los buques tanzanos tienen nombres chinos, los atiende TIDEMAN y declaran como "puertos" anteriores solo posiciones en zona de altamar. JIA YUN y JIA HONG llegaron y salieron juntos. El cambio a una bandera de conveniencia es un indicador clásico de reflagging.</li>
<li><b>Meses o años sin puerto declarado.</b> SAE IN LEADER declara altamar desde 2017, y XIN RUN 379, SEVEN PARK y SOUTHERN PARK más de dos años. Puede ser una declaración incompleta, pero si es real implica trasbordos en el mar.</li>
<li><b>Reefer en ruta africana.</b> FRIO AEGEAN (Chipre) vino de Pointe-Noire y de altamar, cargó productos del mar en Montevideo y siguió a Douala. Hay que verificar el origen del pescado que cargó.</li>
<li><b>Buque de apoyo.</b> SERENA 11 (Vanuatu) cargó combustible como mercadería y víveres, y viene de Ciudad del Cabo y Busan. Puede ser un buque de abastecimiento de la flota de altamar.</li>
<li><b>Buques amarrados a cargo de ANP.</b> Los uruguayos con cero entradas no salieron en todo el período, y varios tienen a ANP como agente (SIGMA y VIKING SUR con señal provisoria ANP0xx): probablemente abandonados o en desguace, no es riesgo de pesca.</li>
</ul>

<h3>Buques a revisar, por puntaje</h3>
<p class="note">El puntaje suma el peso de cada indicador (4: señal histórica de un buque de la lista IUU; 3: serie con buques IUU; 2: bandera de registro abierto, altamar prolongada, prefijo de señal o reefer que carga pescado; 1: el resto). Alta: 6 o más; media: 3 a 5; baja: 1 o 2.</p>
{tabla([("at", "Atención"), ("buque", "Buque"), ("senal", "Señal"), ("bandera", "Bandera"), ("agente", "Agencia"), ("entradas", "Entradas"), ("estadia", "Estadía media (d)"), ("sinp", "Días sin puerto"), ("comb", "Combustible (t)"), ("desc", "Descargas"), ("pts", "Puntaje")],
       [{"at": tag(b["atencion"]), "buque": esc(b["buque"]), "senal": esc(b["senal"]), "bandera": esc(b["bandera"]), "agente": esc(b["agente"]),
         "entradas": n(b["entradas"]), "estadia": n(b["estadia_media"], 1), "sinp": n(b["dias_sin_puerto"]), "comb": n(b["combustible_t"], 1),
         "desc": n(b["descargas_pesca"]), "pts": n(b["puntaje"])} for b in revisar],
       num=("entradas", "estadia", "sinp", "comb", "desc", "pts"), nw=("senal", "buque", "at"))}

<h3>Descargas grandes de pescado</h3>
<p class="note">ANP no da la unidad del peso. En estas operaciones, por la cantidad de bultos, parece estar en kilos; en la mayoría del resto, en toneladas. Por eso el informe no suma toneladas descargadas.</p>
{tabla([("fecha", "Fecha"), ("buque", "Buque"), ("bandera", "Bandera"), ("operacion", "Operación"), ("operador", "Operador"), ("cantidad", "Bultos"), ("peso", "Peso declarado")],
       [{"fecha": esc(d["fecha"]), "buque": esc(d["buque"]), "bandera": esc(d["bandera"]), "operacion": esc(d["operacion"]), "operador": esc(d["operador"]),
         "cantidad": n(d["cantidad"]), "peso": n(d["peso_declarado"])} for d in D], num=("cantidad", "peso"))}

<h2 class="pb">Anexo A: evidencia de cada indicador</h2>
{tabla([("buque", "Buque"), ("bandera", "Bandera"), ("indicador", "Indicador"), ("evidencia", "Evidencia")],
       [{k: esc(a[k]) for k in ("buque", "bandera", "indicador", "evidencia")} for a in A])}

<h2>Anexo B: cómo se armó y qué limita el análisis</h2>
<ul>
<li>Fuente: la consulta de arribos con detalle de ANP para Montevideo, tipos pesquero, pesca congelada, reefer y carga general, en 28 consultas de 15 días; en todas el total de registros del PDF cerró con las filas leídas. Los buques de carga general no traen rubros de pesca y quedan fuera.</li>
<li>ANP abre una escala nueva el día 1 de cada mes a las 00:01 para cada buque que sigue en puerto. Esas escalas administrativas no se cuentan como entradas.</li>
<li>Lista IUU: las fichas públicas de iuu-vessels.org (listados y deslistados), con su historial de nombres, señales y banderas.</li>
<li>Banderas de conveniencia: Tanzania, Vanuatu y Chipre, según la lista de la ITF.</li>
<li>Sin arte de pesca, AIS ni licencias: los siguientes pasos naturales son Global Fishing Watch (encuentros y trasbordos en el mar), los registros de buques autorizados de las OROP (ICCAT, SIOFA, SPRFMO, NPFC) y el IMO de cada buque en Equasis.</li>
<li>Datos generados con <code>anp-arribos/analisis/</code> (tmt_descargar.py, informe_datos.py, informe_pdf.py).</li>
</ul>
</body></html>"""

html_path = PDF.with_suffix(".html")
html_path.write_text(H, encoding="utf-8")
with sync_playwright() as p:
    nav = p.chromium.launch()
    pag = nav.new_page()
    pag.goto(html_path.resolve().as_uri())
    pag.pdf(path=str(PDF), format="A4", print_background=True, display_header_footer=True,
            header_template="<span></span>",
            footer_template='<div style="font-size:7pt;color:#888;width:100%;text-align:center">'
                            'Buques pesqueros en Montevideo: análisis IUU · página <span class="pageNumber"></span> de <span class="totalPages"></span></div>',
            margin={"top": "16mm", "bottom": "18mm", "left": "14mm", "right": "14mm"})
    nav.close()
print(PDF)
