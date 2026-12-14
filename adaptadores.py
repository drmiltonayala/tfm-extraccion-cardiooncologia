"""Un adaptador por proveedor. Todos reciben el mismo mensaje de sistema y de usuario
y devuelven el texto de la respuesta más el uso de tokens.

tokens_salida incluye siempre el razonamiento interno (así se cobra). Desde el 2026-12-13,
cada adaptador devuelve además lo que la API informa del razonamiento, solo para registrarlo:
- Google: tokens_razonamiento = usageMetadata.thoughtsTokenCount
- OpenAI: tokens_razonamiento = usage.output_tokens_details.reasoning_tokens
- Anthropic: la API no separa esos tokens; se registran el número de bloques de razonamiento
  (thinking / redacted_thinking) y los caracteres del texto de razonamiento devuelto.
- Ollama: el razonamiento está apagado (think: false).

Se usan llamadas HTTP directas (requests) en vez de los SDK de cada proveedor, para que
el código no dependa de la versión de cada SDK. Las claves se leen de variables de
entorno; nunca se escriben en el código ni en la configuración.
"""
import json
import os
import random
import time

import requests


class ErrorAPI(Exception):
    """La API respondió con error o no respondió."""


def _post(url, headers, cuerpo, timeout):
    try:
        r = requests.post(url, headers=headers, json=cuerpo, timeout=timeout)
    except requests.RequestException as e:
        raise ErrorAPI(f'sin respuesta: {e}') from e
    if r.status_code >= 400:
        raise ErrorAPI(f'HTTP {r.status_code}: {r.text[:800]}')
    return r.json()


def _clave(nombre):
    v = os.environ.get(nombre)
    if not v:
        raise ErrorAPI(f'falta la variable de entorno {nombre}')
    return v


def _fusionar(base, extra):
    """Une los parámetros extra de la configuración al cuerpo de la petición."""
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _fusionar(base[k], v)
        else:
            base[k] = v
    return base


def llamar_ollama(m, sistema, usuario, timeout):
    url = os.environ.get('OLLAMA_HOST', 'http://localhost:11434').rstrip('/') + '/api/chat'
    opciones = {'num_ctx': 16384, 'seed': 42, 'num_predict': 8000}
    if m.get('temperatura') is not None:
        opciones['temperature'] = m['temperatura']
    cuerpo = {'model': m['modelo'], 'stream': False, 'format': 'json', 'keep_alive': '15m',
              'messages': [{'role': 'system', 'content': sistema},
                           {'role': 'user', 'content': usuario}],
              'options': opciones}
    cuerpo = _fusionar(cuerpo, m.get('parametros_extra'))
    d = _post(url, {}, cuerpo, timeout)
    return {'texto': d.get('message', {}).get('content', ''),
            'tokens_entrada': d.get('prompt_eval_count'),
            'tokens_salida': d.get('eval_count'),
            'fin': d.get('done_reason'), 'parametros': cuerpo['options'] | {
                k: v for k, v in cuerpo.items() if k not in ('messages', 'options')}}


def llamar_anthropic(m, sistema, usuario, timeout):
    cuerpo = {'model': m['modelo'], 'max_tokens': 16000, 'system': sistema,
              'messages': [{'role': 'user', 'content': usuario}]}
    if m.get('temperatura') is not None:
        cuerpo['temperature'] = m['temperatura']
    cuerpo = _fusionar(cuerpo, m.get('parametros_extra'))
    d = _post('https://api.anthropic.com/v1/messages',
              {'x-api-key': _clave('ANTHROPIC_API_KEY'), 'anthropic-version': '2023-06-01',
               'content-type': 'application/json'}, cuerpo, timeout)
    texto = ''.join(b.get('text', '') for b in d.get('content', []) if b.get('type') == 'text')
    pens = [b for b in d.get('content', []) if b.get('type') in ('thinking', 'redacted_thinking')]
    u = d.get('usage', {})
    return {'texto': texto, 'tokens_entrada': u.get('input_tokens'),
            'tokens_salida': u.get('output_tokens'), 'fin': d.get('stop_reason'),
            'tokens_razonamiento': None, 'bloques_razonamiento': len(pens),
            'caracteres_razonamiento': sum(len(b.get('thinking', '') or '') for b in pens),
            'parametros': {k: v for k, v in cuerpo.items() if k not in ('system', 'messages')}}


