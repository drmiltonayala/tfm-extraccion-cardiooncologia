# Extracción de variables de riesgo cardiovascular en cardio-oncología con modelos de lenguaje

Código del Trabajo de Fin de Máster de Milton René Ayala Escobar (Máster en Aplicaciones de Inteligencia Artificial en Sanidad, CEMP, 2026). El estudio compara cómo extraen 81 variables de riesgo cardiovascular 14 modelos de lenguaje (5 locales con Ollama y 9 comerciales por API) en 50 notas clínicas sintéticas, tomando como referencia el consenso de dos cardiólogos.

Este repositorio contiene el código, la instrucción que recibieron los modelos (prompt 1.1) y el esquema de variables (versión 1.2). No incluye las notas clínicas, las bases de anotación ni las salidas de los modelos. Las claves de las API se leen de variables de entorno y no figuran en ningún archivo. `Anexo_4_Codigo_benchmark.pdf` reúne estos archivos con numeración de líneas; es el documento que cita el anexo 4 de la memoria.

## Benchmark de extracción de variables · TFM Fase 1

Este programa corre la extracción de las 81 variables del esquema (la 82, `ID_Paciente`, se copia del nombre del archivo) en las 50 notas sintéticas. Lo hace con cada modelo, sea local (Ollama) o comercial (Claude, Gemini y ChatGPT). Después junta los resultados en bases con el mismo formato que las de Milton y Fair.

Todos los modelos reciben el mismo prompt (`insumos/prompt_v1.1.md`) y el mismo esquema (`insumos/esquema_82_variables.json`, versión 1.2). El esquema llega en 3 lotes por categoría, con temperatura 0 cuando el modelo la acepta.

## Archivos

| Archivo | Qué hace |
|---|---|
| `config/config.yaml` | Modelos, rutas, notas del piloto y del control, y precios. Es lo único que normalmente hay que editar. |
| `run_benchmark.py` | Hace las llamadas, valida cada respuesta y guarda todo. |
| `adaptadores.py` | Un adaptador por proveedor: Ollama, Anthropic, Google, OpenAI y uno simulado sin costo. |
| `validacion.py` | Lee el JSON, revisa valores, estrategia y evidencia, y verifica que la evidencia esté en la nota. |
| `reglas.py` | Reglas deterministas del manual (R0–R3) para la versión "con reglas". |
| `consolidar.py` | Arma las bases por modelo y el resumen de la corrida. |
| `analisis/analisis_consenso.py` | Calcula frente a la base de consenso las tablas 3, 5, 6, 7 y 8 y los apartados 5.3 a 5.10 de la memoria. |
| `analisis/analisis_complementarios_memoria.py` | Calcula la descripción de la referencia, la concordancia entre anotadores, la línea base, el tiempo por nota y la figura 1. |

## 1. Instalar (una sola vez)

Necesita Python 3.10 o superior. En una terminal (PowerShell), dentro de esta carpeta:

```
pip install -r requirements.txt
```

## 2. Claves de las API

Las claves se guardan como variables de entorno de Windows. Nunca van en el código ni en `config.yaml`. Se configuran una vez:

```
setx ANTHROPIC_API_KEY "su-clave"
setx GEMINI_API_KEY "su-clave"
setx OPENAI_API_KEY "su-clave"
```

Cierre la terminal y abra una nueva para que las tome. En Gemini use una clave del nivel pagado: en el nivel gratuito, Google puede usar el contenido para mejorar sus productos.

## 3. Modelos locales (Ollama)

Con Ollama instalado, descargue los modelos de la configuración:

```
ollama pull llama3.1:8b
ollama pull qwen3.5:9b
ollama pull gemma4:12b
ollama pull gemma4:26b-a4b-it-qat
ollama pull qwen2.5:14b-instruct-q4_K_M
```

