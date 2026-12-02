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


def test_a_key_without_a_character_is_ignored(keys):
    keys(["\x00", "a", "\r"])
    assert ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()) == "a"


def test_a_grave_is_kept_in_a_hidden_value(keys):
    keys(["a", "\xe0", "b", "\r"])
    assert ti.read_line("V: ", hidden=True, timeout=5, stream=io.StringIO()) == "a\xe0b"


def test_a_grave_then_enter_ends_the_line(keys):
    keys(["\xe0", "\r", None])
    try:
        got = ti.read_line("V: ", hidden=True, timeout=5, stream=io.StringIO())
    except ti.InputTimeout:
        got = "timed out: Enter was swallowed"
    assert got == "\xe0"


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


def _feed(monkeypatch, items):
    queue = list(items)
    deadlines = []

    def fake(deadline):
        deadlines.append(deadline)
        return queue.pop(0)

    monkeypatch.setattr(ti, "_next_key", fake)
    return queue, deadlines


def test_flush_keys_discards_pending_keys_and_counts_them(monkeypatch):
    queue, deadlines = _feed(monkeypatch, ["a", "b", "\r", None])
    clock = iter([50.0, 60.0, 70.0, 80.0])
    monkeypatch.setattr(ti.time, "monotonic", lambda: next(clock))
    assert ti.flush_keys() == 3
    assert queue == []
    assert deadlines == [50.0, 60.0, 70.0, 80.0]


def test_flush_keys_with_nothing_pending_returns_0(monkeypatch):
    _feed(monkeypatch, [None])
    assert ti.flush_keys() == 0


def test_wait_any_key_counts_an_arrow_key_after_one_read(monkeypatch):
    queue, deadlines = _feed(monkeypatch, ["\x00", "x"])
    assert ti.wait_any_key(5) is True
    assert queue == ["x"]
    assert len(deadlines) == 1 and deadlines[0] is not None


def test_wait_any_key_counts_a_typed_a_grave_after_one_read(monkeypatch):
    queue, _ = _feed(monkeypatch, ["\xe0", "x"])
    assert ti.wait_any_key(None) is True
    assert queue == ["x"]


NONCHAR = ti.NONCHAR


@pytest.mark.parametrize(
    "name, record, expected",
    [
        ("letter_down", (1, True, 0x41, "a"), "a"),
        ("enter_down", (1, True, 0x0D, "\r"), "\r"),
        ("a_grave_down", (1, True, 0x30, "\xe0"), "\xe0"),
        ("left_arrow_down", (1, True, 0x25, "\x00"), NONCHAR),
        ("function_key_down", (1, True, 0x70, "\x00"), NONCHAR),
        ("shift_down", (1, True, 0x10, "\x00"), None),
        ("ctrl_down", (1, True, 0x11, "\x00"), None),
        ("alt_down", (1, True, 0x12, "\x00"), None),
        ("capslock_down", (1, True, 0x14, "\x00"), None),
        ("left_win_down", (1, True, 0x5B, "\x00"), None),
        ("right_win_down", (1, True, 0x5C, "\x00"), None),
        ("numlock_down", (1, True, 0x90, "\x00"), None),
        ("scrolllock_down", (1, True, 0x91, "\x00"), None),
        ("letter_up", (1, False, 0x41, "a"), None),
        ("arrow_up", (1, False, 0x25, "\x00"), None),
        ("alt_up_with_char", (1, False, 0x12, "é"), "é"),
        ("alt_up_without_char", (1, False, 0x12, "\x00"), None),
        ("mouse_event", (2, True, 0x41, "a"), None),
        ("focus_event", (16, True, 0x00, "\x00"), None),
    ],
)
def test_key_from_record_table(name, record, expected):
    assert ti._key_from_record(*record) == expected


def test_key_from_record_nonchar_is_one_nul_character():
    assert NONCHAR == "\x00"


@pytest.mark.skipif(ti.sys.platform != "win32", reason="Win32 console structures: wintypes sizes differ elsewhere")
def test_input_record_layout():
    import ctypes

    assert ctypes.sizeof(ti.INPUT_RECORD) == 20
    assert ctypes.sizeof(ti.KEY_EVENT_RECORD) == 16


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
    keys(["s", "\x08", "\x00", "k", "\r"])
    assert ti.read_line("V: ", hidden=True, timeout=5, stream=out) == "k"
    assert out.getvalue() == "V: \n"
