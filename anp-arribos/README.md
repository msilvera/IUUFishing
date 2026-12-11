# anp_arribos

Baja la "Consulta de arribos" de ANP y la guarda como CSV. ANP no tiene API: el script completa el formulario de SGP con Playwright, descarga el PDF que genera el servidor y lo parsea con pdfplumber.

## Instalación

```bash
pip install -r requirements.txt
playwright install chromium
```

## Uso

```bash
# próximos 7 días, todos los puertos
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-18

# Montevideo, solo pesqueros confirmados, guardando los PDF crudos
python anp_arribos.py --desde 2026-12-01 --hasta 2027-03-31 \
    --puerto montevideo --tipo pesquero --solo-confirmados \
    --out mvd_pesqueros.csv --guardar-pdf pdfs/

# re-parsear PDFs ya bajados (sin tocar el servidor)
python anp_arribos.py --from-pdf output/20261211-103000/pdfs/*.pdf

# ver el navegador si algo falla
python anp_arribos.py --desde 2026-12-11 --hasta 2026-12-12 --headful
```

Cada ejecución guarda sus resultados en una carpeta nueva, `output/AAAAMMDD-HHMMSS/` (junto al script), así que nada se sobreescribe. `--out` y `--guardar-pdf` con rutas relativas quedan dentro de esa carpeta; con rutas absolutas se respetan. La carpeta base se cambia con `--output-dir`.

Columnas: `puerto, arribo, salida, buque, tipo_buque, escala, viaje, agente, manifiesto_anio, manifiesto_nro`.

## Notas

- Si el rango supera 90 días, se parte en tramos de 90 con 5 s de pausa entre cada uno. Los duplicados se eliminan por puerto + escala + viaje.
- Siempre pide el reporte **sin detalle**. Con detalle es mucho más pesado (unas 166 páginas para una semana) y tiene otro layout.
- Las columnas se ubican por coordenada x (`COLUMNAS` en el script). Si ANP cambia el reporte, hay que ajustar esos valores. Con `--guardar-pdf` quedan PDFs para comparar.
- Los ids de puerto y tipo de buque se relevaron en diciembre de 2026. También se puede pasar el id numérico directamente.
- Correrlo una vez por día como máximo. Es un sistema público sin API.
