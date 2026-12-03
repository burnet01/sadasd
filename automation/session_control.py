STOP_REQUESTED = False
VIEWER_STOP_REQUESTED = False

def request_stop():
    global STOP_REQUESTED
    STOP_REQUESTED = True

def clear_stop():
    global STOP_REQUESTED
    STOP_REQUESTED = False

def should_stop():
    return STOP_REQUESTED

def request_viewer_stop():
    global VIEWER_STOP_REQUESTED
    VIEWER_STOP_REQUESTED = True

def clear_viewer_stop():
    global VIEWER_STOP_REQUESTED
    VIEWER_STOP_REQUESTED = False

def should_viewer_stop():
    return VIEWER_STOP_REQUESTED

def install_stop_handlers():
    import signal
    def handler(*_args):
        request_stop()

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, handler)

def install_viewer_stop_handlers():
    import signal
    def handler(*_args):
        request_viewer_stop()

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, handler)