def llamar_google(m, sistema, usuario, timeout):
    gen = {'responseMimeType': 'application/json', 'maxOutputTokens': 16000}
    if m.get('temperatura') is not None:
        gen['temperature'] = m['temperatura']
    cuerpo = {'systemInstruction': {'parts': [{'text': sistema}]},
              'contents': [{'role': 'user', 'parts': [{'text': usuario}]}],
              'generationConfig': gen}
    # los parámetros extra van dentro de generationConfig (p. ej. thinkingConfig)
    _fusionar(cuerpo['generationConfig'], m.get('parametros_extra'))
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{m['modelo']}:generateContent"
    d = _post(url, {'x-goog-api-key': _clave('GEMINI_API_KEY')}, cuerpo, timeout)
    cand = (d.get('candidates') or [{}])[0]
    texto = ''.join(p.get('text', '') for p in cand.get('content', {}).get('parts', [])
                    if not p.get('thought'))
    u = d.get('usageMetadata', {})
    salida = (u.get('candidatesTokenCount') or 0) + (u.get('thoughtsTokenCount') or 0)
    return {'texto': texto, 'tokens_entrada': u.get('promptTokenCount'),
            'tokens_salida': salida, 'fin': cand.get('finishReason'),
            'tokens_razonamiento': u.get('thoughtsTokenCount') or 0,
            'parametros': cuerpo['generationConfig']}


def llamar_openai(m, sistema, usuario, timeout):
    cuerpo = {'model': m['modelo'], 'instructions': sistema, 'input': usuario,
              'max_output_tokens': 16000, 'text': {'format': {'type': 'json_object'}},
              'store': False}
    if m.get('temperatura') is not None:
        cuerpo['temperature'] = m['temperatura']
    cuerpo = _fusionar(cuerpo, m.get('parametros_extra'))
    d = _post('https://api.openai.com/v1/responses',
              {'Authorization': f"Bearer {_clave('OPENAI_API_KEY')}"}, cuerpo, timeout)
    texto = ''.join(c.get('text', '') for item in d.get('output', []) if item.get('type') == 'message'
                    for c in item.get('content', []) if c.get('type') == 'output_text')
    u = d.get('usage', {})
    return {'texto': texto, 'tokens_entrada': u.get('input_tokens'),
            'tokens_salida': u.get('output_tokens'), 'fin': d.get('status'),
            'tokens_razonamiento': (u.get('output_tokens_details') or {}).get('reasoning_tokens'),
            'parametros': {k: v for k, v in cuerpo.items() if k not in ('instructions', 'input')}}


def llamar_simulado(m, sistema, usuario, timeout, variables=None, con_estrategia=True):
    """Responde sin llamar a ninguna API, para probar el flujo completo sin costo.
    Marca todo como silencio, y de vez en cuando devuelve un JSON roto para probar
    los reintentos."""
    time.sleep(0.01)
    if random.random() < 0.05:
        return {'texto': '{"esto no es": JSON válido', 'tokens_entrada': 0, 'tokens_salida': 0,
                'fin': 'simulado', 'parametros': {}}
    resp = {}
    for v in variables or []:
        val = 'No' if 'No' in v['valores_permitidos'] else 'No_Disponible'
        resp[v['nombre']] = ({'valor': val, 'estrategia': 'silencio', 'evidencia': None}
                             if con_estrategia else {'valor': val})
    return {'texto': json.dumps(resp, ensure_ascii=False), 'tokens_entrada': 0,
            'tokens_salida': 0, 'fin': 'simulado', 'parametros': {}}


ADAPTADORES = {'ollama': llamar_ollama, 'anthropic': llamar_anthropic, 'google': llamar_google,
               'openai': llamar_openai, 'simulado': llamar_simulado}
