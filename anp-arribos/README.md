# anp_arribos

Baja la "Consulta de arribos" de ANP y la guarda como CSV. ANP no tiene API: el script completa el formulario de SGP con Playwright, descarga el PDF que genera el servidor y lo parsea con pdfplumber.

## Instalación

```bash
pip install -r requirements.txt
playwright install chromium
```

## Uso

```bash
# próximos 7 días: Montevideo, pesquero + pesca congelada + reefer + carga general, con detalle
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18

# solo la tabla simple (mucho más liviano): genera solo arribos.csv
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18 --sin-detalle

# últimos 3 meses con detalle, en consultas de 15 días
python anp_arribos.py --desde 2026-09-11 --hasta 2026-12-11 --tramo-dias 15 --guardar-pdf pdfs

# solo pesqueros confirmados, guardando los PDF crudos
python anp_arribos.py --desde 2026-12-01 --hasta 2027-03-31 \
    --tipo pesquero --solo-confirmados --guardar-pdf pdfs

# todos los puertos y todos los tipos (conviene --sin-detalle: el detalle de todo es muy pesado)
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18 --puerto todos --tipo todas --sin-detalle

# re-parsear PDFs ya bajados (sin tocar el servidor); aplica los mismos filtros de puerto y tipo,
# y genera los CSV de detalle si el PDF lo trae
python anp_arribos.py --from-pdf output/20261211-103000/pdfs/*.pdf

# ver el navegador si algo falla
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-12 --headful
```

Por defecto consulta **Montevideo**, los tipos que usaba el script PowerShell (**pesquero, pesca congelada, reefer y carga general**) y pide el reporte **con detalle**. `--tipo` acepta uno o varios.

Cada ejecución guarda sus resultados en una carpeta nueva, `output/AAAAMMDD-HHMMSS/` (junto al script), así que nada se sobreescribe. `--out` y `--guardar-pdf` con rutas relativas quedan dentro de esa carpeta; con rutas absolutas se respetan. La carpeta base se cambia con `--output-dir`.

Columnas de `arribos.csv`: `puerto, arribo, salida, buque, tipo_buque, escala, viaje, agente, manifiesto_anio, manifiesto_nro`.

### Detalle (default)

Salvo que se pase `--sin-detalle`, pide a ANP el reporte **con detalle** y, además de `arribos.csv`, genera:

| Archivo | Una fila por | Contenido |
|---|---|---|
| `detalle_arribos.csv` | arribo | todo `arribos.csv` + `agente_buque, senal, bandera, calado_max, planta_amoniaco, estado_escala, eta, cta, rta, ets, cts, rts, agente_arribo, avituallamiento, combustible, pasajeros_*, calado_entrada, calado_salida, reparacion` + resúmenes `puertos_anteriores, puertos_siguientes, operaciones` |
| `movimientos.csv` | movimiento | lugar (atraque/fondeo), horas, bitas, forma de atraque |
| `puertos.csv` | puerto | `sentido` (anterior/siguiente), fecha, país, localidad |
| `servicios.csv` | servicio | servicio (combustible, avituallamiento, amarre...), cantidad, unidad, operador |
| `operaciones.csv` | operación | operador, carga/descarga, rubro, cantidad, peso |

Las tablas repetibles se unen con `detalle_arribos.csv` por `puerto, escala, viaje` (también traen `buque`). Fechas en ISO (`2026-10-02 13:00`), decimales con punto. `senal` es la señal distintiva (IRCS), útil para cruzar con listas de buques.

El reporte con detalle es mucho más pesado (unas 100 páginas por 50 pesqueros), así que con varios tipos hace **una consulta por tipo** (la corrida por defecto de 11 días tarda ~1,5 min). Con `--sin-detalle` y varios tipos hace una sola consulta con todos los tipos y filtra las filas.

## Tests

```bash
python -m unittest discover -s tests -v
```

Usan dos PDFs reales guardados en `tests/` (no consultan a ANP): `ejemplo_simple.pdf` (sin detalle, 420 arribos de todos los puertos) y `ejemplo_detalle.pdf` (con detalle, 277 pesqueros de Montevideo, 634 páginas). Tardan ~1,5 min.

## Notas

- El rango se parte en tramos de `--tramo-dias` (default y máximo 90, el límite de ANP) con 5 s de pausa entre consultas. Los duplicados entre tramos se eliminan por puerto + escala + viaje.
- **Validación:** cada consulta se controla contra "Cantidad total de registros listados" del PDF y se registra en `validacion.csv` (total del PDF, leídos, líneas sin interpretar, filas de cada sección, `ok`). Si alguna no cierra, el script termina con código de salida 1.
- Las columnas se ubican por coordenada x (`COLUMNAS`, `COLS_*` en el script) y, en el detalle, las etiquetas se reconocen por estar en negrita. Si ANP cambia el reporte, hay que ajustar esos valores. Con `--guardar-pdf` quedan PDFs para comparar.
- Los datos de ANP cambian durante el día: dos corridas seguidas pueden diferir en algún arribo.
- Los ids de puerto y tipo de buque se relevaron en diciembre de 2026. También se puede pasar el id numérico directamente.
- Correrlo una vez por día como máximo. Es un sistema público sin API.

## Análisis IUU (`analisis/`)

Cruza una corrida con detalle con la Combined IUU Vessel List de TMT ([iuu-vessels.org](https://iuu-vessels.org/Home/Search)) y genera los datos del informe de buques pesqueros e indicadores de pesca INDNR. Solo usa la biblioteca estándar, salvo el PDF.

```bash
# 1. lista IUU de TMT con el historial de cada buque (371 fichas, ~10 min; reutiliza las ya bajadas)
python analisis/tmt_descargar.py                     # -> output/tmt/fichas_tmt.json

# 2. datasets del informe a partir de una corrida con detalle
python analisis/informe_datos.py output/<corrida> output/tmt/fichas_tmt.json output/<corrida>/informe

# 3. informe en PDF (requiere playwright), más buques.csv y alertas.csv
python analisis/informe_pdf.py output/<corrida>/informe
```

Los textos de análisis del PDF son propios de cada corrida: se leen de `<carpeta_informe>/textos.json` (opcional; las claves están al principio de `informe_pdf.py`). Sin ese archivo salen solo las tablas y los textos fijos.

Para un período largo, bajarlo en tandas con `--guardar-pdf pdfs` y unirlas en una sola corrida (elimina los duplicados y valida cada PDF):

```bash
python anp_arribos.py --from-pdf output/<tanda1>/pdfs/*.pdf output/<tanda2>/pdfs/*.pdf
```

`informe_datos.py` escribe un JSON `{rows, meta}` por dataset: `entradas` (entradas reales), `buques` (ficha y puntaje por buque), `alertas` (cada indicador con su evidencia), `cruce_iuu`, `grupos` (llegadas coordinadas) y `descargas_grandes`. Los criterios de cada indicador están al principio del script.

- El cruce usa los nombres, señales y banderas **históricos** de cada ficha: la tabla de búsqueda de TMT solo muestra la señal actual. Una coincidencia de señal puede ser una reasignación del registro: confirmar con el IMO.
- Las escalas que ANP abre el día 1 a las 00:01 para buques que siguen en puerto no cuentan como entradas.
- ANP no informa el arte de pesca, y el peso de las operaciones mezcla kg y toneladas.
- No usa la descarga en Excel de TMT, que pide nombre, correo y organización.
