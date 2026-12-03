'''ISO country codes for SMS providers + Discord phone modal country picker.'''

from __future__ import annotations
PHONE_COUNTRY_OPTIONS: 'list[dict[str, str]]' = [{'iso': 'US', 'name': 'United States'}, {'iso': 'GB', 'name': 'United Kingdom'}, {'iso': 'CA', 'name': 'Canada'}, {'iso': 'DE', 'name': 'Germany'}, {'iso': 'FR', 'name': 'France'}, {'iso': 'NL', 'name': 'Netherlands'}, {'iso': 'UA', 'name': 'Ukraine'}, {'iso': 'PL', 'name': 'Poland'}, {'iso': 'RO', 'name': 'Romania'}, {'iso': 'PH', 'name': 'Philippines'}, {'iso': 'SE', 'name': 'Sweden'}, {'iso': 'ES', 'name': 'Spain'}, {'iso': 'IT', 'name': 'Italy'}, {'iso': 'BR', 'name': 'Brazil'}, {'iso': 'MX', 'name': 'Mexico'}, {'iso': 'IN', 'name': 'India'}, {'iso': 'ID', 'name': 'Indonesia'}, {'iso': 'AU', 'name': 'Australia'}, {'iso': 'AT', 'name': 'Austria'}, {'iso': 'BE', 'name': 'Belgium'}, {'iso': 'CZ', 'name': 'Czech Republic'}, {'iso': 'DK', 'name': 'Denmark'}, {'iso': 'FI', 'name': 'Finland'}, {'iso': 'IE', 'name': 'Ireland'}, {'iso': 'NO', 'name': 'Norway'}, {'iso': 'PT', 'name': 'Portugal'}, {'iso': 'CH', 'name': 'Switzerland'}, {'iso': 'TR', 'name': 'Turkey'}, {'iso': 'VN', 'name': 'Vietnam'}, {'iso': 'TH', 'name': 'Thailand'}, {'iso': 'MY', 'name': 'Malaysia'}, {'iso': 'SG', 'name': 'Singapore'}, {'iso': 'ZA', 'name': 'South Africa'}, {'iso': 'EG', 'name': 'Egypt'}, {'iso': 'NG', 'name': 'Nigeria'}, {'iso': 'KE', 'name': 'Kenya'}, {'iso': 'UG', 'name': 'Uganda'}, {'iso': 'KZ', 'name': 'Kazakhstan'}, {'iso': 'AE', 'name': 'United Arab Emirates'}]
_NAME_BY_ISO = {item['iso']: item['name'] for item in PHONE_COUNTRY_OPTIONS}

def normalize_phone_country_iso(value: 'str | None') -> 'str':
    iso = str(value or 'US').strip().upper()
    if len(iso) != 2 or not iso.isalpha():
        return 'US'
    return iso

def discord_country_name(iso: 'str | None') -> 'str':
    code = normalize_phone_country_iso(iso)
    return _NAME_BY_ISO.get(code, code)

def discord_country_row_label(iso: 'str | None') -> 'str':
    code = normalize_phone_country_iso(iso)
    return f'{code} {discord_country_name(code)}'

def discord_dial_code(iso: 'str | None') -> 'str':
    '''National prefix digits without + (for Discord phone modal checks).'''

    code = normalize_phone_country_iso(iso)
    return _DIAL_BY_ISO.get(code, '')

_DIAL_BY_ISO: 'dict[str, str]' = {'US': '1', 'CA': '1', 'GB': '44', 'DE': '49', 'FR': '33', 'NL': '31', 'UA': '380', 'PL': '48', 'RO': '40', 'PH': '63', 'IN': '91', 'BR': '55', 'MX': '52', 'AU': '61', 'AT': '43', 'BE': '32', 'CZ': '420', 'DK': '45', 'FI': '358', 'IE': '353', 'IT': '39', 'NO': '47', 'PT': '351', 'CH': '41', 'TR': '90', 'VN': '84', 'TH': '66', 'MY': '60', 'SG': '65', 'ZA': '27', 'EG': '20', 'NG': '234', 'KE': '254', 'UG': '256', 'KZ': '7', 'AE': '971', 'ES': '34', 'SE': '46', 'ID': '62'}

def phone_country_choices_for_ui() -> 'list[dict[str, str]]':
    return [{'iso': item['iso'], 'label': item['name']} for item in PHONE_COUNTRY_OPTIONS]

