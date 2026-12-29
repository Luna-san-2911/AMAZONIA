from amazonia.context_window import measured_rate, scaled_budget, RATE_FLOOR

def state(pin, probe_bytes, prompt):
    return {
        'context_ceiling': pin,
        'rate_probe': {'bytes': probe_bytes, 'events': 1},
        'events': [
            {'type': 'assistant', 'usage': {'prompt': 999}},
            {'type': 'tool_result'},
            {'type': 'assistant', 'usage': {'prompt': prompt}}
        ]
    }

def test_rate_uses_the_step_after_the_probe():
    assert measured_rate(state(262144, 360000, 100000)) == 3.6

def test_budget_scales_with_the_measured_rate():
    assert scaled_budget(state(262144, 360000, 100000), 175000) == (int(175000 * 3.6 * 0.9 / 1.75), 3.6)

def test_floor_and_cap():
    # rate = 1.0
    assert scaled_budget(state(262144, 360000, 360000), 175000) == (175000, 1.0)
    # rate = 10.0
    assert scaled_budget(state(262144, 360000, 36000), 175000) == (int(175000 * 4.0 / 1.75), 10.0)

def test_no_usage_falls_back():
    # a state whose events after the probe have no usage, or no rate_probe at all, returns (175000, None)
    # First case: events after probe have no usage.
    s = {
        'context_ceiling': 262144,
        'rate_probe': {'bytes': 360000, 'events': 1},
        'events': [
            {'type': 'assistant', 'usage': {'prompt': 999}},   # before probe
            {'type': 'tool_result'},
            {'type': 'assistant'}   # no usage
        ]
    }
    assert scaled_budget(s, 175000) == (175000, None)
    # Second case: no rate_probe at all
    s2 = {
        'context_ceiling': 262144,
        'events': [
            {'type': 'assistant', 'usage': {'prompt': 999}},
            {'type': 'tool_result'},
            {'type': 'assistant', 'usage': {'prompt': 100}}
        ]
    }
    assert scaled_budget(s2, 175000) == (175000, None)

def test_default_ceiling_is_not_rescaled():
    # pin 32768, or no context_ceiling key, returns (175000, None)
    # pin 32768 is equal to DEFAULT? Actually DEFAULT = 32768. The condition is pin state.get(PIN, DEFAULT) is not an int greater than DEFAULT.
    # So if pin == DEFAULT, it's not greater, so returns (budget, None).
    assert scaled_budget(state(32768, 360000, 100000), 175000) == (175000, None)
    # no context_ceiling key
    s = {
        'rate_probe': {'bytes': 360000, 'events': 1},
        'events': [
            {'type': 'assistant', 'usage': {'prompt': 999}},
            {'type': 'tool_result'},
            {'type': 'assistant', 'usage': {'prompt': 100000}}
        ]
    }
    assert scaled_budget(s, 175000) == (175000, None)
