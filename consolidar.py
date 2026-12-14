"""Junta las salidas de cada modelo en bases con el mismo formato que las de Milton y Fair
(una fila por paciente, una columna por variable), en versión cruda y con reglas.

Uso:  python consolidar.py            (todos los modelos que tengan salidas)

Genera en resultados/:
  <modelo>_crudo.csv           valores tal como los devolvió el modelo
                               (la corrida de control aparece como <modelo>__control)
  <modelo>_con_reglas.csv      después de aplicar reglas.py
  <modelo>_estrategias.csv     estrategia declarada por variable
  <modelo>_evidencias.csv      fragmento citado por variable
  largo_todos_los_modelos.csv  formato largo: una fila por modelo, nota y variable
  resumen_corrida.csv          por modelo: lotes fallidos, faltantes, fuera de catálogo,
                               alertas de estrategia y evidencia, evidencia no encontrada,
                               tiempo, tokens y costo
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd
import yaml

import reglas
from validacion import evidencia_en_nota

BASE = Path(__file__).resolve().parent
# marcas para lo que el modelo no entregó; en la versión cruda cuentan como error
FALTANTE, FALLO = 'FALTANTE', 'FALLO_LLAMADA'


def ruta(p):
    p = Path(p)
    return p if p.is_absolute() else BASE / p


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')  # consola de Windows
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='config/config.yaml')
    a = ap.parse_args()
    cfg = yaml.safe_load(ruta(a.config).read_text(encoding='utf-8'))
    R = cfg['rutas']
    esquema = json.loads(ruta(R['esquema']).read_text(encoding='utf-8'))
    todas = esquema['variables']
    extraidas = [v for v in todas if v['la_extrae_el_modelo']]
    orden = [v['nombre'] for v in todas]
    lotes = {v['lote'] for v in extraidas}
    # la evidencia se vuelve a verificar contra la nota, para que cualquier mejora del
    # verificador se aplique también a corridas ya hechas sin repetir las llamadas
    notas = {p.stem: p.read_text(encoding='utf-8') for p in ruta(R['notas']).glob('*.txt')}
    res_dir = ruta(R['resultados'])
    res_dir.mkdir(parents=True, exist_ok=True)

    if not ruta(R['salidas']).is_dir():
        sys.exit(f"Todavía no hay salidas en {ruta(R['salidas'])}: corra primero run_benchmark.py")
    registro = pd.read_json(ruta(R['registro']), lines=True) if ruta(R['registro']).exists() else pd.DataFrame()
    largo, resumen = [], []
    for mdir in sorted(p for p in ruta(R['salidas']).iterdir() if p.is_dir()):
        modelo = mdir.name
        por_nota = defaultdict(dict)
        for f in sorted(mdir.glob('*_L*.json')):
            d = json.loads(f.read_text(encoding='utf-8'))
            por_nota[str(d['nota'])][d['lote']] = d
        if not por_nota:
            continue
        crudo, con_reglas, estr, evid = [], [], [], []
        cont = defaultdict(int)
        for nid in sorted(por_nota):
            val, ok, fila_e, fila_v = {}, {}, {}, {}
            for k in sorted(lotes):
                d = por_nota[nid].get(k)
                vars_k = [v for v in extraidas if v['lote'] == k]
                if d is None or d['estado'] != 'ok':
                    cont['lotes_fallidos'] += 1
                    for v in vars_k:
                        val[v['nombre']], ok[v['nombre']] = FALLO, False
                    continue
                cont['intentos_extra'] += d['intentos'] - 1
                for x in d['filas']:
                    n = x['variable']
                    if nid in notas:
                        x['evidencia_en_nota'] = evidencia_en_nota(x['evidencia'], notas[nid])
                    if x['problema'] == 'variable_faltante':
                        cont['variables_faltantes'] += 1
                        val[n], ok[n] = FALTANTE, False
                    else:
                        val[n] = x['valor']
                        ok[n] = not x['problema']
                        if x['problema']:
                            cont['fuera_de_catalogo'] += 1
                    fila_e[n], fila_v[n] = x['estrategia'], x['evidencia']
                    for al in (x.get('alertas') or '').split(' | '):
                        if al:
                            cont[f"alerta_{al.split(' (')[0].replace(' ', '_')[:40]}"] += 1
                    if x['evidencia_en_nota']:
                        cont['con_evidencia'] += 1
                        cont[f"evidencia_{x['evidencia_en_nota']}"] += 1
                    largo.append({'modelo_id': modelo, 'ID_Paciente': nid, 'variable': n,
                                  'valor': val[n], 'valido': ok[n], 'estrategia': x['estrategia'],
                                  'evidencia': x['evidencia'], 'evidencia_en_nota': x['evidencia_en_nota'],
                                  'problema': x['problema'], 'alertas': x.get('alertas')})
            vr, aplicadas = reglas.aplicar(val, ok, extraidas)
            for n, rs in aplicadas.items():
                for r in rs:
                    cont[f'regla_{r}'] += 1
            crudo.append({'ID_Paciente': nid, **val})
            con_reglas.append({'ID_Paciente': nid, **vr})
            estr.append({'ID_Paciente': nid, **fila_e})
            evid.append({'ID_Paciente': nid, **fila_v})

        es_control = modelo.endswith('__control')
        tablas = [('crudo', crudo), ('con_reglas', con_reglas)]
        if not es_control:
            tablas += [('estrategias', estr), ('evidencias', evid)]
        for nombre, filas in tablas:
            pd.DataFrame(filas).reindex(columns=orden).to_csv(
                res_dir / f'{modelo}_{nombre}.csv', index=False, encoding='utf-8-sig')

        r = {'modelo_id': modelo, 'variante': 'control_sin_estrategia' if es_control else 'principal',
             'notas': len(por_nota), **cont}
        if not registro.empty:
            g = registro[(registro['modelo_id'] == modelo) & (registro['estado'] == 'ok')]
            g = g.drop_duplicates(['nota', 'lote'], keep='last')
            r |= {'segundos_promedio_por_lote': round(g['segundos'].mean(), 1) if len(g) else None,
                  'tokens_entrada': int(g['tokens_entrada'].fillna(0).sum()),
                  'tokens_salida': int(g['tokens_salida'].fillna(0).sum()),
                  'costo_usd': round(registro.loc[registro['modelo_id'] == modelo, 'costo_usd']
                                     .fillna(0).sum(), 2) if 'costo_usd' in registro else None}
        if r.get('con_evidencia'):
            r['pct_evidencia_no_encontrada'] = round(100 * r.get('evidencia_no_encontrada', 0) / r['con_evidencia'], 1)
        resumen.append(r)
        print(f"{modelo}: {len(por_nota)} notas · {dict(cont)}")

    pd.DataFrame(largo).to_csv(res_dir / 'largo_todos_los_modelos.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(resumen).to_csv(res_dir / 'resumen_corrida.csv', index=False, encoding='utf-8-sig')
    print(f'Resultados en {res_dir}')


if __name__ == '__main__':
    main()
