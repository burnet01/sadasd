'''E.164 formatting for SMS orders (Discord API expects +15551234567, not +1555… duplicated CC).'''

from __future__ import annotations
import re

def split_cc_and_national(digits: 'str', cc: 'str'='', country_iso: 'str'='US') -> 'tuple[str, str]':
    digits = re.sub('\\D', '', str(digits or ''))
    cc = re.sub('\\D', '', str(cc or ''))
    iso = (country_iso or 'US').strip().upper()
    if cc and digits.startswith(cc) and len(digits) > len(cc):
        return cc, digits[len(cc):]
    if iso == 'US':
        if len(digits) == 11 and digits.startswith('1'):
            return '1', digits[1:]
        if len(digits) == 10:
            return cc or '1', digits
    if cc:
        return cc, digits
    return '', digits

def format_e164(*, national_digits: 'str', cc: 'str'='', country_iso: 'str'='US') -> 'str':
    cc_digits, national = split_cc_and_national(national_digits, cc, country_iso)
    if not national:
        raise ValueError('empty phone number')
    if cc_digits:
        return f'+{cc_digits}{national}'
    return f'+{national}'

def format_e164_from_order(order: 'dict', country_iso: 'str'='US') -> 'str':
    cc = str(order.get('cc') or '')
    raw = str(order.get('national') or order.get('display') or '')
    return format_e164(national_digits=raw, cc=cc, country_iso=country_iso)

