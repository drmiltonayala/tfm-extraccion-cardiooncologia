"""Reglas deterministas que se aplican DESPUÉS de la extracción, para obtener la versión
"con reglas" de cada base. La versión cruda no se modifica: las dos se evalúan por separado.

Todas salen del Manual de Reglas de Extracción y se comprobaron contra la base de Milton
(coinciden en todos los casos donde aplican). Versión 1, pendiente de revisión.

R0  Omisión y ausencia: si la variable falta, la llamada falló o el valor está fuera del
    catálogo, se registra "No" cuando la variable lo admite (omisión clínica) y si no,
    "No_Disponible" (ausencia absoluta).
R1  QTc_Prolongado_Mayor_480ms: si ECG_QTc_Maximo es un número, "Si" si es >= 480 y "No" si
    es menor (prioridad 1 del manual).
R2  Obesidad_Presente: "Si" si Indice_Masa_Corporal es un número >= 30. Con IMC < 30 no se
    toca, porque el diagnóstico escrito también cuenta.
R3  Antraciclinas_Antes_De_HER2: "No" si Exposicion_Antraciclinas_Global es "No";
    "Secuencial" si hubo antraciclinas y Exposicion_Terapia_AntiHER2 es "No".

R1 a R3 solo usan como punto de partida valores que el modelo entregó de forma válida, nunca
un valor que puso R0, para que un relleno no termine pisando un valor correcto.
"""
ND = 'No_Disponible'


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def aplicar(valores, validos, variables):
    """valores: {variable: valor crudo}; validos: {variable: bool, el valor cumple el esquema}.
    Devuelve (valores con reglas, {variable: [reglas aplicadas]})."""
    out = dict(valores)
    aplicadas = {}

    def poner(var, val, regla):
        if out.get(var) != val:
            out[var] = val
            aplicadas.setdefault(var, []).append(regla)

    for v in variables:
        n = v['nombre']
        if not validos.get(n, False):
            poner(n, 'No' if 'No' in v['valores_permitidos'] else ND, 'R0')

    def fuente(var):
        return valores.get(var) if validos.get(var, False) else None

    q = _num(fuente('ECG_QTc_Maximo'))
    if q is not None:
        poner('QTc_Prolongado_Mayor_480ms', 'Si' if q >= 480 else 'No', 'R1')

    imc = _num(fuente('Indice_Masa_Corporal'))
    if imc is not None and imc >= 30:
        poner('Obesidad_Presente', 'Si', 'R2')

    antra, her2 = fuente('Exposicion_Antraciclinas_Global'), fuente('Exposicion_Terapia_AntiHER2')
    if antra == 'No':
        poner('Antraciclinas_Antes_De_HER2', 'No', 'R3')
    elif antra == 'Si' and her2 == 'No':
        poner('Antraciclinas_Antes_De_HER2', 'Secuencial', 'R3')

    return out, aplicadas
