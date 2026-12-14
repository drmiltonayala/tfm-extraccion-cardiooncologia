"""Análisis principal frente a la base de consenso (TFM, fase 1), 2026-12-14.

Calcula, para cada modelo y frente a la referencia que se indique (la base de consenso):
  - exactitud global con IC 95 % por bootstrap con remuestreo por paciente
    (2.000 réplicas, semilla 42 en cada modelo) y exactitud con las reglas deterministas (tabla 3, apartado 5.4);
  - precisión, sensibilidad y F1 en las variables binarias, con "Si" como clase positiva (tabla 3);
  - exactitud en las celdas con y sin valor en la referencia, y en las celdas que el modelo respondió (5.3);
  - para los modelos de OpenAI, la comparación entre razonamiento bajo y por defecto con la
    prueba de McNemar exacta (tabla 5);
  - la exactitud por variable y modelo, la media de comerciales y locales por variable, los falsos
    positivos en las dos variables de tratamiento previo, los aciertos en Genero y los tipos de error
    en Edad_Inicio_Terapia (apartado 5.8);
  - McNemar exacto del modelo de mayor exactitud frente a cada uno de los otros 13, con corrección de
    Holm, también aplicada a las tres comparaciones de razonamiento (apartados 5.3 y 5.7);
  - los análisis secundarios del apartado 5.9: exactitud por tipo de variable (tabla 6), tasas de
    alucinación y de omisión, kappa de Cohen y AC1 de Gwet en las binarias, coincidencia con
    tolerancia y error absoluto medio en las numéricas, fechas a la precisión de la referencia y
    exactitud en las notas que no son de cáncer de mama (tabla 7);
  - con --registro, el JSON válido al primer intento (apartado 5.5) y el costo adicional por punto de
    exactitud frente a Claude Haiku 5.5 (apartado 5.6);
  - el análisis exploratorio de las siglas de los esquemas de tratamiento (apartado 5.9, tabla 6): qué
    siglas aparecen en el texto de las notas que citaron los modelos y el acierto de cada modelo en las
    celdas en que el grupo farmacológico solo podía deducirse de la sigla.

Uso (desde la carpeta tfm_benchmark):
    python analisis/analisis_consenso.py \
        --largo resultados/largo_todos_los_modelos.csv \
        --esquema insumos/esquema_82_variables.json \
        --referencia analisis/base_consenso_milton_fair.xlsx --salida analisis/consenso \
        --registro salidas/registro_llamadas.jsonl

Necesita reglas.py en la carpeta tfm_benchmark, además de numpy, pandas, scipy y openpyxl.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binomtest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # carpeta tfm_benchmark, para reglas.py
import reglas  # noqa: E402

ORDEN = ['claude_opus_5.5', 'openai_gpt6.3_astra', 'gemini_4_hydrogen', 'claude_sonnet_5.5',
         'claude_haiku_5.5', 'openai_gpt6.2_sol', 'openai_gpt6_luna', 'gemini_4_carbon',
         'gemini_3.5_flash_lite', 'ollama_gemma4_12b', 'ollama_gemma4_26b_a4b', 'ollama_qwen2.5_14b',
         'ollama_qwen3.5_9b', 'ollama_llama3.1_8b']
RAZONAMIENTO = {'openai_gpt6_luna': 'openai_gpt6_luna_razdef',
                'openai_gpt6.2_sol': 'openai_gpt6.2_sol_razdef',
                'openai_gpt6.3_astra': 'openai_gpt6.3_astra_razdef'}
SIN_VALOR = ['No', 'No_Disponible', 'NA']


def n(x):
    """Normalización común a todos los análisis."""
    if x is None or (isinstance(x, float) and np.isnan(x)) or (isinstance(x, str) and x == ''):
        return 'NA'
    s = str(x).strip()
    try:
        f = float(s)
        return str(int(f)) if f.is_integer() else str(round(f, 3))
    except ValueError:
        return s[:10] if s[:4].isdigit() and '-' in s else s


def base(path):
    b = pd.read_excel(path, sheet_name=0, dtype=str).set_index('ID_Paciente')
    b.index = b.index.astype(str).str.strip()
    return b


def ic95(g, col, semilla=42, replicas=2000):
    rng = np.random.default_rng(semilla)
    s = g.groupby('nota')[col].agg(['sum', 'count'])
    idx = rng.integers(0, len(s), (replicas, len(s)))
    b = s['sum'].values[idx].sum(1) / s['count'].values[idx].sum(1)
    return np.percentile(b, [2.5, 97.5]) * 100


def binarias(g, col):
    b = g[g.tipo == 'binaria']
    m = b[col].map(n)
    vp = int(((m == 'Si') & (b.ref == 'Si')).sum())
    fp = int(((m == 'Si') & (b.ref == 'No')).sum())
    fn = int(((m != 'Si') & (b.ref == 'Si')).sum())
    p = vp / (vp + fp) if vp + fp else 0
    s = vp / (vp + fn) if vp + fn else 0
    return vp, fp, fn, p, s, (2 * p * s / (p + s) if p + s else 0)


def holm(p):
    """Valores p ajustados por Holm (paso a paso descendente)."""
    p = np.asarray(p, dtype=float)
    orden = np.argsort(p)
    ajust, acumulado = np.empty(len(p)), 0.0
    for k, i in enumerate(orden):
        acumulado = max(acumulado, min(1.0, (len(p) - k) * p[i]))
        ajust[i] = acumulado
    return ajust


def kappa_ac1(a, b):
    """Kappa de Cohen y AC1 de Gwet para dos categorías (Si frente a No)."""
    a, b = np.asarray(a) == 'Si', np.asarray(b) == 'Si'
    pa = (a == b).mean()
    p1, p2 = a.mean(), b.mean()
    pe = p1 * p2 + (1 - p1) * (1 - p2)
    pi = (p1 + p2) / 2
    pe_g = 2 * pi * (1 - pi)
    return (pa - pe) / (1 - pe), (pa - pe_g) / (1 - pe_g)


def mcnemar(T, a, b):
    """Celdas que solo acierta a, celdas que solo acierta b y p de la prueba exacta."""
    x = T[T.modelo == a].set_index(['nota', 'variable']).ok
    y = T[T.modelo == b].set_index(['nota', 'variable']).ok.reindex(x.index)
    solo_a, solo_b = int((x & ~y).sum()), int((~x & y).sum())
    p = binomtest(solo_a, solo_a + solo_b, 0.5).pvalue if solo_a + solo_b else 1.0
    return solo_a, solo_b, p


ANT, TAX, PLA = 'Exposicion_Antraciclinas_Global', 'Terapia_Inhibidores_Mitosis_Taxanos', 'Terapia_Alquilantes_Platino'
HER, MET = 'Exposicion_Terapia_AntiHER2', 'Terapia_Antimetabolitos_Pirimidinas'
PRO, ICI = 'Terapia_Inhibidores_Proteasoma', 'Terapia_Inhibidores_ICI'
SIGLAS = [  # (sigla, expresión regular, variables que implica)
    ('AC / ddAC / ACdd', r'(?i)(?<![a-z])(?:dd\s?)?ac(?:\s?-?dd)?(?=$|[^a-záéíóúñ]|x\d)', [ANT]),
    ('ddAC-T / AC-T', r'(?i)(?<![a-z])(?:dd)?ac(?:dd)?-t(?![a-z])', [TAX]),
    ('THP / TPH / TH', r'(?<![A-Za-z])(?:T-?HP|T-?PH|TH)(?![A-Za-z])', [TAX, HER]),
    ('TCH / TCHP / TCPH', r'(?<![A-Za-z])(?:TCH|TCHP|TCPH)(?![A-Za-z])', [TAX, PLA, HER]),
    ('T-DM1 / TDM1 / TDM', r'(?i)(?<![a-z])t-?dm-?1?(?![a-z])', [HER]),
    ('wP', r'(?<![A-Za-z])wP(?![A-Za-z])', [TAX]),
    ('Cleopatra', r'(?i)cleopatra', [TAX, HER]),
    ('HERA', r'(?<![A-Za-z])HERA(?![A-Za-z])', [HER]),
    ('KATHERINE', r'(?i)katherine', [HER]),
    ('FOLFOX', r'(?i)folfox', [MET, PLA]),
    ('VRd / VRD', r'(?<![A-Za-z])VR[Dd](?![a-z])', [PRO]),
    ('KEYNOTE 522', r'(?i)keynote', [ICI]),
]
NOMBRE_ESCRITO = {
    ANT: r'(?i)doxorrubicin|adriamicin|epirrubicin|antraciclin|daunorrubicin',
    TAX: r'(?i)paclitaxel|docetaxel|taxol|taxano|taxotere|cabazitaxel',
    PLA: r'(?i)carbo|cisplatin|oxaliplatin|platino',
    HER: r'(?i)trastu|pertuzumab|emtansin|deruxtecan|herceptin|perjeta|kadcyla|enhertu|lapatinib|tucatinib|anti-?her',
    MET: r'(?i)5\s?-?fu|fluorouracil|capecitabin|gemcitabin|xeloda',
    PRO: r'(?i)bortezomib|carfilzomib|ixazomib|velcade',
    ICI: r'(?i)pembro|nivolumab|atezolizumab|durvalumab|ipilimumab|inmunoterapia'}
EXCLUIDAS = {('31488', TAX), ('31488', HER), ('31283', PRO)}   # TPH = trasplante; celda de referencia dudosa


def siglas_de_esquemas(L, ref, principal, out):
    """Análisis exploratorio de las siglas de los esquemas de tratamiento (apartado 5.9).

    El texto de cada nota se aproxima con la unión de las citas de evidencia que los 14 modelos marcaron
    como presentes en la nota, en las 81 variables. Una celda depende solo de la sigla cuando ningún
    nombre de fármaco del grupo aparece en ese texto.
    """
    import re
    citas = L[L.modelo_id.isin(ORDEN) & L.evidencia_en_nota.isin(['exacta', 'aproximada', 'fragmentos'])]
    texto = {nt: ' || '.join(sorted(set(g.evidencia.astype(str)))) for nt, g in citas.groupby('ID_Paciente')}
    filas = []
    for nt, t in texto.items():
        for sigla, rx, variables in SIGLAS:
            if re.search(rx, t):
                for v in variables:
                    filas.append((nt, sigla, v, ref.at[nt, v], bool(re.search(NOMBRE_ESCRITO[v], t))))
    S = pd.DataFrame(filas, columns=['nota', 'sigla', 'variable', 'consenso', 'nombre_escrito'])
    S.to_csv(out / 'siglas_por_nota.csv', index=False)
    print(f'notas con alguna sigla: {S.nota.nunique()}')
    print(S.groupby('sigla').nota.nunique().sort_values(ascending=False).to_string())
    celdas = S.groupby(['nota', 'variable']).agg(consenso=('consenso', 'first'),
                                                 escrito=('nombre_escrito', 'max')).reset_index()
    acierto = principal.set_index(['nota', 'variable', 'modelo']).ok
    for m in ORDEN:
        celdas[m] = [bool(acierto.get((nt, v, m), False)) for nt, v in zip(celdas.nota, celdas.variable)]
    solo = celdas[~celdas.escrito & ~celdas.apply(lambda r: (r.nota, r.variable) in EXCLUIDAS, axis=1)]
    tabla = solo.groupby('variable')[ORDEN].mean().T * 100
    tabla.loc['n_celdas'] = solo.groupby('variable').size()
    tabla.round(1).to_csv(out / 'siglas_acierto_solo_sigla.csv')
    print('acierto (%) en las celdas que dependen solo de la sigla:')
    print(tabla.round(0).to_string())
    con_nombre = celdas[celdas.escrito & (celdas.variable == TAX)]
    print('taxanos escritos con su nombre (%):', (con_nombre[ORDEN].mean() * 100).round(0).to_dict(),
          'n =', len(con_nombre))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--largo', required=True)
    ap.add_argument('--esquema', required=True)
    ap.add_argument('--referencia', required=True)
    ap.add_argument('--salida', default='consenso')
    ap.add_argument('--registro', help='registro_llamadas.jsonl, para el JSON válido y el costo')
    a = ap.parse_args()
    out = Path(a.salida)
    out.mkdir(parents=True, exist_ok=True)

    esquema = json.loads(Path(a.esquema).read_text(encoding='utf-8'))
    variables = [v for v in esquema['variables'] if v['la_extrae_el_modelo']]
    V = {v['nombre']: v for v in variables}
    cols = list(V)
    ref = base(a.referencia).loc[:, cols].map(n)
    notas = list(ref.index)
    modelos = ORDEN + list(RAZONAMIENTO.values())

    L = pd.read_csv(a.largo, dtype=str)
    L = L[L.modelo_id.isin(modelos)]
    filas = []
    for (mid, nid), g in L.groupby(['modelo_id', 'ID_Paciente']):
        val = dict(zip(g.variable, g.valor))
        ok = dict(zip(g.variable, g.valido == 'True'))
        for v in variables:
            val.setdefault(v['nombre'], 'FALTANTE')
            ok.setdefault(v['nombre'], False)
        for k in ('ECG_QTc_Maximo', 'Indice_Masa_Corporal'):   # las reglas comparan números
            try:
                val[k] = float(val[k])
            except (TypeError, ValueError):
                pass
        con_reglas, _ = reglas.aplicar(val, ok, variables)
        for v in cols:
            filas.append((mid, nid, v, val[v], con_reglas[v]))
    T = pd.DataFrame(filas, columns=['modelo', 'nota', 'variable', 'crudo', 'reglas'])
    completa = pd.MultiIndex.from_product([modelos, notas, cols],
                                          names=['modelo', 'nota', 'variable']).to_frame(index=False)
    T = completa.merge(T, how='left')
    T[['crudo', 'reglas']] = T[['crudo', 'reglas']].fillna('FALTANTE')   # celda sin respuesta = error
    T['ref'] = [ref.at[i, v] for i, v in zip(T.nota, T.variable)]
    T['tipo'] = T.variable.map(lambda v: V[v]['tipo'])
    T['ok'] = T.crudo.map(n) == T.ref
    T['ok_reglas'] = T.reglas.map(n) == T.ref
    T['con_valor'] = ~T.ref.isin(SIN_VALOR)

    res = []
    for m in modelos:
        g = T[T.modelo == m]
        lo, hi = ic95(g, 'ok')
        vp, fp, fn, p, s, f = binarias(g, 'crudo')
        respondidas = g[g.crudo != 'FALTANTE']
        res.append({'modelo': m, 'exactitud': g.ok.mean() * 100, 'IC95': f'{lo:.1f}-{hi:.1f}',
                    'exactitud_con_reglas': g.ok_reglas.mean() * 100, 'VP': vp, 'FP': fp, 'FN': fn,
                    'precision': p, 'sensibilidad': s, 'F1': f, 'F1_con_reglas': binarias(g, 'reglas')[5],
                    'exactitud_celdas_con_valor': g[g.con_valor].ok.mean() * 100,
                    'exactitud_celdas_sin_valor': g[~g.con_valor].ok.mean() * 100,
                    'exactitud_celdas_respondidas': respondidas.ok.mean() * 100})
    R = pd.DataFrame(res)
    R.to_csv(out / 'rendimiento_consenso.csv', index=False)
    pd.set_option('display.width', 250)
    print(R.round(3).to_string(index=False))

    # sensibilidad al razonamiento: McNemar exacto sobre el acierto por celda
    sens = []
    for bajo, defecto in RAZONAMIENTO.items():
        x = T[T.modelo == bajo].set_index(['nota', 'variable']).ok
        y = T[T.modelo == defecto].set_index(['nota', 'variable']).ok
        k = x.index.intersection(y.index)
        x, y = x[k], y[k]
        mejoran, empeoran = int((~x & y).sum()), int((x & ~y).sum())
        p = binomtest(mejoran, mejoran + empeoran, 0.5).pvalue if mejoran + empeoran else 1.0
        sens.append({'modelo': bajo, 'exactitud_bajo': x.mean() * 100, 'exactitud_defecto': y.mean() * 100,
                     'celdas_mejoran': mejoran, 'celdas_empeoran': empeoran, 'p_mcnemar': p})
    S = pd.DataFrame(sens)
    S['p_holm'] = holm(S.p_mcnemar)
    S.to_csv(out / 'sensibilidad_razonamiento_consenso.csv', index=False)
    print(S.round(4).to_string(index=False))

    # exactitud por variable y modelo (14 modelos del análisis principal)
    P = T[T.modelo.isin(ORDEN)].pivot_table(index='variable', columns='modelo', values='ok', aggfunc='mean')[ORDEN] * 100
    P.round(1).to_csv(out / 'exactitud_por_variable_consenso.csv')
    media = P.mean(axis=1)
    print(f'variables con media >= 95 %: {int((media >= 95).sum())}; con media < 90 %: {int((media < 90).sum())}')
    comerciales, locales = ORDEN[:9], ORDEN[9:]
    pd.DataFrame({'media_14': media, 'comerciales': P[comerciales].mean(axis=1), 'locales': P[locales].mean(axis=1),
                  'minimo': P.min(axis=1), 'maximo': P.max(axis=1)}).round(1).sort_values('media_14') \
        .to_csv(out / 'exactitud_por_variable_resumen_consenso.csv')

    # detalles del apartado 5.8
    principal = T[T.modelo.isin(ORDEN)]
    for v in ('Exposicion_Previa_Antraciclinas', 'Radioterapia_Torax_Mediastino_Previa'):
        g = principal[principal.variable == v]
        fp = g[(g.crudo.map(n) == 'Si') & (g.ref == 'No')].groupby('modelo').size().reindex(ORDEN, fill_value=0)
        print(f'falsos positivos en {v}:', fp.to_dict())
    print('Genero, aciertos de 50:', principal[principal.variable == 'Genero'].groupby('modelo').ok.sum()
          .reindex(ORDEN).to_dict())

    def tipo_error(r):
        if n(r.crudo) == 'No_Disponible':
            return 'No_Disponible'
        try:
            return 'un año' if abs(float(n(r.crudo)) - float(r.ref)) == 1 else 'otro'
        except ValueError:
            return 'otro'
    g = principal[(principal.variable == 'Edad_Inicio_Terapia') & ~principal.ok]
    print('Edad_Inicio_Terapia, errores por tipo:')
    print(pd.crosstab(g.modelo, g.apply(tipo_error, axis=1)).reindex(ORDEN, fill_value=0).to_string())

    # comparaciones pareadas: el modelo de mayor exactitud frente a cada uno de los demás (Holm)
    mejor = R[R.modelo.isin(ORDEN)].sort_values('exactitud').modelo.iloc[-1]
    M = pd.DataFrame([(b,) + mcnemar(T, mejor, b) for b in ORDEN if b != mejor],
                     columns=['modelo', f'solo_acierta_{mejor}', 'solo_acierta_modelo', 'p'])
    M['p_holm'] = holm(M.p)
    M.to_csv(out / 'mcnemar_mejor_frente_a_cada_modelo.csv', index=False)
    print(M.round(4).to_string(index=False))

    # análisis secundarios (apartado 5.9)
    principal = principal.assign(m=principal.crudo.map(n))
    tipo = principal.pivot_table(index='modelo', columns='tipo', values='ok', aggfunc='mean').reindex(ORDEN) * 100
    tipo.round(1).to_csv(out / 'exactitud_por_tipo_consenso.csv')
    print(tipo.round(1).to_string())

    sin_respuesta = {'No_Disponible', 'FALTANTE'}
    admiten_nd = [c for c in cols if 'No_Disponible' in (V[c].get('valores_permitidos') or [])]
    nd = principal[principal.ref == 'No_Disponible']
    con_valor_nd = principal[principal.variable.isin(admiten_nd) & (principal.ref != 'No_Disponible')]
    sec = pd.DataFrame(index=ORDEN)
    sec['alucinacion'] = nd.groupby('modelo').m.apply(lambda s: (~s.isin(sin_respuesta)).mean() * 100)
    sec['omision'] = con_valor_nd.groupby('modelo').m.apply(lambda s: (s == 'No_Disponible').mean() * 100)

    binv = principal[(principal.tipo == 'binaria') & principal.m.isin(['Si', 'No'])]
    ka = binv.groupby('modelo').apply(lambda g: pd.Series(kappa_ac1(g.m, g.ref), index=['kappa', 'AC1']))
    sec = sec.join(ka)

    def numero(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return np.nan
    numv = principal[principal.tipo.isin(['entero', 'decimal'])].copy()
    numv['r'], numv['v'] = numv.ref.map(numero), numv.m.map(numero)
    numv = numv[numv.r.notna()]
    tolerancia = np.where(numv.tipo == 'entero', 1.0, 0.05 * numv.r.abs())
    numv['exacta'] = numv.v == numv.r
    numv['con_tolerancia'] = (numv.v - numv.r).abs() <= tolerancia
    sec['numericas_exacta'] = numv.groupby('modelo').exacta.mean() * 100
    sec['numericas_con_tolerancia'] = numv.groupby('modelo').con_tolerancia.mean() * 100
    con_numero = numv[numv.v.notna()].assign(error_abs=lambda d: (d.v - d.r).abs())
    con_numero.groupby(['variable', 'modelo']).error_abs.mean().unstack()[ORDEN].round(2) \
        .to_csv(out / 'error_absoluto_medio_por_variable_consenso.csv')

    fechas = principal[principal.tipo.isin(['fecha', 'fecha_parcial']) & (principal.ref != 'No_Disponible')].copy()
    fechas['compatible'] = [m[:len(r)] == r if len(m) >= len(r) and m[:4].isdigit() else m == r
                            for m, r in zip(fechas.m, fechas.ref)]
    sec['fechas_exacta'] = fechas.groupby('modelo').ok.mean() * 100
    sec['fechas_a_la_precision_de_la_referencia'] = fechas.groupby('modelo').compatible.mean() * 100

    if 'Tipo_Cancer' in ref.columns:
        otras = ref.index[ref.Tipo_Cancer != 'Mama']
        sec['notas_de_mama'] = principal[~principal.nota.isin(otras)].groupby('modelo').ok.mean() * 100
        sec['notas_que_no_son_de_mama'] = principal[principal.nota.isin(otras)].groupby('modelo').ok.mean() * 100
    sec.round(3).to_csv(out / 'metricas_secundarias_consenso.csv')
    print(f'celdas: No_Disponible {len(nd) // len(ORDEN)}, con valor en variables que admiten No_Disponible '
          f'{len(con_valor_nd) // len(ORDEN)}, numéricas con valor {len(numv) // len(ORDEN)}, '
          f'fechas con valor {len(fechas) // len(ORDEN)}')
    print(sec.round(2).to_string())

    siglas_de_esquemas(L, ref, principal, out)

    # JSON válido al primer intento y costo (necesitan el registro de llamadas)
    if a.registro:
        reg = pd.DataFrame([json.loads(linea) for linea in
                            Path(a.registro).read_text(encoding='utf-8').splitlines() if linea.strip()])
        reg['nota'] = reg.nota.astype(str).str.strip()
        reg = reg[reg.modelo_id.isin(ORDEN) & reg.nota.isin(notas)].sort_values('momento')
        primera = {}
        for (m, nt, lt), g in reg.groupby(['modelo_id', 'nota', 'lote']):
            inicios = g.index[g.intento == 1]
            serie = g.loc[inicios[-1]:] if len(inicios) else g   # última serie de intentos del lote
            primera[(m, nt, lt)] = serie.iloc[0].estado == 'ok'
        lotes = [(nt, lt) for nt in notas for lt in (1, 2, 3)]
        json_ok = pd.Series({m: np.mean([primera.get((m, nt, lt), False) for nt, lt in lotes]) * 100
                             for m in ORDEN})
        costo = reg.groupby('modelo_id').costo_usd.sum().reindex(ORDEN)
        exact = R.set_index('modelo').exactitud
        ligero = 'claude_haiku_5.5'
        por_punto = (costo - costo[ligero]) / (exact[ORDEN] - exact[ligero])
        op = pd.DataFrame({'json_valido_primer_intento': json_ok, 'costo_usd_50_notas': costo,
                           'usd_por_punto_frente_a_haiku': por_punto.where(exact[ORDEN] > exact[ligero])})
        op.round(2).to_csv(out / 'operativas_consenso.csv')
        print(op.round(2).to_string())


if __name__ == '__main__':
    main()
