"""radio_smeter (D4 tappa 1): lettura del livello (S-meter) di un ricevitore KiwiSDR pubblico, solo ricezione.

Nessun test esce in rete: il ricevitore e' finto (websocket simulato, oppure un server locale su 127.0.0.1).
"""

import ipaddress
import re
import socket
import threading
from types import SimpleNamespace

import pytest

from services import radio_band_plan as bp
from services import radio_smeter as sm

REAL_RESOLVE = sm.resolve_public  # prima che i test lo sostituiscano
PRIVATE_NOTE = "rete privata di servizio: l'ascolto e' a responsabilita' dell'utente"  # le parole esatte di Adrian


def snd(dbm, seq=0, size=8):
    raw = int(round((dbm + 127.0) * 10))
    return b"SND" + b"\x00" + seq.to_bytes(4, "little") + raw.to_bytes(2, "big") + b"\x00" * size


def msg(text):
    return b"MSG " + text.encode()


class FakeWS:
    def __init__(self, script, fail_send_after=None):
        self.script = list(script)
        self.sent = []
        self.closed = False
        self.fail_send_after = fail_send_after

    def send(self, text):
        if self.fail_send_after is not None and len(self.sent) >= self.fail_send_after:
            raise BrokenPipeError("gone")
        self.sent.append(text)

    def recv(self, timeout=None):
        if not self.script:
            raise TimeoutError
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        self.closed = True


class Clock:
    def __init__(self, step=0.0):
        self.t = 1000.0
        self.step = step

    def __call__(self):
        self.t += self.step
        return self.t


def good_script(level=-80.0, before=(), settle_level=None):
    settle = [snd(settle_level if settle_level is not None else level)] * sm.SETTLE_FRAMES
    body = [snd(level)] * sm.SAMPLE_FRAMES
    return [msg("audio_rate=12000"), *[snd(x) for x in before], msg("sample_rate=12000.000"), *settle, *body]


# ------------------------------------------------------------------ pacchetti e punti S


@pytest.mark.parametrize(
    "dbm,expected",
    [(-73.0, "S9"), (-79.0, "S8"), (-85.0, "S7"), (-97.0, "S5"), (-121.0, "S1"), (-127.0, "S0"), (-140.0, "S0"),
     (-71.0, "S9"), (-70.0, "S9+3 dB"), (-60.0, "S9+13 dB"), (-33.0, "S9+40 dB")],
)
def test_s_reading(dbm, expected):
    assert sm.s_reading(dbm) == expected


def test_parse_snd_frame_reads_the_level():
    assert sm.parse_frame(snd(-80.0)) == ("snd", pytest.approx(-80.0))
    assert sm.parse_frame(snd(-127.0))[1] == pytest.approx(-127.0)
    assert sm.parse_frame(snd(-0.5))[1] == pytest.approx(-0.5)
    raw = b"SND" + b"\x12" + (7).to_bytes(4, "little") + (0x03E8).to_bytes(2, "big") + b"audio"  # 1000 -> -27 dBm
    assert sm.parse_frame(raw) == ("snd", pytest.approx(-27.0))


def test_snd_level_is_big_endian_and_audio_is_ignored():
    a = sm.parse_frame(b"SND" + b"\x00" + b"\x00\x00\x00\x00" + b"\x01\x00" + b"x" * 40)
    b = sm.parse_frame(b"SND" + b"\x00" + b"\x00\x00\x00\x00" + b"\x00\x01" + b"y")
    assert a[1] == pytest.approx(0.1 * 256 - 127) and b[1] == pytest.approx(0.1 - 127)


def test_parse_msg_pairs():
    assert sm.parse_frame(msg("audio_rate=12000 sample_rate=12000.000 down")) == (
        "msg", {"audio_rate": "12000", "sample_rate": "12000.000", "down": ""})
    assert sm.parse_frame(b"MSG too_busy=4") == ("msg", {"too_busy": "4"})
    assert sm.parse_frame(b"MSG ") == ("msg", {})


@pytest.mark.parametrize(
    "frame", [b"", b"SN", b"SND" + b"\x00" * 6, b"W/F\x00\x00", b"XYZ abc", "SND text frame", None, 5],
)
def test_other_frames_are_ignored(frame):
    assert sm.parse_frame(frame) == ("other", None)


def test_snd_of_exactly_ten_bytes_counts():
    assert sm.parse_frame(b"SND" + b"\x00" * 7)[0] == "snd"
    assert sm.parse_frame(b"SND" + b"\x00" * 6)[0] == "other"


# ------------------------------------------------------------------ la conversazione con il ricevitore


def test_read_level_happy_path_and_what_is_sent():
    ws = FakeWS(good_script(-80.0))
    out = sm.read_level(ws, 7100.0, "lsb", clock=Clock())
    assert out["measured"] is True
    assert out["dbm"] == -80.0 and out["s"] == "S8" and out["dbm_peak"] == -80.0 and out["dbm_floor"] == -80.0
    assert out["frames"] == sm.SAMPLE_FRAMES
    assert ws.sent[0] == "SET auth t=kiwi p="
    assert ws.sent[1] == f"SET ident_user={sm.IDENT}"
    assert "SET AR OK in=12000 out=44100" in ws.sent
    assert "SET mod=lsb low_cut=-2700 high_cut=-300 freq=7100.000" in ws.sent
    assert "SET compression=0" in ws.sent and "SET squelch=0 max=0" in ws.sent
    assert any(s.startswith("SET agc=1 ") for s in ws.sent)


def test_only_listening_commands_are_ever_sent():
    # solo ricezione: tutto quello che parte verso il ricevitore e' autenticazione, identificazione e impostazioni di ascolto
    ws = FakeWS(good_script(-80.0))
    sm.read_level(ws, 2182.0, "usb", clock=Clock())
    allowed = ("SET auth ", "SET ident_user=", "SET AR ", "SET mod=", "SET compression=", "SET squelch=", "SET agc=", "SET keepalive")
    assert ws.sent and all(s.startswith(allowed) for s in ws.sent), ws.sent
    assert not any(isinstance(s, (bytes, bytearray)) for s in ws.sent)  # nessun pacchetto binario (audio) in uscita


def test_tuning_waits_for_the_receiver_to_say_sample_rate():
    ws = FakeWS([msg("audio_rate=12000"), snd(-50), snd(-50)])
    out = sm.read_level(ws, 10000.0, "am", clock=Clock(step=5.0))
    assert out["measured"] is False and out["reason"] == "timeout"
    assert not any(s.startswith("SET mod=") for s in ws.sent)


