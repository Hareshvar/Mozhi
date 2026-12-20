from mozhi.audio.sessions import (
    SYSTEM_SOUNDS,
    SessionInfo,
    app_label,
    call_app_of,
    listening_to,
)


def s(pid, process, ancestors=(), peak=0.1, display=""):
    return SessionInfo(pid, process, list(ancestors), "Speakers", peak, 1.0, display)


def test_call_apps_by_own_name():
    assert call_app_of(s(1, "chrome")) == "Chrome"
    assert call_app_of(s(2, "zoom")) == "Zoom"
    assert call_app_of(s(3, "ms-teams")) == "Teams"


def test_call_apps_through_webview_parent():
    # WhatsApp and Teams play audio from child msedgewebview2 processes.
    assert call_app_of(s(4, "msedgewebview2", ["whatsapp.root", "explorer"])) == "WhatsApp"
    assert call_app_of(s(5, "msedgewebview2", ["ms-teams"])) == "Teams"


def test_exe_suffix_ignored():
    assert call_app_of(s(6, "Zoom.exe")) == "Zoom"


def test_listening_to_lists_only_noisy_non_call_apps():
    sessions = [
        s(1, "chrome", peak=0.5),
        s(2, "spotify", peak=0.2),
        s(3, "outlook", peak=0.0001),  # silent
        s(0, "", peak=0.05),  # Windows notification sounds
        s(4, "msedgewebview2", ["whatsapp.root"], peak=0.3),
    ]
    assert listening_to(sessions) == ["Spotify", SYSTEM_SOUNDS]


def test_listening_to_skips_mozhi_and_duplicates():
    sessions = [s(10, "python", peak=0.4), s(11, "spotify", peak=0.2), s(12, "spotify", peak=0.3)]
    assert listening_to(sessions, own_pids={10}) == ["Spotify"]


def test_label_prefers_real_display_name():
    assert app_label(s(7, "vlc", display="VLC media player")) == "VLC media player"
    assert app_label(s(8, "vlc", display="@%SystemRoot%\\foo.dll,-1")) == "Vlc"
