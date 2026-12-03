import os
SMS_WAIT_TIMEOUT_SECONDS = 300

def _normalize_provider(name):
    value = (name or 'HeroSMS').strip().lower().replace(' ', '').replace('-', '')
    if value in ('herosms', 'hero', 'smspool'):
        return 'HeroSMS'
    if value in ('5sim', 'fivesim'):
        return '5sim'
    if value in ('smsnitro', 'nitro'):
        return 'SMSNitro'
    return 'HeroSMS'

def active_phone_provider():
    return _normalize_provider(os.environ.get('LUNA_PHONE_PROVIDER'))

def provider_log_source():
    provider = active_phone_provider()
    if provider == '5sim':
        return '5SIM'
    if provider == 'SMSNitro':
        return 'SMSNITRO'
    return 'HEROSMS'

def _client_module():
    provider = active_phone_provider()
    if provider == '5sim':
        import fivesim_client as module
        return module
    if provider == 'SMSNitro':
        import smsnitro_client as module
        return module
    import hero_sms_client as module
    return module

def purchase_discord_number(country='US'):
    module = _client_module()
    return module.purchase_discord_number(None, country)

def wait_for_sms_code(order_id, timeout_seconds=SMS_WAIT_TIMEOUT_SECONDS, poll_interval=4):
    module = _client_module()
    return module.wait_for_sms_code(order_id, None, timeout_seconds, poll_interval)

def cancel_order(order_id, order_meta=None):
    module = _client_module()
    if active_phone_provider() == 'SMSNitro' and isinstance(order_meta, dict):
        module.cancel_order(order_id, order_created_at=order_meta.get('created_at'), server=order_meta.get('server'))
        return
    module.cancel_order(order_id)

def complete_order(order_id):
    provider = active_phone_provider()
    if provider != '5sim':
        module = _client_module()
        module.complete_order(order_id)

def provider_error_type():
    module = _client_module()
    if active_phone_provider() == '5sim':
        return module.FiveSimError
    if active_phone_provider() == 'SMSNitro':
        return module.SMSNitroError
    return module.HeroSMSError

