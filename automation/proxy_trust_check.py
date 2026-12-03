'''HTTP proxy quality / trust checks for Discord registration (no browser).'''

from __future__ import annotations
import json
import os
import re
from typing import Any
from browser_stealth import external_api_headers
from proxy_config import (normalize_proxy, parse_proxy_lines, proxy_log_label, proxy_url_from_normalized)

def _curl_requests_module():
    try:
        from curl_cffi import requests as curl_requests
    except ImportError:
        try:
            import curl_cffi.requests as curl_requests
        except ImportError:
            return
    return curl_requests

def _urllib_get(url: 'str', *, headers: 'dict[str, str]', timeout: 'float', normalized_proxy: 'dict[str, Any] | None') -> 'tuple[int, str]':
    import urllib.error
    import urllib.request
    from urllib.parse import quote
    from luna_proxy_auth import _socks5_urllib_open
    from ssl_bundle import build_https_opener, secure_urlopen
    request = urllib.request.Request(url, headers=headers)
    def read_response(response) -> 'tuple[int, str]':
        status = int(getattr(response, 'status', None) or response.getcode() or 200)
        body = response.read()
        if isinstance(body, bytes):
            text = body.decode('utf-8', errors='replace')
            return status, text
        text = str(body)
        return status, text

    if normalized_proxy:
        ptype = str(normalized_proxy.get('type') or 'http').lower()
        if ptype == 'socks5':
            try:
                with _socks5_urllib_open(normalized_proxy, url, timeout=timeout, headers=headers) as response:
                    return read_response(response)
            except urllib.error.HTTPError as error:
                detail = error.read().decode('utf-8', errors='replace')
                return int(error.code), detail
        server = str(normalized_proxy.get('server') or '')
        user = str(normalized_proxy.get('username') or '')
        pwd = str(normalized_proxy.get('password') or '')
        host_port = server
        if '://' in host_port:
            _, host_port = host_port.split('://', 1)
        proxy_url = f'http://{quote(user, safe='')}:{quote(pwd, safe='')}@{host_port}'
        opener = build_https_opener(urllib.request.ProxyHandler({'http': proxy_url, 'https': proxy_url}))
        try:
            with opener.open(request, timeout=timeout) as response:
                return read_response(response)
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', errors='replace')
            return int(error.code), detail
    try:
        with secure_urlopen(request, timeout=timeout) as response:
            return read_response(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        return int(error.code), detail

def _http_get(url: 'str', *, proxy_url: 'str | None'=None, normalized_proxy: 'dict[str, Any] | None'=None, timeout: 'int'=35) -> 'tuple[int, str]':
    headers = external_api_headers(accept='application/json, text/html, */*')
    curl_requests = _curl_requests_module()
    if curl_requests is not None:
        kwargs = {'impersonate': 'chrome131', 'timeout': timeout, 'headers': headers}
        if proxy_url:
            kwargs['proxies'] = {'http': proxy_url, 'https': proxy_url}
        try:
            response = curl_requests.get(url, **kwargs)
            return response.status_code, response.text
        except Exception:
            if not proxy_url:
                raise
    return _urllib_get(url, headers=headers, timeout=float(timeout), normalized_proxy=normalized_proxy)

def _detect_exit_ip(proxy_url: 'str', normalized_proxy: 'dict[str, Any]') -> 'dict[str, Any]':
    endpoints = ('https://api.ipify.org?format=json', 'https://api64.ipify.org?format=json', 'http://ip-api.com/json/?fields=query')
    last_error = ''
    for url in endpoints:
        try:
            status, body = _http_get(url, proxy_url=proxy_url, normalized_proxy=normalized_proxy, timeout=40)
            if status != 200:
                last_error = f'HTTP {status} from {url}'
                continue
        except Exception as error:
            last_error = str(error)
            continue
        try:
            payload = json.loads(body)
        except Exception as error:
            last_error = f'Unparseable response from {url}: {error}'
            continue
        ip = str(payload.get('ip') or payload.get('query') or '').strip()
        if ip:
            return {'ok': True, 'ip': ip, 'source': url}
        last_error = f'No IP in response from {url}'
    return {'ok': False, 'error': last_error or 'Could not resolve exit IP through proxy.'}

def _lookup_ip_api(ip: 'str') -> 'dict[str, Any]':
    fields = 'status,message,country,countryCode,isp,org,proxy,hosting,mobile,query'
    url = f'http://ip-api.com/json/{ip}?fields={fields}'
    try:
        status, body = _http_get(url, proxy_url=None, timeout=20)
        if status != 200:
            return {'ok': False, 'error': f'ip-api.com HTTP {status}'}
        data = json.loads(body)
        if data.get('status') != 'success':
            return {'ok': False, 'error': data.get('message') or 'ip-api lookup failed'}
        return {'ok': True, 'country': data.get('countryCode'), 'isp': data.get('isp'), 'org': data.get('org'), 'proxy': bool(data.get('proxy')), 'hosting': bool(data.get('hosting')), 'mobile': bool(data.get('mobile')), 'url': f'http://ip-api.com/json/{ip}'}
    except Exception as error:
        return {'ok': False, 'error': str(error)}

def _lookup_proxycheck(ip: 'str') -> 'dict[str, Any]':
    url = f'https://proxycheck.io/v2/{ip}?vpn=1&asn=1&risk=1&port=1&seen=1&days=7'
    try:
        status, body = _http_get(url, proxy_url=None, timeout=25)
        if status != 200:
            return {'ok': False, 'error': f'proxycheck.io HTTP {status}'}
        payload = json.loads(body)
        if payload.get('status') != 'ok':
            return {'ok': False, 'error': str(payload.get('message') or 'proxycheck lookup failed')}
        block = payload.get(ip) if isinstance(payload.get(ip), dict) else {}
        risk = block.get('risk')
        try:
            risk_num = int(float(risk))
        except (TypeError, ValueError):
            risk_num = None
    except Exception as error:
        return {'ok': False, 'error': str(error)}
    return {'ok': True, 'proxy': str(block.get('proxy') or '').lower() == 'yes', 'type': block.get('type'), 'provider': block.get('provider'), 'risk': risk_num, 'url': f'https://proxycheck.io/v2/{ip}'}

def _lookup_scamalytics_api(ip: 'str') -> 'dict[str, Any]':
    user = (os.environ.get('LUNA_SCAMALYTICS_USER') or '').strip()
    key = (os.environ.get('LUNA_SCAMALYTICS_KEY') or '').strip()
    if not user or not key:
        return {'ok': False, 'skipped': True, 'error': 'API credentials not configured'}
    node = (os.environ.get('LUNA_SCAMALYTICS_API') or 'api12').strip().replace('.scamalytics.com', '')
    if not node.startswith('api'):
        node = 'api12'
    url = f'https://{node}.scamalytics.com/v3/{user}?key={key}&ip={ip}'
    try:
        status, body = _http_get(url, proxy_url=None, timeout=25)
        if status != 200:
            return {'ok': False, 'error': f'Scamalytics API HTTP {status}'}
        payload = json.loads(body)
        block = payload.get('scamalytics') if isinstance(payload.get('scamalytics'), dict) else {}
        if block.get('status') == 'error':
            return {'ok': False, 'error': str(block.get('error') or 'Scamalytics API error')}
        proxy_flags = block.get('scamalytics_proxy') if isinstance(block.get('scamalytics_proxy'), dict) else {}
        score_raw = block.get('scamalytics_score')
        try:
            fraud_score = int(score_raw)
        except (TypeError, ValueError):
            fraud_score = None
    except Exception as error:
        return {'ok': False, 'error': str(error)}
    return {'ok': True, 'source': 'api', 'fraud_score': fraud_score, 'risk': str(block.get('scamalytics_risk') or '').lower(), 'report_url': block.get('scamalytics_url') or f'https://scamalytics.com/ip/{ip}', 'is_datacenter': bool(proxy_flags.get('is_datacenter')), 'is_vpn': bool(proxy_flags.get('is_vpn')), 'is_resproxy': bool(proxy_flags.get('is_resproxy')), 'blacklisted': bool(block.get('is_blacklisted_external'))}

def _lookup_scamalytics_public(ip: 'str') -> 'dict[str, Any]':
    url = f'https://scamalytics.com/ip/{ip}'
    try:
        status, html = _http_get(url, proxy_url=None, timeout=30)
        if status != 200:
            return {'ok': False, 'error': f'scamalytics.com HTTP {status}'}
        fraud_score = None
        match = re.search('"score"\\s*:\\s*"(\\d+)"', html)
        if match:
            fraud_score = int(match.group(1))
        if fraud_score is None:
            match = re.search('Fraud Score:\\s*(\\d+)', html, re.I)
            if match:
                fraud_score = int(match.group(1))
        risk = ''
        match = re.search('(very high|high|medium|low)\\s+risk', html, re.I)
        if match:
            risk = match.group(1).lower()
        residential = re.search('Residential Proxy[^|]*\\|\\s*(Yes|No)', html, re.I)
        datacenter = re.search('Datacenter[^|]*\\|\\s*(Yes|No)', html, re.I)
        vpn = re.search('Anonymizing VPN[^|]*\\|\\s*(Yes|No)', html, re.I)
        public_proxy = re.search('Public Proxy[^|]*\\|\\s*(Yes|No)', html, re.I)
        if public_proxy:
            return {'ok': True, 'source': 'public', 'fraud_score': fraud_score, 'risk': risk, 'report_url': url, 'is_datacenter': datacenter.group(1).lower() == 'yes' if datacenter else None, 'is_vpn': vpn.group(1).lower() == 'yes' if vpn else None, 'is_resproxy': residential.group(1).lower() == 'yes' if residential else None, 'is_public_proxy': public_proxy.group(1).lower() == 'yes'}
        return {'ok': None, 'source': None, 'fraud_score': None, 'risk': None, 'report_url': None, 'is_datacenter': None, 'is_vpn': None, 'is_resproxy': None, 'is_public_proxy': None}
    except Exception as error:
        return {'ok': False, 'error': str(error)}

def _lookup_scamalytics(ip: 'str') -> 'dict[str, Any]':
    api = _lookup_scamalytics_api(ip)
    if api.get('ok'):
        return api
    public = _lookup_scamalytics_public(ip)
    if public.get('ok'):
        if api.get('skipped'):
            public['api_note'] = 'Set LUNA_SCAMALYTICS_USER and LUNA_SCAMALYTICS_KEY for API lookups.'
        return public
    if public.get('error'):
        return public
    return api

def _compute_trust_score(*, scamalytics: 'dict[str, Any]', ip_api: 'dict[str, Any]', proxycheck: 'dict[str, Any]') -> 'tuple[int, str, list[str]]':
    score = 100
    notes = []
    if scamalytics.get('ok'):
        fraud = scamalytics.get('fraud_score')
        if isinstance(fraud, int):
            score -= min(55, int(fraud * 0.55))
            notes.append(f'Scamalytics fraud score {fraud}/100')
        risk = str(scamalytics.get('risk') or '').lower()
        if risk in ('very high', 'high'):
            score -= 25
            notes.append(f'Scamalytics risk: {risk}')
        elif risk == 'medium':
            score -= 12
            notes.append('Scamalytics risk: medium')
        if scamalytics.get('is_datacenter'):
            score -= 18
            notes.append('Scamalytics: datacenter IP')
        if scamalytics.get('is_vpn'):
            score -= 22
            notes.append('Scamalytics: VPN exit')
        if scamalytics.get('is_public_proxy'):
            score -= 20
            notes.append('Scamalytics: public proxy')
        if scamalytics.get('blacklisted'):
            score -= 30
            notes.append('Scamalytics: external blacklist hit')
        if scamalytics.get('is_resproxy'):
            score += 6
            notes.append('Scamalytics: residential proxy network (often OK for Discord)')
    if ip_api.get('ok'):
        if ip_api.get('hosting'):
            score -= 20
            notes.append('ip-api: hosting/datacenter')
        if ip_api.get('proxy'):
            score -= 15
            notes.append('ip-api: proxy flag')
        if ip_api.get('mobile'):
            score += 4
            notes.append('ip-api: mobile network')
    if proxycheck.get('ok'):
        risk = proxycheck.get('risk')
        if isinstance(risk, int):
            score -= min(30, max(0, risk - 20))
            notes.append(f'proxycheck.io risk {risk}/100')
        if proxycheck.get('proxy'):
            score -= 8
            notes.append('proxycheck.io: proxy detected')
    score = max(0, min(100, int(round(score))))
    if score >= 78:
        verdict = 'Excellent'
    elif score >= 58:
        verdict = 'Good'
    elif score >= 38:
        verdict = 'Risky'
    else:
        verdict = 'Poor'
    return score, verdict, notes

def run_proxy_trust_check(proxy_line: 'str') -> 'dict[str, Any]':
    line = str(proxy_line or '').strip()
    if not line or line.startswith('#'):
        raise RuntimeError('Enter at least one proxy line to test.')
    normalized = normalize_proxy(line)
    if not normalized:
        raise RuntimeError('Could not parse proxy line. Check the format in settings.')
    proxy_url = proxy_url_from_normalized(normalized)
    if not proxy_url:
        raise RuntimeError('Invalid proxy after parsing.')
    exit_info = _detect_exit_ip(proxy_url, normalized)
    if not exit_info.get('ok'):
        raise RuntimeError(f'Proxy connection failed: {exit_info.get('error')}')
    ip = str(exit_info['ip'])
    scamalytics = _lookup_scamalytics(ip)
    ip_api = _lookup_ip_api(ip)
    proxycheck = _lookup_proxycheck(ip)
    trust_score, verdict, notes = _compute_trust_score(scamalytics=scamalytics, ip_api=ip_api, proxycheck=proxycheck)
    discord_hint = 'Looks suitable for Discord registration.' if trust_score >= 58 and verdict in ('Excellent', 'Good') else 'Consider a cleaner residential exit before running Discord registration.' if trust_score >= 38 else 'This exit is likely to trigger Discord fraud checks — swap the proxy.'
    return {'success': True, 'proxy_label': proxy_log_label(normalized), 'exit_ip': ip, 'trust_score': trust_score, 'verdict': verdict, 'discord_hint': discord_hint, 'notes': notes, 'scamalytics': scamalytics, 'ip_api': ip_api, 'proxycheck': proxycheck}

def run_proxy_trust_from_config(config: 'dict | None') -> 'dict[str, Any]':
    config = config or {}
    lines = parse_proxy_lines(config.get('proxyList') or '')
    if not lines:
        raise RuntimeError('Add at least one proxy line in settings.')
    index = int(config.get('proxyLineIndex') or 0)
    if index < 0 or index >= len(lines):
        index = 0
    result = run_proxy_trust_check(lines[index])
    result['line_index'] = index + 1
    result['line_count'] = len(lines)
    return result

# WARNING: Decompyle incomplete
