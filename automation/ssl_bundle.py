'''Use certifi CA bundle for urllib HTTPS (Windows embed / macOS venv CERTIFICATE_VERIFY_FAILED).'''

import os
import sys
_installed = False
_ssl_context = None

def get_ssl_context():
    '''Return a verified SSL context (certifi CA bundle when available).'''

    global _ssl_context
    if _ssl_context is not None:
        return _ssl_context
    import ssl
    try:
        import certifi
        _ssl_context = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        _ssl_context = ssl.create_default_context()
    return _ssl_context
    return _ssl_context

def ca_bundle_path():
    try:
        import certifi
        return certifi.where()
    except Exception:
        return

def install_urllib_ssl_bundle():
    global _installed
    if _installed:
        return
    _installed = True
    try:
        import ssl
        import urllib.request
        cafile = ca_bundle_path()
        if cafile:
            os.environ.setdefault('SSL_CERT_FILE', cafile)
            os.environ.setdefault('REQUESTS_CA_BUNDLE', cafile)
            os.environ.setdefault('CURL_CA_BUNDLE', cafile)
        def _default_https_context():
            return get_ssl_context()

        ssl._create_default_https_context = _default_https_context
        original = urllib.request.urlopen
        def urlopen(request, *args, context=None, **kwargs):
            if context is None:
                context = get_ssl_context()
            return original(request, *args, context=context, **kwargs)

        urllib.request.urlopen = urlopen
        return
    except Exception:
        return

def secure_urlopen(request, *args, context=None, **kwargs):
    '''urllib.request.urlopen with certifi-backed SSL (safe before/after global patch).'''

    install_urllib_ssl_bundle()
    import urllib.request
    if context is None:
        context = get_ssl_context()
    return urllib.request.urlopen(request, *args, context=context, **kwargs)

def build_https_opener(*handlers):
    '''urllib opener with explicit HTTPS context (required for ProxyHandler on macOS).'''

    install_urllib_ssl_bundle()
    import urllib.request
    handler_list = list(handlers)
    handler_list.append(urllib.request.HTTPSHandler(context=get_ssl_context()))
    return urllib.request.build_opener(*handler_list)

def ssl_verify_failed_message(service_name: str) -> str:
    mac_hint = ''
    if sys.platform == 'darwin':
        mac_hint = ' On Mac, use Token Gen Settings → Repair setup (installs certifi). If you installed Python from python.org, also run its Install Certificates utility once.'
    return f'Could not reach {service_name}: SSL certificate verification failed on this PC.{mac_hint} Check system date & time, or disable HTTPS scanning in antivirus/VPN.'