def test_audio_rate_is_echoed_as_the_receiver_said_it_and_garbage_is_not():
    ws = FakeWS([msg("audio_rate=12001"), msg("audio_rate=abc"), msg("audio_rate=")])
    sm.read_level(ws, 10000.0, "am", clock=Clock(step=5.0))
    assert [s for s in ws.sent if s.startswith("SET AR")] == ["SET AR OK in=12001 out=44100"]


def test_settling_frames_are_thrown_away():
    ws = FakeWS(good_script(-90.0, settle_level=-40.0))
    out = sm.read_level(ws, 10000.0, "am", clock=Clock())
    assert out["dbm"] == -90.0 and out["dbm_peak"] == -90.0


def test_frames_before_tuning_are_not_counted():
    ws = FakeWS(good_script(-90.0, before=[-30.0] * (sm.SETTLE_FRAMES + 3)))  # piu' dei frame di assestamento
    out = sm.read_level(ws, 10000.0, "am", clock=Clock())
    assert out["dbm"] == -90.0 and out["dbm_peak"] == -90.0 and out["frames"] == sm.SAMPLE_FRAMES


def test_short_snd_frames_are_skipped_not_counted():
    script = good_script(-90.0)
    script.insert(5, b"SND\x00\x00")
    script.insert(9, b"SND")
    out = sm.read_level(FakeWS(script), 10000.0, "am", clock=Clock())
    assert out["measured"] and out["frames"] == sm.SAMPLE_FRAMES and out["dbm"] == -90.0


