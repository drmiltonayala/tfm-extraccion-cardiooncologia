"""Corre la extracción de las 81 variables en cada nota, con cada modelo de la configuración.

Uso (desde la carpeta tfm_benchmark):
    python run_benchmark.py --modelos simulado              # prueba sin costo
    python run_benchmark.py --modelos ollama_qwen3.5_9b --piloto
    python run_benchmark.py                                  # todos los modelos activos, 50 notas
    python run_benchmark.py --etapa 1 --piloto               # los ligeros, en las 5 notas del piloto
    python run_benchmark.py --etapa 1 --tope-usd 5           # los ligeros, 50 notas, sin pasar de 5 USD
    python run_benchmark.py --modelos ollama_qwen3.5_9b,claude_sonnet_5.5 --control
                                    # corrida de control: 10 notas, sin estrategia ni evidencia

Cada nota se procesa en 3 lotes (los mismos para todos los modelos). Cada llamada queda en
salidas/<modelo>/<nota>_L<lote>.json y en el registro JSONL. Si la corrida se interrumpe,
al volver a ejecutarla salta lo que ya terminó bien (use --forzar para repetir).
"""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from adaptadores import ADAPTADORES, ErrorAPI
from validacion import extraer_json, validar_lote

BASE = Path(__file__).resolve().parent


def ruta(p):
    p = Path(p)
    return p if p.is_absolute() else BASE / p


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def cargar_prompt(path):
    t = Path(path).read_text(encoding='utf-8')
    sistema = t.split('## Mensaje de sistema', 1)[1].split('## Mensaje de usuario', 1)[0]
    sistema = sistema.strip().rstrip('-').strip()
    usuario = t.split('## Mensaje de usuario', 1)[1].strip()
    return sistema, usuario


def catalogo(variables):
    bloques = []
    for v in variables:
        if v['tipo'] in ('binaria', 'categorica', 'ordinal'):
            vals = ', '.join(v['valores_permitidos'])
        else:
            vals = v['formato']
        bloques.append(f"**{v['nombre']}** ({v['tipo']}; valores: {vals})\n{v['definicion']}")
    return '\n\n'.join(bloques)


