# anp_arribos

Baja la "Consulta de arribos" de ANP y la guarda como CSV. ANP no tiene API: el script completa el formulario de SGP con Playwright, descarga el PDF que genera el servidor y lo parsea con pdfplumber.

## Instalación

```bash
pip install -r requirements.txt
playwright install chromium
```

## Uso

```bash
# próximos 7 días: Montevideo, pesquero + pesca congelada + reefer + carga general
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18

# solo pesqueros confirmados, guardando los PDF crudos
python anp_arribos.py --desde 2026-12-01 --hasta 2027-03-31 \
    --tipo pesquero --solo-confirmados \
    --out mvd_pesqueros.csv --guardar-pdf pdfs/

# con detalle: bandera, señal distintiva, puertos anteriores/siguientes, servicios, operaciones
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18 --detalle --guardar-pdf pdfs

# todos los puertos y todos los tipos
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18 --puerto todos --tipo todas

# re-parsear PDFs ya bajados (sin tocar el servidor); aplica los mismos filtros de puerto y tipo
python anp_arribos.py --from-pdf output/20261211-103000/pdfs/*.pdf

# ver el navegador si algo falla
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-12 --headful
```

Por defecto consulta **Montevideo** y los tipos que usaba el script PowerShell: **pesquero, pesca congelada, reefer y carga general**. `--tipo` acepta uno o varios. Con un solo tipo, el filtro lo hace ANP; con varios, se hace una sola consulta con todos los tipos y el script filtra las filas.

Cada ejecución guarda sus resultados en una carpeta nueva, `output/AAAAMMDD-HHMMSS/` (junto al script), así que nada se sobreescribe. `--out` y `--guardar-pdf` con rutas relativas quedan dentro de esa carpeta; con rutas absolutas se respetan. La carpeta base se cambia con `--output-dir`.

Columnas de `arribos.csv`: `puerto, arribo, salida, buque, tipo_buque, escala, viaje, agente, manifiesto_anio, manifiesto_nro`.

### Con `--detalle`

Pide a ANP el reporte **con detalle** y, además de `arribos.csv`, genera:

| Archivo | Una fila por | Contenido |
|---|---|---|
| `detalle_arribos.csv` | arribo | todo `arribos.csv` + `agente_buque, senal, bandera, calado_max, planta_amoniaco, estado_escala, eta, cta, rta, ets, cts, rts, agente_arribo, avituallamiento, combustible, pasajeros_*, calado_entrada, calado_salida, reparacion` + resúmenes `puertos_anteriores, puertos_siguientes, operaciones` |
| `movimientos.csv` | movimiento | lugar (atraque/fondeo), horas, bitas, forma de atraque |
| `puertos.csv` | puerto | `sentido` (anterior/siguiente), fecha, país, localidad |
| `servicios.csv` | servicio | servicio (combustible, avituallamiento, amarre...), cantidad, unidad, operador |
| `operaciones.csv` | operación | operador, carga/descarga, rubro, cantidad, peso |

Las tablas repetibles se unen con `detalle_arribos.csv` por `puerto, escala, viaje` (también traen `buque`). Fechas en ISO (`2026-10-02 13:00`), decimales con punto. `senal` es la señal distintiva (IRCS), útil para cruzar con listas de buques.

El reporte con detalle es mucho más pesado (unas 100 páginas por 50 pesqueros), así que con varios tipos hace **una consulta por tipo** en lugar de pedir todos y filtrar.

## Notas

- Si el rango supera 90 días, se parte en tramos de 90 con 5 s de pausa entre cada uno. Los duplicados se eliminan por puerto + escala + viaje.
- Sin `--detalle` pide el reporte simple (una línea por arribo), que es liviano.
- Las columnas se ubican por coordenada x (`COLUMNAS`, `COLS_*` en el script) y, en el detalle, las etiquetas se reconocen por estar en negrita. Si ANP cambia el reporte, hay que ajustar esos valores. Con `--guardar-pdf` quedan PDFs para comparar.
- El script avisa (`AVISO` por stderr) si la cantidad leída no coincide con "Cantidad total de registros listados" del PDF, o si hay líneas de detalle que no supo interpretar.
- Los datos de ANP cambian durante el día: dos corridas seguidas pueden diferir en algún arribo.
- Los ids de puerto y tipo de buque se relevaron en diciembre de 2026. También se puede pasar el id numérico directamente.
- Correrlo una vez por día como máximo. Es un sistema público sin API.