def test_level_is_averaged_in_power_not_in_dbm():
    body = [snd(-70.0), snd(-90.0)] * (sm.SAMPLE_FRAMES // 2)
    script = [msg("sample_rate=12000.000"), *[snd(-20.0)] * sm.SETTLE_FRAMES, *body]
    out = sm.read_level(FakeWS(script), 10000.0, "am", clock=Clock())
    assert out["dbm"] == pytest.approx(-73.0, abs=0.05)  # la media dei dBm darebbe -80
    assert out["dbm_peak"] == -70.0 and out["dbm_floor"] == -90.0 and out["s"] == "S9"


def test_passbands_per_mode():
    for mode, (low, high) in sm.PASSBANDS.items():
        ws = FakeWS(good_script())
        sm.read_level(ws, 5000.0, mode, clock=Clock())
        assert f"SET mod={mode} low_cut={low} high_cut={high} freq=5000.000" in ws.sent
    assert set(sm.PASSBANDS) == {"am", "amn", "sam", "usb", "lsb", "cw", "cwn", "nbfm"}  # niente IQ: niente audio ne' dati grezzi


def test_frequency_is_sent_in_khz_with_three_decimals():
    ws = FakeWS(good_script())
    sm.read_level(ws, 77.5, "am", clock=Clock())
    assert "SET mod=am low_cut=-4900 high_cut=4900 freq=77.500" in ws.sent


@pytest.mark.parametrize(
    "text,reason", [("too_busy=4", "too_busy"), ("badp=1", "refused"), ("down", "down"), ("redirect=http%3A%2F%2Fx", "redirect")],
)
def test_receiver_says_no(text, reason):
    ws = FakeWS([msg(text)] + good_script())
    out = sm.read_level(ws, 10000.0, "am", clock=Clock())
    assert out["measured"] is False and out["reason"] == reason and out["note"]
    assert not any(s.startswith("SET mod=") for s in ws.sent)


@pytest.mark.parametrize("code", ["1", "2", "5", "x"])
def test_any_badp_but_zero_is_a_refusal(code):
    out = sm.read_level(FakeWS([msg(f"badp={code}")] + good_script()), 10000.0, "am", clock=Clock())
    assert out["measured"] is False and out["reason"] == "refused"


def test_badp_zero_is_the_open_receiver_saying_password_ok():
    # caso reale 9/12 (K0LTO, KW5USA): un ricevitore aperto risponde "MSG badp=0"; trattarlo da rifiuto bloccava ogni lettura
    out = sm.read_level(FakeWS([msg("badp=0")] + good_script()), 10000.0, "am", clock=Clock())
    assert out["measured"] is True and out["frames"] == sm.SAMPLE_FRAMES


def test_badp_zero_among_other_keys_is_fine_too():
    out = sm.read_level(FakeWS([msg("chan_no_pwd=0 badp=0 max_camp=4")] + good_script()), 10000.0, "am", clock=Clock())
    assert out["measured"] is True


def test_receiver_closing_is_a_reason_not_an_exception():
    class Closed(Exception):
        pass

    out = sm.read_level(FakeWS([msg("sample_rate=12000.000"), Closed("bye")]), 10000.0, "am", clock=Clock())
    assert out["measured"] is False and out["reason"] == "closed" and "Closed" in out["note"]


def test_silence_ends_in_a_timeout_not_a_hang():
    out = sm.read_level(FakeWS([]), 10000.0, "am", clock=Clock(step=5.0))
    assert out["measured"] is False and out["reason"] == "timeout"


def test_a_single_recv_timeout_does_not_end_the_read():
    script = good_script()
    script.insert(3, TimeoutError())
    out = sm.read_level(FakeWS(script), 10000.0, "am", clock=Clock())
    assert out["measured"] is True


def test_keepalive_once_at_tuning_and_then_once_a_second_at_most():
    still = FakeWS(good_script())
    sm.read_level(still, 10000.0, "am", clock=Clock(step=0.0))
    assert still.sent.count("SET keepalive") == 1
    slow = FakeWS(good_script())
    sm.read_level(slow, 10000.0, "am", clock=Clock(step=0.6))
    assert slow.sent.count("SET keepalive") > 1


def test_the_receiver_is_tuned_once_even_if_it_repeats_sample_rate():
    script = good_script()
    script.insert(2, msg("sample_rate=12000.000"))
    ws = FakeWS(script)
    sm.read_level(ws, 10000.0, "am", clock=Clock())
    assert len([s for s in ws.sent if s.startswith("SET mod=")]) == 1
    assert ws.sent.count("SET squelch=0 max=0") == 1


def test_keepalive_is_not_sent_on_every_turn_once_a_second_has_passed():
    clock = Clock(step=0.02)
    ws = FakeWS(good_script())
    out = sm.read_level(ws, 10000.0, "am", clock=clock)
    elapsed = clock.t - 1000.0
    assert elapsed > 1.5  # la prova copre piu' di un secondo
    assert 2 <= ws.sent.count("SET keepalive") <= 1 + int(elapsed) + 1
    assert out["measured"] is True


class BlockingWS(FakeWS):
    """recv che aspetta davvero: ogni attesa fa avanzare l'orologio e registra quanto tempo restava alla lettura."""

    def __init__(self, script, clock):
        super().__init__(script)
        self.clock = clock
        self.t0 = clock.t
        self.calls = []

    def recv(self, timeout=None):
        self.calls.append((timeout, sm.DEADLINE_S - (self.clock.t - self.t0)))
        if self.script:
            self.clock.t += 0.7  # arriva il primo messaggio, e sfasa i 2 s di attesa rispetto ai 10 s
            return self.script.pop(0)
        self.clock.t += timeout
        raise TimeoutError


def test_each_wait_is_capped_at_two_seconds_and_at_the_time_left():
    clock = Clock()
    ws = BlockingWS([msg("audio_rate=12000")], clock)
    out = sm.read_level(ws, 10000.0, "am", clock=clock)
    assert out["measured"] is False and out["reason"] == "timeout"
    assert len(ws.calls) >= 5
    for timeout, remaining in ws.calls:
        assert timeout <= 2.0 and timeout <= remaining + 1e-9
    assert clock.t - 1000.0 <= sm.DEADLINE_S + 1e-9  # la lettura non sfora il tetto di tempo


def test_the_receiver_sees_our_name():
    assert sm.IDENT == "Vergilius-smeter"
    ws = FakeWS(good_script())
    sm.read_level(ws, 10000.0, "am", clock=Clock())
    assert "SET ident_user=Vergilius-smeter" in ws.sent


def test_deadline_is_the_whole_read():
    # frame lenti: ognuno arriva 2 s dopo il precedente; dopo DEADLINE_S la lettura si ferma anche con pacchetti in arrivo
    out = sm.read_level(FakeWS(good_script()), 10000.0, "am", clock=Clock(step=1.0))
    assert out["measured"] is False and out["reason"] == "timeout"


# ------------------------------------------------------------------ ricevitore dall'elenco


NODE = {"name": "Roma 1", "url": "http://kiwi.example.org:8073", "bands": "0-30000000", "users": 1, "users_max": 4}
NODE2 = {"name": "Napoli", "url": "https://kiwi2.example.org:8074", "bands": "0-30000000", "users": 0, "users_max": 4}
NARROW = {"name": "Basso", "url": "http://low.example.org:8073", "bands": "1000000-2000000", "users": 0, "users_max": 4}
NOURL = {"name": "Senza", "url": "ftp://x.example.org", "bands": "0-30000000"}


@pytest.fixture
def env(monkeypatch):
    sm.reset_limits()
    clock = Clock()
    monkeypatch.setattr(sm, "_clock", clock)
    monkeypatch.setattr(sm, "_directory", lambda: [NODE, NODE2, NARROW, NOURL, "junk", None])
    monkeypatch.setattr(sm, "resolve_public", lambda host, port: "93.184.216.34")
    monkeypatch.delenv("RADIO_SMETER_ENABLED", raising=False)
    box = SimpleNamespace(clock=clock, opened=[], script=None, ws=None, error=None)

    def open_ws(host, port, secure, ip):
        box.opened.append((host, port, secure, ip))
        if box.error:
            raise box.error
        box.ws = FakeWS(box.script if box.script is not None else good_script())
        return box.ws

    monkeypatch.setattr(sm, "_open_ws", open_ws)
    yield box
    sm.reset_limits()


def test_find_receiver_by_url_in_any_spelling(env):
    for text in ("http://kiwi.example.org:8073", "HTTP://KIWI.example.org:8073/", " http://kiwi.example.org:8073/?x=1 "):
        assert sm.find_receiver(text) is NODE
    assert sm.find_receiver("https://kiwi2.example.org:8074") is NODE2


def test_find_receiver_by_name(env):
    assert sm.find_receiver("roma 1") is NODE and sm.find_receiver(" NAPOLI ") is NODE2


@pytest.mark.parametrize(
    "text",
    ["http://kiwi.example.org:9999", "https://kiwi.example.org:8073", "http://127.0.0.1:8073", "http://192.168.1.5:8073",
     "http://169.254.169.254/latest", "file:///etc/passwd", "http://user:pw@kiwi.example.org:8073", "Milano", "http://",
     "", "   ", None, 5, ["http://kiwi.example.org:8073"]],
)
def test_receivers_outside_the_directory_are_refused(env, text):
    with pytest.raises(ValueError):
        sm.find_receiver(text)
    with pytest.raises(ValueError):
        sm.smeter(text, 10000)
    assert env.opened == []


def test_directory_node_without_a_usable_address(env):
    with pytest.raises(ValueError, match="no usable address"):
        sm.find_receiver("Senza")


def test_the_message_tells_how_to_get_a_valid_receiver(env):
    with pytest.raises(ValueError, match="radio_receivers_near"):
        sm.find_receiver("http://nowhere.example.org:8073")


@pytest.mark.parametrize("text", ["ftp://a.example.org", "http://a.example.org:99999", "http://u:p@a.example.org", "", "a.example.org"])
def test_key_rejects_what_is_not_a_plain_http_address(text):
    assert sm._key(text) is None


def test_key_defaults_the_port():
    assert sm._key("http://A.example.org") == ("http", "a.example.org", 80)
    assert sm._key("https://a.example.org") == ("https", "a.example.org", 443)


# ------------------------------------------------------------------ indirizzi pubblici


def _addrs(*ips):
    return lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]


@pytest.mark.parametrize(
    "ip", ["127.0.0.1", "10.1.2.3", "192.168.0.7", "172.16.5.5", "169.254.169.254", "0.0.0.0", "100.64.0.1", "::1", "fe80::1", "fc00::1"],
)
def test_non_public_addresses_are_refused(monkeypatch, ip):
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs(ip))
    with pytest.raises(ValueError, match="not a public address"):
        REAL_RESOLVE("kiwi.example.org", 8073)


