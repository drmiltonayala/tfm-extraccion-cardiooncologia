"""Lectura y validación de la respuesta de un modelo para un lote.

Distingue tres tipos de problema, porque cuentan distinto en el análisis:
- json_invalido: la respuesta no se puede leer como JSON. Es lo único que se reintenta.
- variable_faltante: el modelo no devolvió una variable del lote (omisión).
- fuera_de_catalogo: el valor no cumple el esquema (tipo o valores permitidos).
  Se guarda tal cual y se cuenta como error del modelo; no se corrige ni se reintenta.

Aparte quedan las alertas sobre la estrategia y la evidencia. No invalidan el valor,
que puede estar bien aunque la justificación falle:
- estrategia fuera de las 4 permitidas
- falta la evidencia (con cita_literal, calculo o inferencia), o sobra (con silencio)
- evidencia de más de 25 palabras
- silencio incoherente: silencio con un valor distinto de "No" o "No_Disponible"
- cálculo sin base: calculo sin una referencia temporal en la evidencia
"""
import json
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Optional

from pydantic import BaseModel, ValidationError, field_validator

ESTRATEGIAS = {'cita_literal', 'calculo', 'inferencia', 'silencio'}
ND = 'No_Disponible'


class Item(BaseModel):
    """Estructura mínima de cada variable en la respuesta."""
    valor: Any
    estrategia: Optional[str] = None
    evidencia: Optional[str] = None

    @field_validator('evidencia', mode='before')
    @classmethod
    def _evidencia(cls, v):
        return None if v in (None, '', 'null') else str(v)


# "hace 2 años", "desde 2019", fechas, edades: lo que permite un cálculo temporal
_REF_TEMPORAL = re.compile(r'\bhace\b|\bdesde\b|\bdurante\b|\d{4}|\d{1,2}/\d{1,2}|\d+\s*(años|meses|semanas|días|a\.?)\b'
                           r'|\b(año|años|meses|mes|semanas|días)\b|\bedad\b', re.I)


def extraer_json(texto):
    """Devuelve el objeto JSON de la respuesta, o lanza ValueError.
    Tolera que el modelo envuelva el JSON en un bloque ```json ... ```."""
    t = (texto or '').strip()
    t = re.sub(r'^```(?:json)?\s*|\s*```$', '', t)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find('{'), t.rfind('}')
        if i < 0 or j <= i:
            raise ValueError('no hay ningún objeto JSON en la respuesta')
        obj = json.loads(t[i:j + 1])
    if not isinstance(obj, dict):
        raise ValueError('la respuesta es JSON pero no es un objeto')
    return obj


_FECHA = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_FECHA_PARCIAL = re.compile(r'^\d{4}(-\d{2}(-\d{2})?)?$')


