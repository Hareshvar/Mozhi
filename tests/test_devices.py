"""Device rules on made-up endpoint lists (no Windows calls)."""

from mozhi.audio.devices import (
    Endpoint,
    Flow,
    find_cable,
    flow_from_id,
    is_bluetooth,
    is_bluetooth_handsfree,
    match_endpoint,
    normalize_name,
    same_endpoint,
)

R, C = Flow.RENDER, Flow.CAPTURE

SPEAKERS = Endpoint("{0.0.0.00000000}.{spk}", "Speakers (Realtek(R) Audio)", R, "INTELAUDIO")
WIRED = Endpoint("{0.0.0.00000000}.{hp}", "Headphones (Realtek(R) Audio)", R, "INTELAUDIO")
AIRPODS = Endpoint("{0.0.0.00000000}.{bt}", "Headphones (Rowdy’s AirPods)", R, "BTHENUM")
AIRPODS_MIC = Endpoint(
    "{0.0.1.00000000}.{hf}",
    "Headset (Rowdy’s AirPods)",
    C,
    "BTHHFENUM",
    "Rowdy’s AirPods Hands-Free",
)
LAPTOP_MIC = Endpoint(
    "{0.0.1.00000000}.{mic}",
    "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)",
    C,
    "INTELAUDIO",
)
USB_HEADSET_MIC = Endpoint("{0.0.1.00000000}.{usb}", "Microphone (Jabra Evolve2 30)", C, "USB")
CABLE_IN = Endpoint("{0.0.0.00000000}.{ci}", "CABLE Input (VB-Audio Virtual Cable)", R, "ROOT")
CABLE_16 = Endpoint("{0.0.0.00000000}.{c16}", "CABLE In 16ch (VB-Audio Virtual Cable)", R, "ROOT")
CABLE_OUT = Endpoint("{0.0.1.00000000}.{co}", "CABLE Output (VB-Audio Virtual Cable)", C, "ROOT")

ALL = [AIRPODS, CABLE_16, CABLE_IN, SPEAKERS, WIRED, AIRPODS_MIC, LAPTOP_MIC, CABLE_OUT]


# --- same endpoint (wired-jack fallback)
def test_separate_endpoints_are_not_same():
    assert not same_endpoint(WIRED, SPEAKERS)
    assert not same_endpoint(AIRPODS, SPEAKERS)


def test_combined_jack_is_same_endpoint():
    # Some laptops expose one "Speakers" endpoint that switches to the jack.
    jack = Endpoint(SPEAKERS.id, "Speakers (Realtek(R) Audio)", R, "INTELAUDIO")
    assert same_endpoint(jack, SPEAKERS)


def test_same_endpoint_uses_id_not_name():
    renamed = Endpoint(SPEAKERS.id, "Laptop speakers", R)
    lookalike = Endpoint("{0.0.0.00000000}.{other}", SPEAKERS.name, R)
    assert same_endpoint(renamed, SPEAKERS)
    assert not same_endpoint(lookalike, SPEAKERS)


# --- Bluetooth hands-free mic
def test_bthhfenum_mic_is_handsfree():
    assert is_bluetooth_handsfree(AIRPODS_MIC)


def test_name_backup_when_enumerator_missing():
    mic = Endpoint("{0.0.1.00000000}.{x}", "Headset (Boat Rockerz Hands-Free AG Audio)", C)
    assert is_bluetooth_handsfree(mic)


def test_regular_mics_are_not_handsfree():
    assert not is_bluetooth_handsfree(LAPTOP_MIC)
    assert not is_bluetooth_handsfree(USB_HEADSET_MIC)
    assert not is_bluetooth_handsfree(CABLE_OUT)


def test_render_endpoint_is_never_a_handsfree_mic():
    out = Endpoint("{0.0.0.00000000}.{x}", "Headphones (Hands-Free)", R, "BTHHFENUM")
    assert not is_bluetooth_handsfree(out)


def test_bluetooth_headphones_detected():
    assert is_bluetooth(AIRPODS)
    assert not is_bluetooth(WIRED)


# --- name matching
def test_normalize_folds_apostrophes_and_symbols():
    assert normalize_name("Rowdy’s  AirPods") == normalize_name("rowdy's airpods")
    assert normalize_name("Intel®") == normalize_name("Intel(R)")


def test_match_by_part_and_flow():
    assert match_endpoint(ALL, "AirPods", R) is AIRPODS
    assert match_endpoint(ALL, "AirPods", C) is AIRPODS_MIC
    assert match_endpoint(ALL, "Rowdy's AirPods", R) is AIRPODS
    assert match_endpoint(ALL, "Intel(R) Smart Sound", C) is LAPTOP_MIC
    assert match_endpoint(ALL, "Speakers (Realtek", R) is SPEAKERS


def test_match_nothing():
    assert match_endpoint(ALL, "Sony WH-1000XM4", R) is None
    assert match_endpoint(ALL, "", R) is None


def test_exact_name_beats_partial():
    assert match_endpoint(ALL, "CABLE In 16ch (VB-Audio Virtual Cable)", R) is CABLE_16


# --- VB-CABLE
def test_find_cable_skips_16ch():
    cable_in, cable_out = find_cable(ALL)
    assert cable_in is CABLE_IN
    assert cable_out is CABLE_OUT


def test_find_cable_missing():
    assert find_cable([SPEAKERS, LAPTOP_MIC]) == (None, None)


def test_flow_from_id():
    assert flow_from_id(SPEAKERS.id) == Flow.RENDER
    assert flow_from_id(LAPTOP_MIC.id) == Flow.CAPTURE