def test_one_private_address_among_public_ones_refuses_the_host(monkeypatch):
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs("93.184.216.34", "10.0.0.1"))
    with pytest.raises(ValueError, match="not a public address"):
        REAL_RESOLVE("kiwi.example.org", 8073)


def test_public_address_is_returned_for_pinning(monkeypatch):
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs("93.184.216.34", "93.184.216.35"))
    ip = REAL_RESOLVE("kiwi.example.org", 8073)
    assert ip == "93.184.216.34" and ipaddress.ip_address(ip).is_global


def test_zone_id_is_ignored_and_empty_answer_is_refused(monkeypatch):
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs("fe80::1%eth0"))
    with pytest.raises(ValueError, match="not a public"):
        REAL_RESOLVE("x.example.org", 80)
    monkeypatch.setattr(sm.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(ValueError, match="not a public"):
        REAL_RESOLVE("x.example.org", 80)


def test_a_public_address_with_a_zone_comes_back_without_the_zone(monkeypatch):
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs("2001:4860:4860::8888%eth0"))
    assert REAL_RESOLVE("x.example.org", 80) == "2001:4860:4860::8888"


def test_unresolvable_host_is_a_clear_error(monkeypatch):
    def boom(*a, **k):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(sm.socket, "getaddrinfo", boom)
    with pytest.raises(ValueError, match="does not resolve"):
        REAL_RESOLVE("nope.example.org", 8073)


def test_a_private_host_never_gets_a_connection(env, monkeypatch):
    monkeypatch.setattr(sm, "resolve_public", REAL_RESOLVE)
    monkeypatch.setattr(sm.socket, "getaddrinfo", _addrs("192.168.1.9"))
    with pytest.raises(ValueError, match="not a public address"):
        sm.smeter("Roma 1", 10000)
    assert env.opened == []


# ------------------------------------------------------------------ il comando


def test_smeter_happy_path(env):
    env.script = good_script(-85.0)
    out = sm.smeter("http://kiwi.example.org:8073", 10000)
    assert out["measured"] is True and out["dbm"] == -85.0 and out["s"] == "S7"
    assert out["receiver"] == "Roma 1" and out["url"] == "http://kiwi.example.org:8073"
    assert out["freq_khz"] == 10000.0 and out["mode"] == "am"
    assert out["plan"][0] == {"id": "wwv_time", "name": out["plan"][0]["name"], "category": "time_signal"}
    assert len(out["plan"]) == len(bp.band_plan(freq_khz=10000)["entries"]) > 1  # 10000 kHz: anche gli altri segnali orari del piano
    assert out["frames"] == sm.SAMPLE_FRAMES and "seconds" in out
    assert "nothing is recorded" in out["note"] and "discarded" in out["note"]  # D3: cosa e' (e non e') la lettura
    assert env.opened == [("kiwi.example.org", 8073, False, "93.184.216.34")]  # l'IP controllato, non il nome
    assert env.ws.closed is True


def test_https_receiver_is_opened_secure(env):
    sm.smeter("Napoli", 10000)
    assert env.opened == [("kiwi2.example.org", 8074, True, "93.184.216.34")]


@pytest.mark.parametrize(
    "khz,mode", [(10000, "am"), (14200, "usb"), (3600, "lsb"), (518, "cw"), (77.5, "am"), (8957, "usb"), (7074, "usb"), (14100, "cw"), (7100, "lsb"),
     (7030, "cw"), (3560, "cw"), (27185, "am"), (27065, "am"), (5000, "am")],
)
def test_mode_defaults_to_the_one_of_the_plan(env, khz, mode):
    assert sm.smeter("Roma 1", khz)["mode"] == mode


def test_default_mode_falls_back_to_am_when_the_plan_names_one_we_cannot_read():
    assert sm._mode(None, [{"mode": "rtty"}]) == "am"
    assert sm._mode("", [{}]) == "am"
    assert sm._mode(None, [{"mode": "USB"}]) == "usb"


def test_mode_can_be_chosen_and_must_be_valid(env):
    assert sm.smeter("Roma 1", 14200, "LSB")["mode"] == "lsb"
    assert "SET mod=lsb low_cut=-2700 high_cut=-300 freq=14200.000" in env.ws.sent
    env.clock.t += 500
    with pytest.raises(ValueError, match="unknown mode"):
        sm.smeter("Roma 1", 14200, "iq")
    with pytest.raises(ValueError, match="unknown mode"):
        sm.smeter("Roma 1", 14200, "fm-stereo-raw")
    assert len(env.opened) == 1


@pytest.mark.parametrize("bad", [None, "", True, "abc", float("nan"), float("inf"), -5, 0, "0", [10000]])
def test_frequency_is_required_and_must_be_a_number(env, bad):
    with pytest.raises(ValueError):
        sm.smeter("Roma 1", bad)
    assert env.opened == []


@pytest.mark.parametrize("bad", [None, "", True, False])
def test_missing_frequency_says_it_is_required(env, bad):
    with pytest.raises(ValueError, match="freq_khz is required"):
        sm.smeter("Roma 1", bad)


@pytest.mark.parametrize("bad", ["nan", float("nan"), float("inf"), "inf", -5, 0, "0", "-1e3"])
def test_frequency_must_be_positive_and_finite_says_so(env, bad):
    with pytest.raises(ValueError, match="positive finite"):
        sm.smeter("Roma 1", bad)
    assert env.opened == []


@pytest.mark.parametrize("khz", [13000, 1700, 30000, 14500, 5500, 3000])
def test_a_frequency_off_the_plan_is_read_and_is_not_classified(env, khz):
    out = sm.smeter("Roma 1", khz)
    assert out["measured"] is True and len(env.opened) == 1
    assert out["rete"] == "non classificata" and out["rete_note"] == bp.RETE_NOTES["non classificata"]
    assert out["in_plan"] is False and out["plan"] == [] and out["mode"] == "am"


@pytest.mark.parametrize(
    "khz, entry, mode",
    [(500, "distress_mf_500", "cw"), (2182, "distress_hf_voice", "usb"), (2182.5, "distress_hf_voice", "usb"),
     ("2182", "distress_hf_voice", "usb"), (4125, "distress_hf_voice", "usb"), (8291, "distress_hf_voice", "usb"),
     (12290, "distress_hf_voice", "usb"), (2187.5, "distress_hf_dsc", "usb"), (8414.5, "distress_hf_dsc", "usb"),
     (6268, "distress_hf_nbdp", "usb"), (3023, "sar_hf_aero", "am"), (5680, "sar_hf_aero", "am")],
)
def test_distress_and_rescue_frequencies_can_be_listened_to(env, khz, entry, mode):
    out = sm.smeter("Roma 1", khz)
    assert out["measured"] is True and len(env.opened) == 1
    assert [p["id"] for p in out["plan"]] == [entry] and out["in_plan"] is True and out["mode"] == mode
    assert out["rete"] == "privata" and out["rete_note"] == PRIVATE_NOTE


