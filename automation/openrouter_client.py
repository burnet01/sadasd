import json
import os
import re
import urllib.error
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
API_URL = 'https://openrouter.ai/api/v1/chat/completions'
DEFAULT_MODEL = 'google/gemini-2.0-flash-001'

class OpenRouterError(Exception):
    pass

def _api_key():
    key = (os.environ.get('LUNA_OPENROUTER_API_KEY') or '').strip()
    if not key:
        raise OpenRouterError('OpenRouter API key is missing. Add it in Token Gen captcha settings.')
    return key

def _model():
    return (os.environ.get('LUNA_OPENROUTER_MODEL') or DEFAULT_MODEL).strip() or DEFAULT_MODEL

def answer_accessibility_question(prompt, options=None):
    '''
    Ask OpenRouter to pick the best hCaptcha accessibility answer.
    Returns stripped answer text to click or type.
    '''

    prompt = str(prompt or '').strip()
    if not prompt:
        raise OpenRouterError('Empty hCaptcha question.')
    option_lines = ''
    if options:
        cleaned = [str(o).strip() for o in options if str(o).strip()]
        if cleaned:
            option_lines = 'Options (pick exactly one):\n' + '\n'.join((f'- {item}' for item in cleaned))
    user_content = f'You are solving an hCaptcha accessibility (text) challenge.\nReply with ONLY the exact answer text to select — no quotes, no explanation.\nIf options are listed, your reply must match one option exactly.\n\nQuestion:\n{prompt}\n'
    if option_lines:
        user_content += f'\n{option_lines}\n'
    body = {'model': _model(), 'temperature': 0.1, 'messages': [{'role': 'system', 'content': 'Answer captcha accessibility questions concisely. Output only the chosen answer string.'}, {'role': 'user', 'content': user_content}]}
    request = urllib.request.Request(API_URL, data=json.dumps(body).encode('utf-8'), method='POST', headers={'Authorization': f'Bearer {_api_key()}', 'Content-Type': 'application/json', 'HTTP-Referer': 'https://luna-token-gen.local', 'X-Title': 'LUNA Token Gen'})
    try:
        with secure_urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode('utf-8', errors='replace'))
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace').strip()
        raise OpenRouterError(f'OpenRouter HTTP {error.code}: {detail or error.reason}') from error
    except urllib.error.URLError as error:
        raise OpenRouterError(f'Could not reach OpenRouter: {error.reason}') from error
    try:
        content = payload['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError) as error:
        raise OpenRouterError(f'Unexpected OpenRouter response: {payload}') from error
    answer = str(content or '').strip()
    answer = re.sub('^[\\"\']|[\\"\']$', '', answer)
    answer = answer.split('\n', 1)[0].strip()
    if not answer:
        raise OpenRouterError('OpenRouter returned an empty answer.')
    return answer

