from backend.context.token_budget import calculate_num_predict


def test_num_predict_uses_configured_output_reserve_when_context_has_room():
    assert calculate_num_predict(
        output_reserve_tokens=7168,
        context_window_tokens=20480,
        estimated_input_tokens=12288,
    ) == 7168


def test_num_predict_is_reduced_when_context_headroom_is_smaller_than_reserve():
    assert calculate_num_predict(
        output_reserve_tokens=7168,
        context_window_tokens=20480,
        estimated_input_tokens=19000,
        safety_margin_tokens=512,
    ) == 968


def test_num_predict_never_exceeds_configured_reserve():
    assert calculate_num_predict(
        output_reserve_tokens=2048,
        context_window_tokens=32768,
        estimated_input_tokens=1000,
    ) == 2048


def test_num_predict_has_minimum_positive_generation_limit():
    assert calculate_num_predict(
        output_reserve_tokens=0,
        context_window_tokens=2048,
        estimated_input_tokens=4096,
    ) == 1