def test_public_network_has_no_note(env):
    out = sm.smeter("Roma 1", 10000)
    assert out["rete"] == "pubblica" and "rete_note" not in out
    assert [p["id"] for p in out["plan"]][0] == "wwv_time" and out["in_plan"] is True


def test_failures_carry_the_rete_as_well(env):
    env.error = OSError("no route")
    out = sm.smeter("Roma 1", 2182)
    assert out["measured"] is False and out["reason"] == "unreachable"
    assert out["rete"] == "privata" and out["rete_note"] == PRIVATE_NOTE and out["freq_khz"] == 2182.0
    env.clock.t += 500
    env.error = None
    env.script = [msg("too_busy=4")]
    busy = sm.smeter("Napoli", 10000)
    assert busy["reason"] == "too_busy" and busy["rete"] == "pubblica" and "rete_note" not in busy


BASE_ENTRY = {"id": "x", "category": "beacon", "freqs_khz": [10000], "mode": "am", "name": "n", "what": "w", "source": "https://x"}


@pytest.mark.parametrize("rete", [None, "pubblico", "private", "", 7, ["pubblica"]])
def test_an_entry_without_a_valid_rete_is_unclassified_never_public(env, monkeypatch, rete):
    entry = {**BASE_ENTRY} if rete is None else {**BASE_ENTRY, "rete": rete}
    monkeypatch.setattr(sm, "load_plan", lambda: [entry])
    out = sm.smeter("Roma 1", 10000)
    assert out["measured"] is True and out["in_plan"] is True
    assert out["rete"] == "non classificata" and out["rete_note"] == bp.RETE_NOTES["non classificata"]


@pytest.mark.parametrize(
    "retes, expected",
    [(("pubblica", "privata"), "privata"), (("privata", "pubblica"), "privata"), (("pubblica", None), "non classificata"),
     (("pubblica", "pubblica"), "pubblica"), ((None, "privata"), "privata")],
)
def test_overlapping_entries_take_the_most_delicate_rete(env, monkeypatch, retes, expected):
    entries = [{**BASE_ENTRY, "id": f"e{i}", **({"rete": r} if r else {})} for i, r in enumerate(retes)]
    monkeypatch.setattr(sm, "load_plan", lambda: entries)
    out = sm.smeter("Roma 1", 10000)
    assert out["rete"] == expected and [p["id"] for p in out["plan"]] == ["e0", "e1"]
    assert ("rete_note" in out) == (expected != "pubblica")


def test_default_mode_is_that_of_the_narrowest_entry_a_channel_before_a_band(env, monkeypatch):
    wide = {**BASE_ENTRY, "id": "wide", "freqs_khz": None, "range_khz": [7000, 7200], "mode": "lsb"}
    wide.pop("freqs_khz")
    narrow = {**wide, "id": "narrow", "range_khz": [7000, 7040], "mode": "cw"}
    narrower = {**wide, "id": "narrower", "range_khz": [7025, 7035], "mode": "cwn"}
    channel = {**BASE_ENTRY, "id": "channel", "freqs_khz": [7030], "mode": "usb"}
    monkeypatch.setattr(sm, "load_plan", lambda: [wide, narrow, narrower])  # la banda piu' larga scritta per prima
    out = sm.smeter("Roma 1", 7030)
    assert [p["id"] for p in out["plan"]] == ["narrower", "narrow", "wide"] and out["mode"] == "cwn"
    env.clock.t += 500
    monkeypatch.setattr(sm, "load_plan", lambda: [wide, narrow, channel])  # un canale preciso viene prima di ogni banda
    out = sm.smeter("Roma 1", 7030)
    assert [p["id"] for p in out["plan"]] == ["channel", "narrow", "wide"] and out["mode"] == "usb"


@pytest.mark.parametrize(
    "khz, rete",
    [(121500, "privata"), (156800, "privata"), (156525, "privata"), (243000, "privata"), (406050, "privata"),
     ("156800", "privata"), (40000, "non classificata"), (30000.5, "non classificata")],
)
def test_above_30_mhz_a_kiwisdr_cannot_receive_and_nothing_is_read(env, khz, rete):
    out = sm.smeter("http://nowhere.example.org:1", khz)  # il ricevitore non viene nemmeno cercato
    assert out["measured"] is False and out["reason"] == "above_kiwisdr_range" and out["rete"] == rete
    assert "not receivable by a KiwiSDR (0-30 MHz)" in out["note"] and "VHF/UHF receiver is needed" in out["note"]
    assert out["receiver"] is None and out["freq_khz"] == float(khz) and "dbm" not in out
    assert env.opened == []
    assert sm._state["last_end"] is None and not sm._state["starts"] and not sm._state["by_receiver"]  # nessuna pausa consumata
    assert sm.smeter("Roma 1", 10000)["measured"] is True  # subito dopo una lettura vera si puo' fare


def test_above_30_mhz_still_rejects_a_bad_mode_and_a_switched_off_command(env, monkeypatch):
    with pytest.raises(ValueError, match="unknown mode"):
        sm.smeter("Roma 1", 156800, "fm")
    monkeypatch.setenv("RADIO_SMETER_ENABLED", "0")
    with pytest.raises(RuntimeError, match="switched off"):
        sm.smeter("Roma 1", 156800)


def test_receiver_that_does_not_cover_the_frequency_is_refused(env):
    with pytest.raises(ValueError, match="covers 1000-2000 kHz"):
        sm.smeter("Basso", 10000)
    assert env.opened == []
    assert sm.smeter("Basso", 1500)["measured"] is True


def test_receiver_without_declared_band_is_tried(env, monkeypatch):
    node = {"name": "Libero", "url": "http://free.example.org:8073"}
    monkeypatch.setattr(sm, "_directory", lambda: [node])
    assert sm.smeter("Libero", 10000)["measured"] is True