Durante una corrida, `ollama ps` muestra qué parte del modelo está en la GPU. Con 16 GB de VRAM, los modelos de 8–12B deberían aparecer al 100 % en la GPU. El de 26B-A4B queda repartido entre GPU y RAM, y aun así corre aceptablemente porque activa unos 4B parámetros a la vez. `medgemma:27b` está desactivado en la configuración porque es denso y sería lento; se activa con `activo: true`.

El programa pide a Ollama una ventana de 16.384 tokens. Por defecto Ollama usa una más corta y cortaría el catálogo sin avisar.

## 4. Prueba sin costo

```
python run_benchmark.py --modelos simulado --notas 31590,31356
python consolidar.py
```

Esta prueba no llama a ninguna API. Si termina sin errores y aparece la carpeta `resultados/`, la instalación está bien. Después borre las carpetas `salidas/simulado` y `resultados/`.

## 5. Piloto (5 notas)

Las notas del piloto están en `corrida.notas_piloto`: 31488, 123456, 32102, 32354 y 31312. Hay una por tipo de cáncer o subtipo, incluida la más larga, y ninguna es de la submuestra de 10. Se corre un modelo local y uno comercial:

```
python run_benchmark.py --modelos ollama_qwen3.5_9b,claude_haiku_5.5 --piloto
python consolidar.py
```

Revise `resultados/resumen_corrida.csv` y el registro `salidas/registro_llamadas.jsonl`.

**Importante:** el piloto sirve para corregir problemas técnicos (parámetros que una API rechaza, JSON mal formado, tiempos). Si después del piloto se cambia el contenido del prompt, se guarda como una versión nueva (`prompt_v1.2.md`) y se deja constancia en el Registro de decisiones.

## 6. Corrida completa, por etapas

Cada modelo tiene una `etapa` en la configuración. Se corre de lo más barato a lo más caro y, antes de pasar a la siguiente etapa, se revisan el gasto real y los problemas técnicos:

| Etapa | Modelos | Costo estimado (50 notas) |
|---|---|---|
| 0 | Locales (Ollama) | 0 USD |
| 1 | Comerciales ligeros: Haiku 5.5, Gemini 3.5 Flash-Lite, gpt-6-luna | ~3 USD |
| 2 | Comerciales medios: Sonnet 5.5, Gemini 4 Hydrogen, gpt-6.2-sol | ~28 USD |
| 3 | Comerciales altos: Opus 5.5, Gemini 4 Carbon, gpt-6.3-astra | ~80 USD |

En cada etapa con un proveedor nuevo, primero el piloto (5 notas, centavos) y después las 50 notas con un tope de gasto:

```
python run_benchmark.py --etapa 1 --piloto
python run_benchmark.py --etapa 1 --tope-usd 5
python consolidar.py
```

`--tope-usd` detiene la ejecución cuando el costo estimado acumulado llega al valor indicado. El gasto se revisa después de cada llamada, así que puede pasarse por el costo de una llamada. Lo hecho queda guardado y, al volver a ejecutar, se continúa desde ahí.

La decisión de pasar a la etapa siguiente depende solo del presupuesto y de los problemas técnicos, no del rendimiento de los modelos. Todo modelo corrido se reporta.

Para correr todos los modelos activos de una vez: `python run_benchmark.py`. En cualquier caso, se puede interrumpir con Ctrl+C: al volver a ejecutarlo continúa donde iba. Las llamadas que fallaron por la API (por ejemplo, por límite de uso) se reintentan solas en la siguiente ejecución. Para repetir algo que ya está hecho, use `--forzar`.

## 7. Corrida de control (sin estrategia ni evidencia)

Mide si pedir la estrategia y la evidencia cambia el rendimiento. Usa `insumos/prompt_v1.1_control.md`, que es idéntico al prompt principal salvo en dos cosas: no tiene la sección "Estrategia y evidencia" y la salida pide solo `valor`. Corre las 10 notas de la submuestra (`corrida.notas_control`) con un modelo local y uno comercial:

```
python run_benchmark.py --modelos ollama_qwen3.5_9b,claude_sonnet_5.5 --control
python consolidar.py
```

