"""Datos del informe IUU: arribos de pesqueros a Montevideo (ANP, con detalle) x lista IUU de TMT.

Uso: python informe_datos.py <corrida_anp> <fichas_tmt.json> <carpeta_salida>
  corrida_anp:     carpeta de anp_arribos.py con detalle (detalle_arribos, puertos, servicios, operaciones .csv)
  fichas_tmt.json: lo genera tmt_descargar.py
Escribe en carpeta_salida un JSON {rows, meta} por dataset del informe (entradas, buques, alertas,
cruce_iuu, grupos, descargas_grandes); meta lleva el código de este script.

Los indicadores orientan la revisión: ninguno prueba pesca INDNR. Criterios:
- Escalas administrativas: ANP abre una escala el día 1 a las 00:01 para los buques que siguen en
  puerto (CTA = RTA); no cuentan como entradas, pero sus días se suman a la estadía de la entrada previa.
- Estadía: hasta la salida real; sin ella, hasta la coordinada o el corte de los datos, lo que pase antes.
- Cruce IUU por señal distintiva y nombre históricos de cada ficha TMT, y por serie de nombres.
- Banderas de registro abierto: Tanzania, Vanuatu, Belice y Chipre (lista ITF de banderas de conveniencia).
- El peso de las operaciones mezcla kg y toneladas: no se suma.
"""
import csv
import json
import re
import statistics as st
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

RUN, TMT, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
CODIGO = Path(__file__).read_text(encoding="utf-8")
OUT.mkdir(parents=True, exist_ok=True)

PESCA = ("PESQUERO", "REEFER")
# Registros abiertos que la ITF considera banderas de conveniencia (presentes en los datos)
REGISTRO_ABIERTO = {"VANUATU", "TANZANIA UNITED REPUBLIC OF", "CYPRUS", "BELIZE"}
# Prefijos ITU de señal distintiva por bandera (solo las banderas presentes)
PREF = {
    "URUGUAY": ["CV", "CW", "CX"], "SPAIN": ["AM", "AN", "AO", "EA", "EB", "EC", "ED", "EE", "EF", "EG", "EH"],
    "CHINA": ["B"], "KOREA REPUBLIC OF": ["DS", "DT", "D7", "D8", "D9", "HL", "6K", "6L", "6M", "6N"],
    "GREAT BRITAIN": ["G", "M", "2", "VP", "VQ", "ZB", "ZC", "ZD", "ZE", "ZF", "ZG", "ZH", "ZI", "ZJ", "ZN", "ZO", "ZQ"],
    "TANZANIA UNITED REPUBLIC OF": ["5H", "5I"], "VANUATU": ["YJ"], "PORTUGAL": ["CQ", "CR", "CS", "CT", "CU"],
    "RUSSIAN FEDERATION": ["R", "UA", "UB", "UC", "UD", "UE", "UF", "UG", "UH", "UI"],
    "ECUADOR": ["HC", "HD"], "CYPRUS": ["5B", "C4", "H2", "P3"],
    "KENYA": ["5Y", "5Z"], "NAMIBIA": ["V5"], "ESTONIA": ["ES"], "SINGAPORE": ["9V", "S6"], "BELIZE": ["V3"],
    "TAIWAN PROVINCE OF CHINA": ["B"], "KOREA DEM PEOPLE S REP.": ["HM", "P5", "P6", "P7", "P8", "P9"],
}
BANDERA_ES = {
    "URUGUAY": "Uruguay", "SPAIN": "España", "CHINA": "China", "KOREA REPUBLIC OF": "Corea del Sur",
    "GREAT BRITAIN": "Reino Unido", "TANZANIA UNITED REPUBLIC OF": "Tanzania", "VANUATU": "Vanuatu",
    "PORTUGAL": "Portugal", "RUSSIAN FEDERATION": "Rusia", "ECUADOR": "Ecuador", "CYPRUS": "Chipre",
    "KENYA": "Kenia", "NAMIBIA": "Namibia", "ESTONIA": "Estonia", "SINGAPORE": "Singapur", "BELIZE": "Belice",
    "TAIWAN PROVINCE OF CHINA": "Taiwán", "KOREA DEM PEOPLE S REP.": "Corea del Norte (según ANP)",
}