def test_receiver_failures_are_data_with_the_reason(env):
    env.script = [msg("too_busy=4")]
    out = sm.smeter("Roma 1", 10000)
    assert out["measured"] is False and out["reason"] == "too_busy" and out["receiver"] == "Roma 1" and out["freq_khz"] == 10000.0
    assert env.ws.closed is True


def test_connection_failures_are_data(env):
    env.error = OSError("no route")
    out = sm.smeter("Roma 1", 10000)
    assert out["measured"] is False and out["reason"] == "unreachable" and "radio_receivers_near" in out["note"]
    env.clock.t += 500
    env.error = TimeoutError()
    assert sm.smeter("Roma 1", 10000)["reason"] == "unreachable"
    env.clock.t += 500
    env.error = RuntimeError("handshake")
    out = sm.smeter("Roma 1", 10000)
    assert out["reason"] == "handshake_failed" and "RuntimeError" in out["note"]


def _with_status(code, name="InvalidURI"):
    class Resp:
        status_code = code

    class Inner(Exception):
        response = Resp()

    exc = type(name, (Exception,), {})("bad")
    exc.__context__ = Inner("status")  # come websockets: l'errore vero e' il contesto di quello che arriva
    return exc


@pytest.mark.parametrize("code", [300, 301, 307, 308])
def test_an_http_redirect_is_a_redirect_not_a_generic_failure(env, code):
    env.error = _with_status(code)  # caso reale 9/12: iz6198swl.proxy.kiwisdr.com risponde 307 verso la porta 8073
    out = sm.smeter("Roma 1", 10000)
    assert out["measured"] is False and out["reason"] == "redirect" and str(code) in out["note"] and "radio_receivers_near" in out["note"]
    assert "another address: not followed" in out["note"] and out["rete"] == "pubblica"


@pytest.mark.parametrize("code", [200, 299, 400, 403])
def test_a_non_redirect_status_is_not_called_a_redirect(env, code):
    env.error = _with_status(code, "InvalidStatus")
    out = sm.smeter("Roma 1", 10000)
    assert out["reason"] == "handshake_failed" and f"HTTP {code}" in out["note"]


def test_the_status_may_sit_on_the_error_itself(env):
    class Resp:
        status_code = 308

    exc = type("InvalidStatus", (Exception,), {"response": Resp()})("direct")
    env.error = exc
    assert sm.smeter("Roma 1", 10000)["reason"] == "redirect"


@pytest.mark.parametrize("bad", ["307", None, 3.5])
def test_a_status_that_is_not_an_integer_is_ignored_not_a_crash(env, bad):
    exc = _with_status(307)
    exc.__context__.response.status_code = bad
    env.error = exc
    out = sm.smeter("Roma 1", 10000)
    assert out["reason"] == "handshake_failed" and "HTTP" not in out["note"]


def test_the_status_may_sit_on_the_cause_too(env):
    exc = type("InvalidURI", (Exception,), {})("bad")
    exc.__cause__ = _with_status(307).__context__
    env.error = exc
    assert sm.smeter("Roma 1", 10000)["reason"] == "redirect"


def test_other_http_statuses_are_named_in_the_note(env):
    env.error = _with_status(503, "InvalidStatus")
    out = sm.smeter("Roma 1", 10000)
    assert out["reason"] == "handshake_failed" and "InvalidStatus" in out["note"] and "HTTP 503" in out["note"]


def test_the_socket_is_closed_even_when_the_read_blows_up(env, monkeypatch):
    env.script = [msg("sample_rate=12000.000"), RuntimeError("boom")]
    out = sm.smeter("Roma 1", 10000)
    assert out["measured"] is False and out["reason"] == "closed" and env.ws.closed is True
    # una send su una connessione caduta non esce come eccezione: e' un motivo, e la presa si chiude
    env.clock.t += 500
    monkeypatch.setattr(sm, "_open_ws", lambda *a: setattr(env, "ws", FakeWS(good_script(), fail_send_after=3)) or env.ws)
    out = sm.smeter("Napoli", 10000)
    assert out["measured"] is False and out["reason"] == "closed" and "BrokenPipeError" in out["note"] and env.ws.closed is True


def test_the_more_specific_entry_wins_and_all_are_listed(env):
    out = sm.smeter("Roma 1", 7074)  # FT8 (canale) dentro i 40 m (banda larga)
    assert [p["id"] for p in out["plan"]] == ["ham_ft8", "ham_40m"] and out["mode"] == "usb"


# ------------------------------------------------------------------ pause e tetti (macchine di volontari)


def test_second_read_right_after_the_first_is_paused(env):
    sm.smeter("Roma 1", 10000)
    env.clock.t += 5
    with pytest.raises(sm.RateLimited, match=r"retry in 15 s"):
        sm.smeter("Napoli", 10000)
    assert len(env.opened) == 1


def test_other_receiver_after_the_gap_and_same_receiver_after_its_own_pause(env):
    sm.smeter("Roma 1", 10000)  # t = 1000
    env.clock.t += 25
    assert sm.smeter("Napoli", 10000)["measured"]  # altro ricevitore, pausa breve passata
    env.clock.t += 25  # 50 s dopo la prima lettura di Roma
    with pytest.raises(sm.RateLimited, match=r"retry in 70 s"):
        sm.smeter("Roma 1", 10000)
    env.clock.t += 71
    assert sm.smeter("Roma 1", 10000)["measured"]


def test_the_pause_counts_from_the_end_of_the_previous_read(env):
    env.clock.step = 0.0
    sm.smeter("Roma 1", 10000)
    end = sm._state["last_end"]
    assert end is not None
    env.clock.t = end + sm.MIN_GAP_S - 0.5
    with pytest.raises(sm.RateLimited):
        sm.smeter("Napoli", 10000)
    env.clock.t = end + sm.MIN_GAP_S + 0.5
    assert sm.smeter("Napoli", 10000)["measured"]


def test_a_failed_attempt_also_counts(env):
    env.error = OSError("down")
    assert sm.smeter("Roma 1", 10000)["reason"] == "unreachable"
    env.error = None
    env.clock.t += 5
    with pytest.raises(sm.RateLimited):
        sm.smeter("Napoli", 10000)


def test_a_refused_attempt_does_not_move_the_pause(env):
    sm.smeter("Roma 1", 10000)
    last = sm._state["last_end"]
    env.clock.t += 5
    with pytest.raises(sm.RateLimited):
        sm.smeter("Napoli", 10000)
    assert sm._state["last_end"] == last and len(sm._state["starts"]) == 1


