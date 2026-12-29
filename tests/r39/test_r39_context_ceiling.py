from amazonia import route_context
from amazonia.storage import Store, digest

NAVIGATOR = route_context.NAVIGATOR_NEMOTRON
SHIPPED = {'context_limit': 32768, 'context_focus': 32768}

def record(store, value):
    store.put('model_contexts', digest(NAVIGATOR), {'selection': NAVIGATOR, 'reported_context': value, 'reported_field': 'max_input_tokens', 'observed_at': 1.0})

def test_new_checkpoint_gets_the_reported_262144(tmp_path):
    store = Store(tmp_path)
    record(store, 262144)
    settings, pins = route_context.session_settings(store, NAVIGATOR, None, SHIPPED)
    assert settings['context_limit'] == settings['context_focus'] == 262144
    assert pins['context_ceiling'] == 262144

def test_old_checkpoint_keeps_131072(tmp_path):
    store = Store(tmp_path)
    record(store, 262144)
    settings, pins = route_context.session_settings(store, NAVIGATOR, {'context_ceiling': 131072, 'output_limit': 8192}, SHIPPED)
    assert settings['context_limit'] == 131072
    assert pins == {}

def test_report_between_caps(tmp_path):
    store = Store(tmp_path)
    record(store, 200000)
    assert route_context.new_session_ceiling(store, NAVIGATOR) == 200000
    record(store, 100000)
    assert route_context.new_session_ceiling(store, NAVIGATOR) == 32768

def test_unpinned_old_checkpoint_keeps_32768(tmp_path):
    store = Store(tmp_path)
    record(store, 262144)
    assert route_context.session_settings(store, NAVIGATOR, {}, SHIPPED)[0]['context_limit'] == 32768