def L(name):
    with open(RUN / f"{name}.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def norm(s):
    s = re.sub(r"\bN[°º]", "NO ", s, flags=re.I)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().upper()
    s = re.sub(r"\bN[O0]\b\.?", " ", s)
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def ircs_norm(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def dt(s):
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except (ValueError, TypeError):
            pass
    return None


def fnum(s):
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def escribir(nombre, rows, descripcion):
    meta = [{"label": "informe_datos.py", "value": CODIGO, "type": "code", "lang": "python"},
            {"label": "Entrada", "value": f"{RUN.name}/ (anp_arribos.py --detalle) + fichas de iuu-vessels.org"},
            {"label": "Qué es", "value": descripcion}]
    (OUT / f"{nombre}.json").write_text(json.dumps({"rows": rows, "meta": meta}, ensure_ascii=False), encoding="utf-8")


arr = L("detalle_arribos")
key = lambda x: (x["escala"], x["viaje"])
G = {n: defaultdict(list) for n in ("movimientos", "puertos", "servicios", "operaciones")}
for n in G:
    for r in L(n):
        G[n][key(r)].append(r)

pes = [a for a in arr if a["tipo_buque"] in PESCA]


def es_admin(a):
    """Escala que ANP abre el día 1 a las 00:01 para un buque que ya estaba en puerto: no es una entrada."""
    return a["cta"].endswith("00:01") and a["cta"][8:10] == "01" and a["rta"] == a["cta"]


def llegada(a):
    return dt(a["rta"]) or dt(a["eta"])


CORTE = max(llegada(a) for a in pes if llegada(a)).replace(hour=23, minute=59)
admin_de = defaultdict(dict)  # señal -> {inicio: escala administrativa}
for a in pes:
    if es_admin(a):
        admin_de[a["senal"]][dt(a["cta"])] = a


def salida(a):
    fin = dt(a["rts"])
    if not fin:
        fin = dt(a["cts"])
        return min(fin, CORTE) if fin else None
    # si la escala cierra a fin de mes (23:59) y sigue en una administrativa, el buque no salió
    sig = admin_de[a["senal"]].get(fin + timedelta(minutes=2))
    return salida(sig) if sig else fin


def estadia(a):
    """Días de la llegada a la salida, encadenando las escalas administrativas que siguen."""
    ini, fin = llegada(a), salida(a)
    return round((fin - ini).total_seconds() / 86400, 1) if ini and fin and fin >= ini else None


# ---------- TMT ----------
fichas = json.loads(TMT.read_text(encoding="utf-8"))
tmt_ircs, tmt_nombre, tmt_serie = defaultdict(dict), defaultdict(dict), defaultdict(dict)
for f in fichas:
    for x in f["ircs"]:
        if ircs_norm(x):
            tmt_ircs[ircs_norm(x)][f["id"]] = f
    for n in f["nombres"]:
        k = norm(n)
        if k:
            tmt_nombre[k][f["id"]] = f
        m = re.match(r"^([A-Z ]+?) ?\d+$", k)
        if m and len(m.group(1).strip()) > 5:
            tmt_serie[m.group(1).replace(" ", "")][f["id"]] = f


def serie_de(nombre):
    m = re.match(r"^([A-Z ]+?) ?\d+$", norm(nombre))
    return m.group(1).strip() if m else None


# ---------- entradas reales ----------
entradas = []
for a in pes:
    if es_admin(a):
        continue
    ll = llegada(a)
    entradas.append({
        "fecha": ll.date().isoformat() if ll else a["eta"], "mes": (ll.date().isoformat() if ll else a["eta"])[:7],
        "buque": a["buque"], "senal": a["senal"], "bandera": BANDERA_ES.get(a["bandera"], a["bandera"].title()),
        "origen": "Uruguay" if a["bandera"] == "URUGUAY" else "Extranjera", "tipo_anp": a["tipo_buque"],
        "estadia_dias": estadia(a), "combustible": a["combustible"], "reparacion": a["reparacion"],
        "escala": a["escala"], "viaje": a["viaje"],
    })
escribir("entradas", entradas, "Una fila por entrada real de un pesquero o reefer a Montevideo (sin las escalas administrativas que ANP abre el día 1 de cada mes para buques que ya estaban en puerto).")

# ---------- por buque ----------
por_buque = defaultdict(list)
for a in pes:
    por_buque[a["senal"] or norm(a["buque"])].append(a)

# grupos de llegada: misma bandera y agente, <= 2 días; un buque puede estar en varios en el período
ext_llegadas = sorted(((llegada(a), s, a) for s, aa in por_buque.items() for a in aa
                       if a["bandera"] != "URUGUAY" and not es_admin(a) and llegada(a)), key=lambda x: x[:2])
grupos_de, grupos, usadas = defaultdict(list), [], set()
for i, (t, s, a) in enumerate(ext_llegadas):
    if key(a) in usadas:
        continue
    miembros = {s: a}
    for t2, s2, a2 in ext_llegadas[i + 1:]:
        if (t2 - t).days > 2:
            break
        if key(a2) not in usadas and s2 not in miembros and a2["bandera"] == a["bandera"] and a2["agente_buque"] == a["agente_buque"]:
            miembros[s2] = a2
    if len(miembros) > 1:
        g = {"grupo": len(grupos) + 1, "fecha": t.date().isoformat(), "bandera": BANDERA_ES.get(a["bandera"], a["bandera"]),
             "agente": a["agente_buque"], "cantidad": len(miembros), "buques": ", ".join(a2["buque"] for a2 in miembros.values())}
        grupos.append(g)
        for s2, a2 in miembros.items():
            usadas.add(key(a2))
            grupos_de[s2].append(g)
escribir("grupos", grupos, "Buques extranjeros de la misma bandera y agencia que entraron con 2 días o menos de diferencia (todas las entradas del período).")

buques, alertas, cruce = [], [], []
for s, aa in por_buque.items():
    aa.sort(key=lambda a: llegada(a) or datetime.max)
    a0 = aa[-1]
    bandera = a0["bandera"]
    reales = [a for a in aa if not es_admin(a)]
    fechas = sorted(x for x in (llegada(a) for a in reales) if x)
    iv = [(b - a).days for a, b in zip(fechas, fechas[1:])]
    stays = [x for x in map(estadia, reales) if x is not None]
    ops = [o for a in aa for o in G["operaciones"][key(a)]]
    sv = [x for a in aa for x in G["servicios"][key(a)]]
    descargas = [o for o in ops if o["operacion"] == "Descarga" and o["rubro"] in ("PRODUCTOS DEL MAR", "CONGELADOS")]
    peso_desc = sum(fnum(o["peso"]) or 0 for o in descargas)
    comb = sum(fnum(x["cantidad"]) or 0 for x in sv if x["servicio"] == "CARGA DE COMBUSTIBLE" and x["unidad"] == "Toneladas")
    # por cada entrada: días desde el último puerto real declarado (o desde la última salida de Montevideo)
    dias_mar, p_real, p_alta, ll_mar, sal_ant = None, [], [], None, None
    for a in reales or aa[:1]:
        ant = [p for p in G["puertos"][key(a)] if p["sentido"] == "anterior"]
        ll = llegada(a)
        pr = [dt(p["fecha"]) for p in ant if p["pais"] != "ZONA" and dt(p["fecha"])]
        pa = [dt(p["fecha"]) for p in ant if p["pais"] == "ZONA" and dt(p["fecha"])]
        desde = max(pr) if pr else min(pa) if pa else None
        if ll and desde:
            if sal_ant and sal_ant > desde:
                desde = sal_ant
            d = (ll - desde).days
            if dias_mar is None or d > dias_mar:
                dias_mar, p_real, p_alta, ll_mar = d, pr, pa, ll
        sal_ant = salida(a) or sal_ant
    ext_ant = sorted({f"{p['localidad'].title()} ({p['pais'].title()})" for a in aa for p in G["puertos"][key(a)]
                      if p["sentido"] == "anterior" and p["pais"] not in ("ZONA", "URUGUAY")})
    tripul = sum(int(a["pasajeros_desembarcan"] or 0) for a in aa)
    tripul_max = max(int(a["pasajeros_desembarcan"] or 0) for a in aa)
    serie = serie_de(a0["buque"])

    # ---- indicadores (solo para orientar la revisión; ninguno prueba pesca INDNR) ----
    ind = []

    def alerta(codigo, texto, evidencia, peso):
        ind.append(codigo)
        alertas.append({"buque": a0["buque"], "senal": a0["senal"], "bandera": BANDERA_ES.get(bandera, bandera),
                        "indicador": texto, "evidencia": evidencia, "peso": peso})

    tmt_hits = list(tmt_ircs.get(ircs_norm(a0["senal"]), {}).values()) if a0["senal"] else []
    for f in tmt_hits:
        activos = [r["rfmo"] for r in f["rfmo"] if r["estado"] == "IUU Listed"]
        mismo_nombre = f["id"] in tmt_nombre.get(norm(a0["buque"]), {})
        alerta("iuu_ircs", "Señal distintiva registrada en la lista IUU",
               ("Coinciden el nombre y la señal: es el mismo buque. " if mismo_nombre else "") +
               f"{a0['senal']} figura en el historial de {', '.join(f['nombres'])} ({f['arte'] or 'arte s/d'}; banderas: {', '.join(f['banderas'])}). "
               f"TMT: {'listado' if f['estado'] == 'listado' else 'deslistado'}; listados vigentes: {', '.join(activos) or 'ninguno'}."
               + (f" {BANDERA_ES.get(bandera, bandera)} figura entre sus banderas anteriores: la señal pudo ser reasignada por ese registro."
                  if not mismo_nombre and any(b.upper().split()[0] == bandera.split()[0] for b in f["banderas"]) else ""), 4)
        cruce.append({"buque": a0["buque"], "senal": a0["senal"], "bandera": BANDERA_ES.get(bandera, bandera),
                      "tipo": "Nombre y señal" if mismo_nombre else "Señal distintiva", "iuu_nombre": ", ".join(f["nombres"]), "iuu_estado": f["estado"],
                      "iuu_ircs": ", ".join(f["ircs"]), "iuu_banderas": ", ".join(f["banderas"]), "iuu_arte": f["arte"],
                      "iuu_listados": ", ".join(f"{r['rfmo']} {r['estado'].replace('IUU Listed', 'listado').replace('Delisted', 'deslistado')}" for r in f["rfmo"]),
                      "iuu_comentario": f["comentario"][:600], "url": f["url"]})
    for f in tmt_nombre.get(norm(a0["buque"]), {}).values():
        if any(f is h for h in tmt_hits):
            continue
        alerta("iuu_nombre", "Nombre registrado en la lista IUU", f"{a0['buque']} coincide con {', '.join(f['nombres'])} ({f['estado']}).", 4)
        cruce.append({"buque": a0["buque"], "senal": a0["senal"], "bandera": BANDERA_ES.get(bandera, bandera), "tipo": "Nombre",
                      "iuu_nombre": ", ".join(f["nombres"]), "iuu_estado": f["estado"], "iuu_ircs": ", ".join(f["ircs"]),
                      "iuu_banderas": ", ".join(f["banderas"]), "iuu_arte": f["arte"], "iuu_listados": "", "iuu_comentario": f["comentario"][:600], "url": f["url"]})
    if serie and serie.replace(" ", "") in tmt_serie and not tmt_hits:
        lst = tmt_serie[serie.replace(" ", "")]
        alerta("iuu_serie", "Serie de nombres con buques en la lista IUU",
               f"{len(lst)} buques de la serie {serie} figuran en la lista de TMT ({sum(f['estado'] == 'listado' for f in lst.values())} siguen listados) (p.ej. {', '.join(sorted({n for f in list(lst.values())[:4] for n in f['nombres'] if norm(n).replace(" ", "").startswith(serie.replace(" ", ""))})[:4])}). "
               "TMT documenta casos de dos buques usando el mismo nombre de esta serie.", 3)
        cruce.append({"buque": a0["buque"], "senal": a0["senal"], "bandera": BANDERA_ES.get(bandera, bandera), "tipo": "Serie de nombres",
                      "iuu_nombre": f"{len(lst)} buques {serie} …",
                      "iuu_estado": f"{sum(f['estado'] == 'listado' for f in lst.values())} listados, {sum(f['estado'] != 'listado' for f in lst.values())} deslistados",
                      "iuu_ircs": ", ".join(sorted({x for f in lst.values() for x in f["ircs"]})),
                      "iuu_banderas": ", ".join(sorted({b for f in lst.values() for b in f["banderas"]})), "iuu_arte": ", ".join(sorted({f["arte"] for f in lst.values() if f["arte"]})),
                      "iuu_listados": "", "iuu_comentario": "", "url": "https://iuu-vessels.org/Home/Search"})
    if bandera != "URUGUAY":
        if bandera in REGISTRO_ABIERTO:
            alerta("registro_abierto", "Bandera de registro abierto", f"{BANDERA_ES[bandera]}: la ITF la incluye entre las banderas de conveniencia.", 2)
        ok = PREF.get(bandera)
        if ok and a0["senal"] and not any(a0["senal"].startswith(p) for p in ok):
            alerta("prefijo", "Señal distintiva no corresponde a la bandera", f"{a0['senal']} no tiene un prefijo ITU de {BANDERA_ES.get(bandera, bandera)}."
                   + (" El prefijo es de Corea del Sur: lo más probable es un error de carga de la bandera en ANP."
                      if bandera.startswith("KOREA DEM") and a0["senal"].startswith(tuple(PREF["KOREA REPUBLIC OF"])) else ""), 2)
        if dias_mar is not None and dias_mar >= 180:
            alerta("alta_mar", "Larga permanencia declarada en alta mar",
                   f"Los puertos anteriores declarados son todos 'ZONA ALTA MAR' desde {min(p_alta).date().isoformat()}" if not p_real
                   else f"Último puerto real declarado: {max(p_real).date().isoformat()}", 2)
            alertas[-1]["evidencia"] += f" (entrada del {ll_mar.date().isoformat()}, {dias_mar} días)."
        if not descargas and (comb > 0 or any(x["servicio"] == "AVITUALLAMIENTO" for x in sv) or any(a["reparacion"] == "SI" for a in aa)):
            alerta("sin_descarga", "Usa el puerto sin descargar pesca",
                   f"Recibió {'combustible (' + format(comb, '.0f') + ' t), ' if comb else ''}"
                   f"{'víveres, ' if any(x['servicio'] == 'AVITUALLAMIENTO' for x in sv) else ''}"
                   f"{'reparación, ' if any(a['reparacion'] == 'SI' for a in aa) else ''}sin declarar descarga de pescado.", 1)
        if s in grupos_de:
            alerta("grupo", "Llegada coordinada con otros buques", ("Una vez: " if len(grupos_de[s]) == 1 else f"{len(grupos_de[s])} veces: ")
                   + "; ".join(f"{g['fecha']} ({g['buques']})" for g in grupos_de[s][:3]) + ("; …" if len(grupos_de[s]) > 3 else "."), 1)
        if tripul_max >= 10:
            alerta("tripulacion", "Desembarco de tripulantes", f"Hasta {tripul_max} personas en una misma escala.", 1)
        if stays and max(stays) >= 60:
            alerta("estadia", "Estadía prolongada en puerto", f"Hasta {max(stays):.0f} días en una misma escala.", 1)
        if a0["tipo_buque"] == "REEFER" and any(o["rubro"] == "PRODUCTOS DEL MAR" for o in ops):
            alerta("reefer", "Reefer que carga pescado",
                   f"Viene de {', '.join(ext_ant) or 's/d'}; carga productos del mar en Montevideo.", 2)
    if a0["senal"].startswith("ANP") or (bandera == "URUGUAY" and a0["senal"] and not a0["senal"].startswith(("CV", "CW", "CX"))):
        alerta("senal_rara", "Señal distintiva no estándar", f"Señal '{a0['senal']}' (agente: {a0['agente_buque']}).", 1)

    peso_total = sum(x["peso"] for x in alertas if x["buque"] == a0["buque"] and x["senal"] == a0["senal"])
    buques.append({
        "buque": a0["buque"], "senal": a0["senal"], "bandera": BANDERA_ES.get(bandera, bandera.title()),
        "origen": "Uruguay" if bandera == "URUGUAY" else "Extranjera", "tipo_anp": a0["tipo_buque"].title(),
        "agente": a0["agente_buque"], "serie": serie or "", "calado": fnum(a0["calado_max"]),
        "entradas": len(reales), "escalas_admin": len(aa) - len(reales),
        "primera_entrada": fechas[0].date().isoformat() if fechas else "",
        "intervalo_mediana": st.median(iv) if iv else None,
        "estadia_media": round(st.mean(stays), 1) if stays else None, "estadia_max": max(stays) if stays else None,
        "dias_sin_puerto": dias_mar, "puertos_ext_anteriores": ", ".join(ext_ant),
        "descargas_pesca": len(descargas), "peso_descarga_declarado": round(peso_desc, 1),
        "combustible_t": round(comb, 1), "reparaciones": sum(a["reparacion"] == "SI" for a in aa),
        "tripulantes_desembarcados": tripul, "grupo": len(grupos_de.get(s, [])),
        "indicadores": len(ind), "puntaje": peso_total,
        "atencion": "Alta" if peso_total >= 6 else "Media" if peso_total >= 3 else "Baja" if peso_total else "",
        "lista_indicadores": ", ".join(ind),
    })

buques.sort(key=lambda b: (-b["puntaje"], b["bandera"], b["buque"]))
escribir("buques", buques, "Una fila por pesquero o reefer que pasó por Montevideo (clave: señal distintiva), con frecuencia, estadía, servicios, descargas e indicadores de riesgo.")
alertas.sort(key=lambda x: (-x["peso"], x["buque"]))
escribir("alertas", alertas, "Una fila por indicador de riesgo detectado en un buque. 'peso' ordena la revisión: 4 = señal histórica de un buque de la lista IUU, 3 = serie con buques IUU, 2 = bandera de registro abierto / alta mar / prefijo / reefer, 1 = el resto.")
escribir("cruce_iuu", cruce, "Coincidencias entre los buques que entraron a Montevideo y la Combined IUU Vessel List de TMT (iuu-vessels.org), por señal distintiva o nombre históricos, o por serie de nombres.")

# descargas grandes (para mostrar la inconsistencia de unidades)
grandes = []
for a in pes:
    for o in G["operaciones"][key(a)]:
        if o["rubro"] in ("PRODUCTOS DEL MAR", "CONGELADOS") and (fnum(o["peso"]) or 0) >= 10000:
            grandes.append({"buque": a["buque"], "bandera": BANDERA_ES.get(a["bandera"], a["bandera"]), "fecha": (llegada(a) or datetime.min).date().isoformat(),
                            "operacion": o["operacion"], "operador": o["operador"], "cantidad": fnum(o["cantidad"]), "peso_declarado": fnum(o["peso"])})
agg = defaultdict(lambda: {"cantidad": 0, "peso_declarado": 0, "ops": 0})
for g in grandes:
    k = (g["buque"], g["bandera"], g["fecha"], g["operacion"], g["operador"])
    agg[k]["cantidad"] += g["cantidad"] or 0
    agg[k]["peso_declarado"] += g["peso_declarado"] or 0
    agg[k]["ops"] += 1
escribir("descargas_grandes", [{"buque": k[0], "bandera": k[1], "fecha": k[2], "operacion": k[3], "operador": k[4], **v} for k, v in agg.items()],
         "Operaciones de pescado con peso declarado de 10.000 o más. ANP no da la unidad del peso: por la cantidad de bultos, en estas parece estar en kg, y en la mayoría del resto en toneladas.")

print(len(entradas), "entradas |", len(buques), "buques |", len(alertas), "alertas |", len(cruce), "cruces |", len(grupos), "grupos")
