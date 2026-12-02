import io

import pytest

import pushkey_timedinput as ti


@pytest.fixture
def keys(monkeypatch):
    def install(feed_list):
        feed = iter(feed_list)
        monkeypatch.setattr(ti, "_next_key", lambda deadline: next(feed))

    return install


def _raised(call):
    try:
        call()
    except Exception as exc:
        return exc
    return None


def test_read_line_returns_text_on_enter(keys):
    keys(["a", "b", "\r"])
    assert ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()) == "ab"


def test_backspace_removes_last_char(keys):
    keys(["a", "b", "\x08", "c", "\r"])
    assert ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()) == "ac"


def test_hidden_echoes_only_prompt_and_newline(keys):
    out = io.StringIO()
    keys(["s", "k", "\r"])
    ti.read_line("V: ", hidden=True, timeout=5, stream=out)
    assert out.getvalue() == "V: \n"


def test_visible_echoes_typed_chars(keys):
    out = io.StringIO()
    keys(["a", "b", "\r"])
    ti.read_line("P: ", hidden=False, timeout=5, stream=out)
    assert "ab" in out.getvalue()


def test_ctrl_c_cancels(keys):
    keys(["a", "\x03"])
    err = _raised(lambda: ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()))
    assert isinstance(err, ti.InputCancelled)


def test_no_key_before_deadline_times_out(keys):
    keys([None])
    err = _raised(lambda: ti.read_line("P: ", hidden=False, timeout=120, stream=io.StringIO()))
    assert isinstance(err, ti.InputTimeout) and err.seconds == 120


def test_special_key_prefix_is_ignored(keys):
    keys(["\xe0", "H", "a", "\r"])
    assert ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()) == "a"


def test_long_pasted_value_kept_exactly(keys):
    v = "sk-proj-" + "Ab+/=_-9" * 25
    keys([*v, "\r"])
    assert ti.read_line("V: ", hidden=True, timeout=5, stream=io.StringIO()) == v


def test_wait_any_key_true_on_key(keys):
    keys(["x"])
    assert ti.wait_any_key(5) is True


def test_wait_any_key_false_on_timeout(keys):
    keys([None])
    assert ti.wait_any_key(5) is False


def test_deadline_resets_on_each_key(monkeypatch):
    clock = iter([100.0, 200.0, 300.0])
    monkeypatch.setattr(ti.time, "monotonic", lambda: next(clock))
    seen = []
    feed = iter(["a", "b", "\r"])

    def record(deadline):
        seen.append(deadline)
        return next(feed)

    monkeypatch.setattr(ti, "_next_key", record)
    ti.read_line("P: ", hidden=True, timeout=5, stream=io.StringIO())
    assert seen == [105.0, 205.0, 305.0]


def test_hidden_backspace_and_special_keys_echo_nothing(keys):
    out = io.StringIO()
    keys(["s", "\x08", "\xe0", "H", "k", "\r"])
    assert ti.read_line("V: ", hidden=True, timeout=5, stream=out) == "k"
    assert out.getvalue() == "V: \n"
