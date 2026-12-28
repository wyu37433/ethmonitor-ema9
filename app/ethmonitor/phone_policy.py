"""Market-period phone filtering and immutable bounded call retry settings.

No scheduler/redial loop: one delivery creates one call file. Asterisk owns its
single optional retry, so accepting a call never schedules a second call.
"""
MARKET_PERIODS = ('5m', '30m')


def phone_event_allowed(event, config):
    periods = config['voip'].get('signal_periods')
    if periods is None or event.get('kind') == 'manual_test':
        return True
    period = event.get('period')
    # System fault notifications keep their separately configured route.
    return period not in MARKET_PERIODS or period in periods


def call_settings(event, config):
    settings = dict(config['voip'])
    # A deliberate manual test always means exactly one call, not an auto-redial.
    if event.get('kind') == 'manual_test':
        settings['max_retries'] = 0
    return settings


def retry_policy(settings):
    retries = settings.get('max_retries', 0)
    delay = settings.get('retry_seconds', 60)
    if type(retries) is not int or not 0 <= retries <= 1:
        raise ValueError('Phone retry count must be zero or one')
    if type(delay) is not int or not 30 <= delay <= 600:
        raise ValueError('Invalid phone retry interval')
    return retries, delay


def call_receipt_timeout(policy):
    """Both ring windows + inter-attempt delay + one answered playback + grace."""
    return ((policy['max_retries'] + 1) * policy['wait_seconds']
            + policy['max_retries'] * policy['retry_seconds']
            + policy['max_call_seconds'] + 60)