def _numero(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and re.fullmatch(r'-?\d+(\.\d+)?', v.strip()):
        return float(v) if '.' in v else int(v)
    return None


def validar_valor(var, valor):
    """Devuelve (valor_normalizado, problema). Solo normaliza lo que no cambia el
    significado: espacios sobrantes y números escritos como texto."""
    tipo = var['tipo']
    if isinstance(valor, str):
        valor = valor.strip()
    if valor == ND and ND in var['valores_permitidos']:
        return ND, None
    if tipo in ('binaria', 'categorica', 'ordinal'):
        if valor in var['valores_permitidos']:
            return valor, None
        return valor, f'valor "{valor}" no está entre {var["valores_permitidos"]}'
    if tipo in ('entero', 'decimal'):
        n = _numero(valor)
        if n is None:
            return valor, f'valor "{valor}" no es un número'
        if tipo == 'entero' and isinstance(n, float) and not n.is_integer():
            return n, f'valor "{valor}" debería ser entero'
        return (int(n) if tipo == 'entero' else float(n)), None
    if tipo == 'fecha':
        ok = isinstance(valor, str) and _FECHA.match(valor)
        return valor, None if ok else f'fecha "{valor}" no tiene formato AAAA-MM-DD'
    if tipo == 'fecha_parcial':
        ok = isinstance(valor, str) and _FECHA_PARCIAL.match(valor)
        return valor, None if ok else f'fecha "{valor}" no es AAAA, AAAA-MM ni AAAA-MM-DD'
    return valor, None  # texto


def _norm(s):
    s = unicodedata.normalize('NFC', s).lower()
    s = re.sub(r'[^\w%/<>=≥≤.,+-]+', ' ', s)
    return ' '.join(s.split())


def _buscar(e, n):
    if e in n:
        return 'exacta'
    return 'aproximada' if _mejor_ventana(n, e) >= 0.90 else 'no_encontrada'


def evidencia_en_nota(evidencia, nota):
    """exacta: el fragmento está en la nota (sin contar mayúsculas, espacios ni signos);
    aproximada: hay un tramo de la nota casi idéntico (similitud >= 0,90);
    fragmentos: el modelo unió varios trozos con "..." o ";" y cada trozo está en la nota;
    no_encontrada: el modelo citó algo que no está en la nota."""
    if not evidencia:
        return None
    n = _norm(nota)
    e = _norm(evidencia)
    if not e:
        return None
    r = _buscar(e, n)
    if r != 'no_encontrada':
        return r
    trozos = [_norm(t) for t in re.split(r'\.{3,}|…|;', evidencia)]
    trozos = [t for t in trozos if t]
    if len(trozos) > 1 and all(_buscar(t, n) != 'no_encontrada' for t in trozos):
        return 'fragmentos'
    return 'no_encontrada'


def _mejor_ventana(n, e):
    palabras, k = n.split(), len(e.split())
    mejor = 0.0
    for i in range(0, max(1, len(palabras) - k + 1)):
        r = SequenceMatcher(None, ' '.join(palabras[i:i + k]), e, autojunk=False).ratio()
        if r > mejor:
            mejor = r
            if mejor >= 0.97:
                break
    return mejor


def validar_lote(obj, variables, nota, con_estrategia=True):
    """Valida cada variable del lote. Devuelve una fila por variable.
    Con con_estrategia=False (corrida de control) solo se valida el valor."""
    filas = []
    for var in variables:
        nombre = var['nombre']
        f = {'variable': nombre, 'valor': None, 'valor_crudo': None, 'estrategia': None,
             'evidencia': None, 'evidencia_en_nota': None, 'problema': None, 'alertas': None}
        if nombre not in obj:
            f['problema'] = 'variable_faltante'
            filas.append(f)
            continue
        bruto = obj[nombre]
        if not isinstance(bruto, dict):  # el modelo devolvió solo el valor
            bruto = {'valor': bruto, 'estrategia': None, 'evidencia': None}
        f['valor_crudo'] = bruto.get('valor')
        alertas = []
        try:
            it = Item(**{k: bruto.get(k) for k in ('valor', 'estrategia', 'evidencia')})
            f['estrategia'], f['evidencia'] = it.estrategia, it.evidencia
        except ValidationError as e:
            f['estrategia'], f['evidencia'] = bruto.get('estrategia'), None
            alertas.append('; '.join(x['msg'] for x in e.errors()))
        f['valor'], p = validar_valor(var, bruto.get('valor'))
        if p:
            f['problema'] = 'fuera_de_catalogo: ' + p
        est, ev = f['estrategia'], f['evidencia']
        if not con_estrategia:
            f['alertas'] = None
            filas.append(f)
            continue
        if est not in ESTRATEGIAS:
            alertas.append(f'estrategia "{est}" no permitida')
        if ev and len(ev.split()) > 25:
            alertas.append('evidencia de más de 25 palabras')
        if est == 'silencio' and ev:
            alertas.append('silencio con evidencia')
        if est in ('cita_literal', 'calculo', 'inferencia') and not ev:
            alertas.append('falta la evidencia')
        if est == 'silencio' and f['valor'] not in ('No', ND):
            alertas.append('silencio incoherente')
        if est == 'calculo' and ev and not _REF_TEMPORAL.search(ev):
            alertas.append('cálculo sin referencia temporal')
        f['evidencia_en_nota'] = evidencia_en_nota(ev, nota)
        f['alertas'] = ' | '.join(alertas) or None
        filas.append(f)
    extras = sorted(set(obj) - {v['nombre'] for v in variables})
    return filas, extras
