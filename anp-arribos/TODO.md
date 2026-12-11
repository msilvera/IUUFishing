# TODO: migrar `powershel-anp-consulta` a Python

Estado al 2026-12-11. La consulta de arribos ya está en Python (`anp_arribos.py`). Este archivo lista lo que todavía hace solamente el PowerShell. Todavía no se empezó.

## Contexto

Todo el flujo del PowerShell está **caído**. Las tres páginas que usaba redirigen (302) a `https://www.anp.com.uy/anp.html`:

| Página vieja | Usada por | Estado |
|---|---|---|
| `.../consultas/arribos/arribos_previstos.asp` | `Consulta-ANP-Arribos-Previstos.ps1` | dada de baja |
| `.../consultas/arribos/ocupacion_puerto.asp` | `Consulta-ANP-OcupacionPuerto.ps1` | dada de baja |
| `.../consultas/arribos/datos_arribos.asp` (ficha de cada buque) | los dos scripts de arriba | dada de baja |

El PowerShell no detecta el problema: guarda la página de error y manda igual el email con un zip sin datos.

Flujo original (punto de entrada: `Consulta-ANP-OcupacionPuerto.ps1`):

1. Ocupación del puerto, filtros Pesqueros (5), Pesca congelada (20), Reefers (10) y Carga general (9): HTML + fichas → zip.
2. Arribos previstos, los mismos 4 filtros: HTML + fichas → zip.
3. Después de cada consulta, `process-ANP-responses-find-in-iuu-list.ps1` lee las fichas, arma `ListOfVessels.csv` y busca cada buque en la lista IUU.
4. `SendEmail.ps1` manda un email HTML con las tablas y los dos zip adjuntos.

## Pendientes

### 1. Arribos previstos: hecho, con un faltante
- [x] Consulta por puerto, tipo de buque y rango de fechas → CSV (`anp_arribos.py`).
- [x] Correr los 4 tipos que usaba el PowerShell (pesquero, pesca congelada, reefer, carga general) en una sola ejecución. Ahora son el default de `--tipo`, con Montevideo como puerto por defecto.
- [ ] Definir el rango por defecto para la corrida diaria (por ejemplo, hoy + 7 días) para no tener que pasar fechas.

### 2. Datos de cada buque (antes venían de `datos_arribos.asp`)
El reporte nuevo **sin detalle** solo trae: puerto, arribo, salida, buque, tipo, escala, viaje, agente y manifiesto. Faltan los datos que daba la ficha y que importan para el análisis IUU:

- bandera, señal distintiva (IRCS), calado, planta frigorífica de amoníaco
- reparación, avituallamiento, combustible, cantidad de pasajeros, observaciones
- puertos anteriores y siguientes, operación prevista

- [x] Encontrado: está en el reporte **con detalle** del SGP.
- [x] El detalle es el default (`--sin-detalle` para la tabla simple): genera `detalle_arribos.csv` (equivalente a `ListOfVessels.csv`) más `movimientos`, `puertos`, `servicios` y `operaciones`. Ver README.
- [ ] No trae número IMO ni MMSI: solo nombre y señal distintiva.

### 3. Ocupación del puerto (`Consulta-ANP-OcupacionPuerto.ps1`)
- [ ] Buscar el equivalente en el SGP nuevo (`SGPMP_Consultas`) y ver si tiene un PDF o una tabla que se pueda parsear.
- [ ] Implementarlo con los mismos 4 tipos de buque y la misma estructura de salida (`output/AAAAMMDD-HHMMSS/`).
- [ ] Si ya no existe, decidir si se descarta.

### 4. Cruce con la lista IUU (`process-ANP-responses-find-in-iuu-list.ps1`)
- [ ] Portar la función `isVesselBlacklisted` y agregar al CSV una columna con el resultado (por ejemplo `iuu_match`).
- [ ] **Mejorar el criterio de coincidencia.** Hoy usa `Select-String` del nombre contra la fila entera del CSV, lo que da falsos positivos (un nombre corto aparece dentro de otro) y falsos negativos (variantes de escritura). Propuesta:
  - coincidencia exacta por señal distintiva (`senal` de `detalle_arribos.csv`) contra la columna `IRCS`; la ANP no da IMO ni MMSI;
  - nombre normalizado (mayúsculas, sin acentos ni puntuación) contra la columna `Name`, y también contra `NNR` (nombres anteriores);
  - marcar las coincidencias solo por nombre como "a revisar", no como confirmadas.
- [ ] **Actualizar la lista IUU.** `IUUList-20210704.csv` es de julio de 2021. Definir de dónde y cada cuánto se baja (la fuente original es la Combined IUU Vessel List) y que la ruta sea configurable. Hoy está fija en `C:\Users\msilvera\Documents\CODE\iuu-fishing-occ\...`, que ya no existe.
- [ ] Dejar afuera lo que no se va a usar (`BrokenFiles.csv` nunca se llenaba).

### 5. Email (`SendEmail.ps1`)
- [ ] Enviar un email HTML con un resumen: cantidad de arribos por tipo y, **destacados, los posibles buques IUU**.
- [ ] Adjuntar los CSV (y los PDF crudos, si se guardan) de la carpeta de la ejecución, en un zip.
- [ ] Credenciales de SendGrid por variable de entorno o `.env` (que ya está en `.gitignore`), **nunca en el código**. Hay antecedentes: el commit `f962fac` tuvo que sacar la key.
- [ ] Destinatarios configurables (hoy están escritos en el script).
- [ ] Mantener el texto de firma y el disclaimer de la fuente ANP.
- [ ] Opción `--sin-email` o `--dry-run` para pruebas.

### 6. Robustez y operación
- [ ] **Fallar de forma visible** si la ANP cambia algo: si no baja el PDF, si el parser no encuentra columnas o si la cantidad de filas no coincide con "Cantidad total de registros listados" del PDF. En ese caso, mandar un email de error en lugar de un email vacío.
- [ ] Un único punto de entrada para la corrida diaria (por ejemplo `python anp_diario.py`) que haga los puntos 1 a 5.
- [ ] Programarlo (Programador de tareas de Windows o similar), como máximo una vez por día.
- [ ] Log por ejecución dentro de `output/AAAAMMDD-HHMMSS/`.
- [x] Tests del parser con los PDF guardados en `tests/`, incluyendo el caso de una escala con varios viajes.

### 7. Limpieza (al final)
- [ ] Cuando el flujo en Python esté funcionando, archivar o borrar `powershel-anp-consulta/`, incluido `Consulta-ANP-Arribos-Previstos-Congelada.ps1`, que ya estaba sin usar.
- [x] `rArribosPrevistos (1).pdf` quedó como `tests/ejemplo_detalle.pdf`.