Sus resultados quedan aparte, como si fuera otro modelo (`<modelo>__control`). Así se comparan, en las mismas 10 notas, el mismo modelo con y sin estrategia. El registro anota en cada llamada qué variante y qué prompt se usaron.

## 8. Sensibilidad al razonamiento en OpenAI

El benchmark principal corre los modelos de OpenAI con `reasoning: {effort: low}`, y los de
Claude y Gemini con el razonamiento por defecto de cada proveedor. Para medir el efecto, hay
tres entradas extra en `config/config.yaml` (`openai_gpt6_luna_razdef`,
`openai_gpt6.2_sol_razdef`, `openai_gpt6.3_astra_razdef`), iguales a las originales salvo que
no fijan el razonamiento. Usan el mismo prompt y el mismo esquema, están desactivadas
(`activo: false`, solo corren si se nombran en `--modelos`) y guardan sus salidas en su propia
carpeta. Siempre con piloto primero y con `--tope-usd`:

```
python run_benchmark.py --modelos openai_gpt6_luna_razdef --piloto --tope-usd 1
python run_benchmark.py --modelos openai_gpt6_luna_razdef --tope-usd 3
python run_benchmark.py --modelos openai_gpt6.2_sol_razdef --piloto --tope-usd 3
python run_benchmark.py --modelos openai_gpt6.2_sol_razdef --tope-usd 15
python run_benchmark.py --modelos openai_gpt6.3_astra_razdef --notas 31590,31356,31247,30972,31988,31213,30741,31109,31283,30717 --tope-usd 12
python consolidar.py
```

Para astra se usa `--notas` con las 10 notas de `corrida.notas_control`, no `--control`, que
cambiaría el prompt. Los topes de las corridas completas se ajustan después de ver el costo
real de cada piloto.

## Qué se guarda

- `salidas/<modelo>/<nota>_L<lote>.json`: la respuesta original del modelo y la validación de cada variable.
- `salidas/registro_llamadas.jsonl`: una línea por intento. Incluye fecha, modelo, parámetros enviados, tokens, segundos, costo estimado, la respuesta completa y la huella (sha) del prompt y del esquema. Desde el 2026-12-13 también registra el razonamiento interno que informa cada API, solo como dato: `tokens_razonamiento` (Google y OpenAI; ya va incluido en `tokens_salida`, que es lo que se cobra) y, en Claude, `bloques_razonamiento` y `caracteres_razonamiento`, porque su API no separa esos tokens. Las corridas anteriores no tienen estos campos.
- `resultados/<modelo>_crudo.csv` y `resultados/<modelo>_con_reglas.csv`: las bases, con una fila por paciente y una columna por variable.
- `resultados/<modelo>_estrategias.csv` y `resultados/<modelo>_evidencias.csv`: la estrategia declarada y el fragmento citado en cada celda.
- `resultados/largo_todos_los_modelos.csv`: todo junto, una fila por modelo, nota y variable. Es el formato para el análisis estadístico.
- `resultados/resumen_corrida.csv`: por modelo, los lotes fallidos, las variables faltantes, los valores fuera del catálogo, el % de evidencia que no está en la nota, el tiempo, los tokens y el costo.

## Cómo se tratan los problemas

| Situación | Qué pasa |
|---|---|
| La respuesta no es un JSON válido | Se repite la misma llamada hasta 2 veces. Si sigue mal, el lote queda como fallido. |
| Falta una variable | Queda como `FALTANTE` y cuenta como omisión del modelo. |
| Valor fuera del catálogo (p. ej. "Sí" con tilde) | Se guarda tal cual y cuenta como error. No se corrige en la base cruda. |
| Evidencia que no aparece en la nota | Se marca `no_encontrada` y cuenta como posible alucinación. |
| Error de la API | Queda en el registro y se reintenta en la siguiente ejecución. |

En la versión con reglas, R0 llena lo faltante o inválido con "No" o "No_Disponible", según la variable, y R1–R3 aplican las tres reglas cruzadas del manual. La descripción completa está en `reglas.py`.