def test_hourly_cap_says_when_to_come_back(env):
    now = env.clock.t
    for _ in range(sm.MAX_PER_HOUR):
        sm._state["starts"].append(now - 100)
    with pytest.raises(sm.RateLimited, match=r"retry in 3500 s"):
        sm.smeter("Roma 1", 10000)
    assert env.opened == []
    env.clock.t += 3600
    assert sm.smeter("Roma 1", 10000)["measured"]
    assert len(sm._state["starts"]) == 1  # le vecchie sono uscite dal conteggio


def test_one_read_at_a_time(env):
    assert sm._run.acquire(blocking=False)
    try:
        with pytest.raises(sm.RateLimited, match="another radio_smeter read is running"):
            sm.smeter("Roma 1", 10000)
    finally:
        sm._run.release()
    assert env.opened == [] and sm.smeter("Roma 1", 10000)["measured"]


def test_the_lock_is_released_after_a_failure(env):
    env.script = [RuntimeError("boom")]
    assert sm.smeter("Roma 1", 10000)["measured"] is False
    env.script = None
    env.clock.t += 500
    assert sm.smeter("Napoli", 10000)["measured"] is True


def test_reset_limits_forgets_everything(env):
    sm.smeter("Roma 1", 10000)
    sm.reset_limits()
    assert sm.smeter("Roma 1", 10000)["measured"]


def test_receiver_memory_does_not_grow_without_end(env):
    for i in range(310):
        sm._state["by_receiver"][("http", f"h{i}", 80)] = env.clock.t - 1000
    sm.smeter("Roma 1", 10000)
    assert len(sm._state["by_receiver"]) < 310


# ------------------------------------------------------------------ interruttore


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", " Off ", "0 "])
def test_switched_off(env, monkeypatch, value):
    monkeypatch.setenv("RADIO_SMETER_ENABLED", value)
    assert sm.enabled() is False
    with pytest.raises(RuntimeError, match="switched off"):
        sm.smeter("Roma 1", 10000)
    assert env.opened == []


@pytest.mark.parametrize("value", ["1", "true", "yes", "", "on"])
def test_switched_on_by_default_and_by_any_other_value(env, monkeypatch, value):
    monkeypatch.setenv("RADIO_SMETER_ENABLED", value)
    assert sm.enabled() is True and sm.smeter("Roma 1", 10000)["measured"]


def test_switch_is_on_when_the_variable_is_missing(env):
    assert sm.enabled() is True


# ------------------------------------------------------------------ il canale (comando radio_smeter)


def test_channel_command(env, monkeypatch):
    from services import openclaw_channel as ch
    from services.openclaw_channel import READ_COMMANDS, WRITE_COMMANDS, _dispatch_command
    from services.openclaw_routing import LATENCY_TIER_MS

    assert "radio_smeter" in READ_COMMANDS and "radio_smeter" not in WRITE_COMMANDS
    assert LATENCY_TIER_MS["radio_smeter"] == 5000
    # al peggio: connessione + handshake + lettura; il canale taglia a COMMAND_TIMEOUT
    assert 2 * sm.OPEN_TIMEOUT_S + sm.DEADLINE_S < ch.COMMAND_TIMEOUT

    env.script = good_script(-85.0)
    ok = _dispatch_command("radio_smeter", {"receiver": "http://kiwi.example.org:8073", "freq_khz": 10000, "mode": "usb"})
    assert ok["ok"] is True and ok["data"]["measured"] is True and ok["data"]["s"] == "S7"
    assert ok["data"]["mode"] == "usb" and ok["data"]["freq_khz"] == 10000.0 and ok["data"]["receiver"] == "Roma 1"
    assert any("mod=usb" in s and "freq=10000.000" in s for s in env.ws.sent)  # ricevitore, frequenza e modo arrivano davvero

    # la lettura dopo e' in pausa: un motivo con il tempo di attesa, non un'eccezione
    again = _dispatch_command("radio_smeter", {"receiver": "Roma 1", "freq_khz": 10000})
    assert again["ok"] is False and "paused" in again["detail"] and "retry in" in again["detail"]

    assert ok["data"]["rete"] == "pubblica" and "rete_note" not in ok["data"]

    # soccorso: si ascolta, con la nota; sopra i 30 MHz un KiwiSDR non riceve e lo dice (dato, non rifiuto)
    sm.reset_limits()
    env.opened.clear()
    distress = _dispatch_command("radio_smeter", {"receiver": "Roma 1", "freq_khz": 2182})
    assert distress["ok"] is True and distress["data"]["measured"] is True
    assert distress["data"]["rete"] == "privata" and distress["data"]["rete_note"] == PRIVATE_NOTE
    assert len(env.opened) == 1
    vhf = _dispatch_command("radio_smeter", {"receiver": "Roma 1", "freq_khz": "121500"})
    assert vhf["ok"] is True and vhf["data"]["measured"] is False and vhf["data"]["reason"] == "above_kiwisdr_range"
    assert vhf["data"]["rete"] == "privata" and len(env.opened) == 1
    sm.reset_limits()
    env.opened.clear()

    cases = [
        ({"receiver": "Roma 1"}, "bad arguments: freq_khz is required"),
        ({"freq_khz": 10000}, "bad arguments: receiver must be the url"),
        ({"receiver": "http://nowhere.example.org:8073", "freq_khz": 10000}, "bad arguments: receiver not found"),
        ({"receiver": "Roma 1", "freq_khz": 10000, "mode": "fm"}, "bad arguments: unknown mode"),
        ({"receiver": "Roma 1", "freq_khz": "tanto"}, "bad arguments: freq_khz must be a number"),
    ]
    for args, start in cases:
        bad = _dispatch_command("radio_smeter", args)
        assert bad["ok"] is False and bad["detail"].startswith(start), (args, bad)
    assert env.opened == []

    # un ricevitore che non risponde e' un DATO (measured false con il motivo), non un errore del canale
    env.error = OSError("down")
    down = _dispatch_command("radio_smeter", {"receiver": "Napoli", "freq_khz": 10000})
    assert down["ok"] is True and down["data"]["measured"] is False and down["data"]["reason"] == "unreachable"

    monkeypatch.setenv("RADIO_SMETER_ENABLED", "0")
    off = _dispatch_command("radio_smeter", {"receiver": "Roma 1", "freq_khz": 10000})
    assert off["ok"] is False and off["detail"].startswith("radio_smeter is switched off")