def registrar(path, fila):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(fila, ensure_ascii=False) + '\n')


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')  # consola de Windows
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='config/config.yaml')
    ap.add_argument('--modelos', help='ids separados por coma (por defecto, todos los activos)')
    ap.add_argument('--notas', help='ids de nota separados por coma')
    ap.add_argument('--piloto', action='store_true', help='solo las notas de corrida.notas_piloto')
    ap.add_argument('--forzar', action='store_true', help='repite aunque ya exista la salida')
    ap.add_argument('--etapa', help='etapas separadas por coma (0 locales, 1 ligeros, 2 medios, 3 altos)')
    ap.add_argument('--tope-usd', type=float,
                    help='detiene la ejecución cuando el costo estimado acumulado llega a este valor')
    ap.add_argument('--control', action='store_true',
                    help='variante de control: prompt sin estrategia ni evidencia, notas de corrida.notas_control')
    a = ap.parse_args()

    cfg = yaml.safe_load(ruta(a.config).read_text(encoding='utf-8'))
    R, C = cfg['rutas'], cfg['corrida']
    esquema = json.loads(ruta(R['esquema']).read_text(encoding='utf-8'))
    if a.control and a.piloto:
        sys.exit('Use --control o --piloto, no los dos')
    variante = 'control_sin_estrategia' if a.control else 'principal'
    prompt_path = ruta(R['prompt_control'] if a.control else R['prompt'])
    sistema, plantilla = cargar_prompt(prompt_path)
    huella = {'variante': variante, 'prompt_sha': sha(prompt_path), 'esquema_sha': sha(ruta(R['esquema'])),
              'esquema_version': esquema.get('version')}

    variables = [v for v in esquema['variables'] if v['la_extrae_el_modelo']]
    lotes = {k: [v for v in variables if v['lote'] == k] for k in sorted({v['lote'] for v in variables})}
    cat_lote = {k: catalogo(vs) for k, vs in lotes.items()}

    notas_dir = ruta(R['notas'])
    notas = {p.stem: p.read_text(encoding='utf-8') for p in sorted(notas_dir.glob('*.txt'))}
    if not notas:
        sueltas = [p for p in BASE.glob('*.txt') if p.stem.isdigit()]
        pista = (f'\nHay {len(sueltas)} archivos .txt sueltos en {BASE}: muévalos a {notas_dir}.'
                 if sueltas else '')
        sys.exit(f'No hay notas .txt en {notas_dir}{pista}')
    if a.notas:
        notas = {k: notas[k] for k in a.notas.split(',')}
    elif a.piloto or a.control:
        clave = 'notas_control' if a.control else 'notas_piloto'
        if not C.get(clave):
            sys.exit(f'Defina corrida.{clave} en la configuración')
        notas = {str(k): notas[str(k)] for k in C[clave]}

    modelos = cfg['modelos']
    if a.modelos:
        ids = a.modelos.split(',')
        faltan = set(ids) - {m['id'] for m in modelos}
        if faltan:
            sys.exit(f'Modelos que no están en la configuración: {sorted(faltan)}')
        modelos = [m for m in modelos if m['id'] in ids]
    else:
        modelos = [m for m in modelos if m.get('activo', True)]
    if a.etapa:
        etapas = {int(x) for x in a.etapa.split(',')}
        modelos = [m for m in modelos if m.get('etapa') in etapas]
    if not modelos:
        sys.exit('Ningún modelo cumple la selección')

    reg = ruta(R['registro'])
    reg.parent.mkdir(parents=True, exist_ok=True)
    total = len(modelos) * len(notas) * len(lotes)
    print(f'{len(modelos)} modelos × {len(notas)} notas × {len(lotes)} lotes = {total} llamadas')
    print(f"variante {variante} · prompt {huella['prompt_sha']} · "
          f"esquema {huella['esquema_version']} ({huella['esquema_sha']})")

    hechas = 0
    gasto = 0.0
    for m in modelos:
        llamar = ADAPTADORES[m['proveedor']]
        # la corrida de control se guarda aparte, como si fuera otro modelo: <id>__control
        out_id = m['id'] + ('__control' if a.control else '')
        out_dir = ruta(R['salidas']) / out_id
        out_dir.mkdir(parents=True, exist_ok=True)
        costo = 0.0
        for nid, nota in notas.items():
            for k, vs in lotes.items():
                hechas += 1
                destino = out_dir / f'{nid}_L{k}.json'
                if destino.exists() and not a.forzar:
                    previo = json.loads(destino.read_text(encoding='utf-8'))
                    if previo.get('estado') in ('ok', 'json_invalido_agotado'):
                        continue
                usuario = plantilla.replace('{{CATALOGO_LOTE}}', cat_lote[k]).replace('{{NOTA}}', nota)
                resultado = None
                for intento in range(1, C['reintentos_json_invalido'] + 2):
                    t0 = time.time()
                    fila = {'momento': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                            'modelo_id': out_id, 'proveedor': m['proveedor'], 'modelo': m['modelo'],
                            'nota': nid, 'lote': k, 'intento': intento, **huella}
                    try:
                        if m['proveedor'] == 'simulado':
                            r = llamar(m, sistema, usuario, C['timeout_s'], variables=vs,
                                       con_estrategia=not a.control)
                        else:
                            r = llamar(m, sistema, usuario, C['timeout_s'])
                    except ErrorAPI as e:
                        fila |= {'estado': 'error_api', 'error': str(e), 'segundos': round(time.time() - t0, 1)}
                        registrar(reg, fila)
                        print(f'  [{hechas}/{total}] {out_id} {nid} L{k}: ERROR API {str(e)[:160]}')
                        resultado = {'estado': 'error_api', 'error': str(e)}
                        break
                    seg = round(time.time() - t0, 1)
                    precio = m.get('precio') or [0, 0]
                    c = ((r['tokens_entrada'] or 0) * precio[0] + (r['tokens_salida'] or 0) * precio[1]) / 1e6
                    costo += c
                    gasto += c
                    # control de recorte: un prompt completo da 2 a 4 caracteres por token; si el
                    # modelo recibió muchos menos tokens, el servidor recortó el prompt sin avisar
                    # (pasa en Ollama cuando el prompt supera la ventana de contexto del modelo)
                    chars = len(sistema) + len(usuario)
                    recortado = bool(r['tokens_entrada']) and chars / r['tokens_entrada'] > 5
                    fila |= {'segundos': seg, 'tokens_entrada': r['tokens_entrada'],
                             'tokens_salida': r['tokens_salida'], 'fin': r['fin'],
                             'costo_usd': round(c, 5), 'parametros': r['parametros'],
                             'respuesta': r['texto'], 'caracteres_prompt': chars}
                    # razonamiento interno, solo informativo (ya va incluido en tokens_salida)
                    for k_raz in ('tokens_razonamiento', 'bloques_razonamiento', 'caracteres_razonamiento'):
                        if k_raz in r:
                            fila[k_raz] = r[k_raz]
                    if recortado:
                        msg = (f"prompt recortado: {chars} caracteres llegaron como {r['tokens_entrada']} "
                               f"tokens; el prompt no cabe en la ventana de contexto del modelo")
                        fila |= {'estado': 'contexto_recortado', 'error': msg}
                        registrar(reg, fila)
                        resultado = {'estado': 'contexto_recortado', 'error': msg, 'respuesta': r['texto']}
                        break
                    try:
                        obj = extraer_json(r['texto'])
                    except (ValueError, json.JSONDecodeError) as e:
                        fila |= {'estado': 'json_invalido', 'error': str(e)}
                        registrar(reg, fila)
                        resultado = {'estado': 'json_invalido_agotado', 'error': str(e),
                                     'respuesta': r['texto'], 'intentos': intento}
                        continue  # mismo prompt, nuevo intento
                    filas, extras = validar_lote(obj, vs, nota, con_estrategia=not a.control)
                    fila['estado'] = 'ok'
                    registrar(reg, fila)
                    resultado = {'estado': 'ok', 'intentos': intento, 'filas': filas,
                                 'variables_sobrantes': extras, 'respuesta': r['texto'],
                                 'segundos': seg, 'tokens_entrada': r['tokens_entrada'],
                                 'tokens_salida': r['tokens_salida']}
                    break
                resultado |= {'modelo_id': out_id, 'nota': nid, 'lote': k, **huella}
                destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding='utf-8')
                n_prob = sum(1 for f in resultado.get('filas', []) if f['problema'])
                if resultado['estado'] == 'contexto_recortado':
                    print(f"  [{hechas}/{total}] {out_id} {nid} L{k}: CONTEXTO RECORTADO ({resultado['error']})")
                    time.sleep(C['pausa_entre_llamadas_s'])
                    continue
                print(f"  [{hechas}/{total}] {out_id} {nid} L{k}: {resultado['estado']}"
                      f"{f' · {n_prob} con problema' if n_prob else ''}")
                time.sleep(C['pausa_entre_llamadas_s'])
                if a.tope_usd is not None and gasto >= a.tope_usd:
                    print(f"{out_id}: costo estimado de esta ejecución USD {costo:.2f}")
                    print(f'TOPE ALCANZADO: USD {gasto:.2f} de {a.tope_usd:.2f}. Lo hecho quedó guardado; '
                          f'al volver a ejecutar se continúa desde aquí.')
                    return
        print(f"{out_id}: costo estimado de esta ejecución USD {costo:.2f}")
    print(f'Costo estimado total de esta ejecución: USD {gasto:.2f}')


if __name__ == '__main__':
    main()
