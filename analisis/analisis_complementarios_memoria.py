"""Análisis complementarios de la memoria del TFM (fase 1), 2026-12-14.

Reproduce, frente a la base de consenso, las cifras de la memoria que no salen de analisis_consenso.py:
  - Tabla 2: distribución de las celdas de la referencia por tipo de variable (apartado 5.1).
  - Concordancia entre anotadores: acuerdo, kappa de Cohen y AC1 de Gwet (apartado 5.2).
  - Línea base sin extracción y exactitud en las celdas con y sin valor (apartado 5.3).
  - Tabla 4: tiempo por nota, mediana y rango intercuartílico (apartado 5.6).
  - Figura 1 y exactitud por variable y modelo (apartado 5.8).

La referencia es la base de consenso, que se pasa con --referencia; las bases de los dos
anotadores se usan solo para la concordancia entre ellos.

Uso (desde la carpeta tfm_benchmark):
    python analisis/analisis_complementarios_memoria.py \
        --registro salidas/registro_llamadas.jsonl \
        --largo resultados/largo_todos_los_modelos.csv \
        --esquema insumos/esquema_82_variables.json \
        --anotador1 bases/milton.xlsx --anotador2 bases/fair.xlsx \
        --referencia analisis/base_consenso_milton_fair.xlsx --salida analisis_memoria

Necesita, además de requirements.txt, numpy y matplotlib.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import colors as mcolors

# Los 14 modelos del benchmark principal, en el orden de la tabla 3 (9 comerciales y 5 locales)
ORDEN = ['claude_opus_5.5', 'openai_gpt6.3_astra', 'gemini_4_hydrogen', 'claude_sonnet_5.5',
         'claude_haiku_5.5', 'openai_gpt6.2_sol', 'openai_gpt6_luna', 'gemini_4_carbon',
         'gemini_3.5_flash_lite', 'ollama_gemma4_12b', 'ollama_gemma4_26b_a4b', 'ollama_qwen2.5_14b',
         'ollama_qwen3.5_9b', 'ollama_llama3.1_8b']
COMERCIALES, LOCALES = ORDEN[:9], ORDEN[9:]
ETIQUETAS = ['Opus 5.5', 'gpt-6.3-astra', 'Hydrogen', 'Sonnet 5.5', 'Haiku 5.5', 'gpt-6.2-sol',
             'gpt-6-luna', 'Carbon', 'Flash-Lite', 'gemma4:12b', 'gemma4:26b', 'qwen2.5:14b',
             'qwen3.5:9b', 'llama3.1:8b']
NOMBRES = {'Edad_Inicio_Terapia': 'Edad al inicio de la terapia',
           'Fecha_Diagnostico_Cancer': 'Fecha de diagnóstico del cáncer',
           'Exposicion_Previa_Antraciclinas': 'Exposición previa a antraciclinas',
           'Fecha_Inicio_Terapia': 'Fecha de inicio de la terapia',
           'Terapia_Inhibidores_Mitosis_Taxanos': 'Taxanos',
           'Antraciclinas_Antes_De_HER2': 'Antraciclinas antes de anti-HER2',
           'Estadio_Cancer': 'Estadio del cáncer',
           'Radioterapia_Torax_Mediastino_Previa': 'Radioterapia torácica previa',
           'Terapia_Antimetabolitos_Pirimidinas': 'Antimetabolitos (pirimidinas)',
           'Terapia_Alquilantes_Platino': 'Alquilantes (platino)',
           'Fecha_Eco_Basal': 'Fecha del ecocardiograma basal',
           'Troponina_Elevada': 'Troponina elevada'}
SIN_VALOR = ['No', 'No_Disponible', 'NA']


def n(x):
    """Normalización común a todos los análisis: celda vacía = 'NA'; números sin ceros
    sobrantes; fechas recortadas a AAAA-MM-DD."""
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


def kappa_ac1(a, b):
    """Acuerdo observado, kappa de Cohen y AC1 de Gwet para dos evaluadores."""
    a, b = np.asarray(a), np.asarray(b)
    cats = sorted(set(a) | set(b))
    po = (a == b).mean()
    pa = {k: (a == k).mean() for k in cats}
    pb = {k: (b == k).mean() for k in cats}
    pe = sum(pa[k] * pb[k] for k in cats)
    kappa = (po - pe) / (1 - pe) if pe < 1 else float('nan')
    q = len(cats)
    pi = {k: (pa[k] + pb[k]) / 2 for k in cats}
    pe_g = sum(pi[k] * (1 - pi[k]) for k in cats) / (q - 1) if q > 1 else float('nan')
    ac1 = (po - pe_g) / (1 - pe_g)
    return po, kappa, ac1, q


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--registro', required=True)
    ap.add_argument('--largo', required=True)
    ap.add_argument('--esquema', required=True)
    ap.add_argument('--anotador1', required=True)
    ap.add_argument('--anotador2', required=True)
    ap.add_argument('--referencia', required=True, help='base de consenso')
    ap.add_argument('--salida', default='analisis_memoria')
    a = ap.parse_args()
    out = Path(a.salida)
    out.mkdir(parents=True, exist_ok=True)

    esquema = json.loads(Path(a.esquema).read_text(encoding='utf-8'))
    variables = [v for v in esquema['variables'] if v['la_extrae_el_modelo']]
    V = {v['nombre']: v for v in variables}
    cols = list(V)
    bins = [c for c in cols if V[c]['tipo'] == 'binaria']

    A1, A2 = base(a.anotador1), base(a.anotador2)
    ref = base(a.referencia)
    R = ref.loc[:, cols].map(n)
    notas = list(R.index)

    # --- Concordancia entre anotadores (apartado 5.2) ---
    X1 = A1.loc[notas, cols].map(n)
    X2 = A2.loc[notas, cols].map(n)
    iguales = X1 == X2
    po_b, k_b, ac1_b, _ = kappa_ac1(X1[bins].values.ravel(), X2[bins].values.ravel())
    conc = pd.DataFrame([{'celdas': iguales.size, 'coincidentes': int(iguales.values.sum()),
                          'acuerdo_%': round(iguales.values.mean() * 100, 2),
                          'kappa_binarias': round(k_b, 4), 'AC1_binarias': round(ac1_b, 4),
                          'acuerdo_binarias_%': round(po_b * 100, 2)}])
    conc.to_csv(out / 'concordancia_anotadores.csv', index=False)
    discrepancias = [(i, c) for i in notas for c in cols if X1.at[i, c] != X2.at[i, c]]
    print(conc.to_string(index=False))
    print(f'celdas discrepantes (nota, variable): {discrepancias}')

    # --- Descripción de la referencia (tabla 2) ---
    vals = R.values.ravel()
    tipos = np.tile([V[c]['tipo'] for c in cols], len(R))
    clase = np.where(vals == 'No', 'No', np.where(vals == 'No_Disponible', 'No_Disponible',
                     np.where(vals == 'NA', 'vacia', 'con_valor')))
    tabla2 = pd.crosstab(pd.Series(tipos, name='tipo'), pd.Series(clase, name='clase'), margins=True)
    tabla2.to_csv(out / 'descripcion_referencia.csv')
    con_valor_por_nota = (~R.isin(SIN_VALOR)).sum(axis=1)
    print(tabla2.to_string())
    print(f"positivas en binarias: {int((R[bins] == 'Si').values.sum())} de {R[bins].size}")
    print(f'variables con valor por nota: mediana {con_valor_por_nota.median()}, '
          f'rango {con_valor_por_nota.min()}-{con_valor_por_nota.max()}')

    # --- Tabla celda a celda de los 14 modelos frente a la referencia (salida cruda) ---
    L = pd.read_csv(a.largo, dtype=str)
    L = L[L.modelo_id.isin(ORDEN)]
    grilla = pd.MultiIndex.from_product([ORDEN, notas, cols],
                                        names=['modelo_id', 'ID_Paciente', 'variable']).to_frame(index=False)
    T = grilla.merge(L[['modelo_id', 'ID_Paciente', 'variable', 'valor']], how='left')
    T['valor'] = T.valor.fillna('FALTANTE')          # celda sin respuesta = error
    T['ref'] = [R.at[i, v] for i, v in zip(T.ID_Paciente, T.variable)]
    T['ok'] = T.valor.map(n) == T.ref
    print('exactitud global (%):', (T.groupby('modelo_id').ok.mean() * 100).round(2).reindex(ORDEN).to_dict())

    # --- Línea base sin extracción y exactitud con y sin valor (apartado 5.3) ---
    aciertos_base = 0
    for c in cols:
        if V[c]['tipo'] == 'binaria':
            suposicion = 'No'
        else:
            suposicion = max(['No', 'No_Disponible'], key=lambda g: (R[c] == g).sum())
        aciertos_base += int((R[c] == suposicion).sum())
    T['con_valor'] = ~T.ref.isin(SIN_VALOR)
    cv = pd.DataFrame({
        'exactitud_con_valor_%': (T[T.con_valor].groupby('modelo_id').ok.mean() * 100).round(1),
        'exactitud_sin_valor_%': (T[~T.con_valor].groupby('modelo_id').ok.mean() * 100).round(1)}).reindex(ORDEN)
    cv.to_csv(out / 'exactitud_con_y_sin_valor.csv')
    print(f'línea base sin extracción: {aciertos_base} de {R.size} ({aciertos_base / R.size * 100:.1f} %)')
    print(cv.to_string())

    # --- Tiempo por nota (tabla 4) ---
    reg = pd.read_json(a.registro, lines=True, dtype={'nota': str})
    okd = (reg[reg.estado == 'ok'].sort_values('momento')
           .groupby(['modelo_id', 'nota', 'lote']).tail(1))          # último intento válido de cada lote
    por_nota = okd.groupby(['modelo_id', 'nota'])['segundos'].sum().reset_index()
    tiempo = (por_nota.groupby('modelo_id')['segundos']
              .agg(n='count', mediana='median', q1=lambda s: s.quantile(.25), q3=lambda s: s.quantile(.75))
              .round(1).reindex(ORDEN))
    tiempo.to_csv(out / 'latencia_por_nota.csv')
    print(tiempo.to_string())

    # --- Exactitud por variable y figura 1 (apartado 5.8) ---
    P = T.pivot_table(index='variable', columns='modelo_id', values='ok', aggfunc='mean')[ORDEN] * 100
    S = pd.DataFrame({'tipo': [V[v]['tipo'] for v in P.index], 'comerciales': P[COMERCIALES].mean(axis=1),
                      'locales': P[LOCALES].mean(axis=1), 'todos': P.mean(axis=1)}, index=P.index)
    S = S.round(1).sort_values('todos')
    P.round(1).to_csv(out / 'exactitud_por_variable_y_modelo.csv')
    S.to_csv(out / 'resumen_por_variable.csv')
    sin_carbon = [m for m in COMERCIALES if m != 'gemini_4_carbon']
    print(f"variables con media >= 95 %: {int((P.mean(axis=1) >= 95).sum())} de {len(P)}; "
          f"con media < 90 %: {int((P.mean(axis=1) < 90).sum())}; "
          f"100 % en los 8 comerciales sin Carbon: {int((P[sin_carbon].min(axis=1) == 100).sum())}")

    peores = S.index[:12].tolist()
    Z = P.loc[peores, ORDEN].values
    plt.rcParams.update({'font.size': 9, 'axes.labelsize': 9, 'xtick.labelsize': 7,
                         'ytick.labelsize': 7, 'savefig.dpi': 400, 'savefig.bbox': 'tight'})
    # Methods:
    # 1. Para cada uno de los 14 modelos se comparó su salida cruda con la referencia, celda a celda, tras la normalización común (función n).
    # 2. Una celda sin respuesta del modelo (lotes fallidos de Gemini 4 Carbon) cuenta como error.
    # 3. La exactitud por variable es el porcentaje de las 50 notas en que el valor coincide con la referencia.
    # 4. Se muestran las 12 variables con menor exactitud media en los 14 modelos, ordenadas de menor a mayor.
    # 5. El color agrupa la exactitud en tres bandas (menos de 70 %, 70-89 % y 90 % o más), con luminosidad
    #    creciente para que se distingan con deficiencia de visión del color y en grises; el número de cada
    #    celda da el valor exacto.
    # 6. Los modelos se ordenan como en la tabla 3; la línea vertical separa los 9 comerciales de los 5 locales.
    bandas = mcolors.ListedColormap(['#b2182b', '#f4a261', '#c7e9c0'])   # rojo oscuro, naranja, verde claro
    cortes = mcolors.BoundaryNorm([0, 70, 90, 100.01], bandas.N)
    fig, ax = plt.subplots(figsize=(5.0, 3.9))
    im = ax.imshow(Z, cmap=bandas, norm=cortes, aspect='auto')
    for i in range(Z.shape[0]):
        for j in range(Z.shape[1]):
            v = Z[i, j]
            ax.text(j, i, f'{v:.0f}', ha='center', va='center', fontsize=7,
                    color='white' if v < 70 else 'black')
    ax.set_xticks(range(len(ETIQUETAS)))
    ax.set_xticklabels(ETIQUETAS, rotation=55, ha='right', rotation_mode='anchor')
    ax.set_yticks(range(len(peores)))
    ax.set_yticklabels([NOMBRES.get(v, v) for v in peores])
    ax.axvline(8.5, color='white', lw=2.5)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.text(4, -0.75, 'Comerciales', ha='center', va='bottom', fontsize=8)
    ax.text(11, -0.75, 'Locales', ha='center', va='bottom', fontsize=8)
    cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02, ticks=[35, 80, 95])
    cb.ax.set_yticklabels(['< 70', '70–89', '≥ 90'])
    cb.set_label('Exactitud (%)')
    cb.outline.set_visible(False)
    cb.ax.tick_params(length=0)
    fig.savefig(out / 'figura1_exactitud_por_variable.png')
    plt.close(fig)
    print(f'Resultados en {out}')


if __name__ == '__main__':
    main()