def test_manifest_lists_radio_smeter():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert len(re.findall(r'"name": "radio_smeter"', text)) == 1  # voce lunga del manifesto
    assert len(re.findall(r'"radio_smeter": \{', text)) == 1  # voce corta del catalogo comandi
    entry = text[text.index('"name": "radio_smeter"'):][:3000]
    assert "refused" not in entry.split('"returns"')[0].lower()  # nessun rifiuto di categorie nella descrizione
    assert "rete (pubblica|privata|non classificata)" in entry and "rete_note?" in entry
    assert "handshake_failed, above_kiwisdr_range)" in entry  # fra i motivi di un fallimento
    assert "above_kiwisdr_range means a VHF/UHF receiver is needed" in entry


# ------------------------------------------------------------------ websocket vero, contro un finto ricevitore locale


@pytest.mark.filterwarnings("error::DeprecationWarning")  # websockets 17: senza legacy=True il primo send avvisa
def test_real_websocket_against_a_local_fake_receiver():
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.server import serve

    seen = {"got": []}
    done = threading.Event()

    def handler(conn):
        seen["path"] = conn.request.path
        seen["agent"] = conn.request.headers.get("User-Agent")

        def listen():  # quel che il client scrive va letto mentre il ricevitore sta ancora mandando frame
            try:
                while True:
                    seen["got"].append(conn.recv(timeout=0.5))
            except (ConnectionClosed, TimeoutError):
                pass

        reader = threading.Thread(target=listen, daemon=True)
        reader.start()
        try:
            conn.send(b"MSG audio_rate=12000")
            conn.send(b"MSG sample_rate=12000.000")
            for i in range(80):
                conn.send(snd(-70.0, seq=i))
        except ConnectionClosed:
            pass
        reader.join(5)
        done.set()

    with serve(handler, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        ws = sm._open_ws("127.0.0.1", port, False, "127.0.0.1")
        try:
            out = sm.read_level(ws, 7100.0, "lsb")
        finally:
            ws.close()
        assert done.wait(5)
        server.shutdown()
    assert out["measured"] is True and out["dbm"] == -70.0 and out["frames"] == sm.SAMPLE_FRAMES
    assert re.fullmatch(r"/\d+/SND", seen["path"])
    assert "SET auth t=kiwi p=" in seen["got"] and f"SET ident_user={sm.IDENT}" in seen["got"]
    assert "SET mod=lsb low_cut=-2700 high_cut=-300 freq=7100.000" in seen["got"]
    assert "radio-smeter" in seen["agent"].lower() and "websockets/" not in seen["agent"].lower()  # il nostro agente


@pytest.mark.parametrize(
    "host,secure,pattern",
    [
        ("kiwi.example.org", False, r"^ws://kiwi\.example\.org:8073/\d+/SND$"),
        ("kiwi.example.org", True, r"^wss://kiwi\.example\.org:8073/\d+/SND$"),
        ("2001:db8::1", False, r"^ws://\[2001:db8::1\]:8073/\d+/SND$"),
    ],
)
def test_open_ws_options_are_polite_and_pinned(monkeypatch, host, secure, pattern):
    import websockets.sync.client as client

    seen = {}
    fake_sock = SimpleNamespace(close=lambda: None)

    def fake_create(addr, timeout=None):
        seen["addr"] = (addr, timeout)
        return fake_sock

    def fake_connect(uri, **kw):
        seen["uri"], seen["kw"] = uri, kw
        return "WS"

    monkeypatch.setattr(sm.socket, "create_connection", fake_create)
    monkeypatch.setattr(client, "connect", fake_connect)
    assert sm._open_ws(host, 8073, secure, "93.184.216.34") == "WS"
    assert seen["addr"] == (("93.184.216.34", 8073), sm.OPEN_TIMEOUT_S)  # si va all'IP controllato
    assert re.match(pattern, seen["uri"])
    kw = seen["kw"]
    assert kw["sock"] is fake_sock and kw["legacy"] is True
    assert kw["proxy"] is None and kw["compression"] is None and kw["ping_interval"] is None
    assert kw["open_timeout"] == sm.OPEN_TIMEOUT_S and kw["max_size"] <= 2**20
    assert isinstance(kw["user_agent_header"], str) and kw["user_agent_header"]


def test_open_ws_pins_the_ip_and_does_not_resolve_the_name(monkeypatch):
    """Il nome del ricevitore e' solo l'intestazione Host: la connessione va all'IP gia' controllato."""
    from websockets.sync.server import serve

    got = {}

    def handler(conn):
        got["host"] = conn.request.headers.get("Host")

    real = socket.getaddrinfo

    def no_dns(host, *a, **k):
        if host == "kiwi.example.org":
            raise AssertionError("the name must not be resolved again")
        return real(host, *a, **k)

    with serve(handler, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(socket, "getaddrinfo", no_dns)
        ws = sm._open_ws("kiwi.example.org", port, False, "127.0.0.1")
        ws.close()
        server.shutdown()
    assert got["host"] == f"kiwi.example.org:{port}"


def test_open_ws_closes_the_socket_when_the_handshake_fails(monkeypatch):
    import websockets.sync.client as client

    made = []
    real = socket.create_connection

    def spy(*a, **k):
        s = real(*a, **k)
        made.append(s)
        return s

    def refuse(*a, **k):
        raise RuntimeError("no handshake")

    from websockets.sync.server import serve

    with serve(lambda conn: None, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(socket, "create_connection", spy)
        monkeypatch.setattr(client, "connect", refuse)
        with pytest.raises(RuntimeError):
            sm._open_ws("127.0.0.1", port, False, "127.0.0.1")
        server.shutdown()
    assert made and made[0].fileno() == -1  # chiuso



def test_the_limits_are_the_ones_the_contract_declares() -> None:
    # CONTRATTI-COMANDI.md 13.3: gli altri test usano queste costanti per nome, qui si fissa il valore
    assert (sm.MIN_GAP_S, sm.PER_RECEIVER_GAP_S, sm.MAX_PER_HOUR) == (20.0, 120.0, 20)
    assert (sm.SETTLE_FRAMES, sm.SAMPLE_FRAMES, sm.OPEN_TIMEOUT_S, sm.DEADLINE_S) == (12, 40, 6.0, 10.0)
