import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import settings
import route_guard as guard
from dontbuymic import App


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.cable = dict(name="CABLE Input (VB-Audio Virtual Cable)", endpoint="c", portaudio_index=5)
        self.speaker = dict(name="Speakers", endpoint="s", portaudio_index=3)
        self.pool = list(enumerate([self.cable, self.speaker]))

    def test_wrong_windows_session_blocks(self):
        for playing in (set(), {"s"}, {"s","c"}):
            m = guard.Monitor()
            m.start(self.cable, "pc_mic")
            with patch.object(guard, "audio_state", return_value=({"s","c"}, playing)):
                with self.assertRaises(OSError):
                    m.verify()
                self.assertFalse(m.enabled)

    def test_silent_before_verification(self):
        app = App.__new__(App)
        app.monitor = guard.Monitor()
        out = bytearray([127]*1920)
        app.callback(out, 480, None, None)
        self.assertFalse(any(out))

    def test_mode_restrictions(self):
        self.assertFalse(guard.allowed(self.cable, "speaker"))
        self.assertFalse(guard.allowed(self.speaker, "pc_mic"))
        self.assertEqual(guard.select(self.pool, "speaker", None, 5), 1)
        self.assertEqual(guard.select(self.pool, "pc_mic", None, 3), 0)

    def test_no_unrequested_replacement(self):
        self.assertIsNone(guard.select(self.pool, "speaker", "removed", 3))
        self.assertIsNone(guard.select(self.pool, "pc_mic", "s", 3))

    def test_reordered_indices(self):
        self.speaker["portaudio_index"] = 5
        self.cable["portaudio_index"] = 3
        self.assertEqual(guard.select(self.pool, "pc_mic", "c", 5), 0)

    def test_saved_modes_independent(self):
        with TemporaryDirectory() as td, patch.object(settings, "settings_dir", return_value=Path(td)):
            routes = {"pc_mic":"c", "speaker":"s"}
            settings.save("speaker", "Speakers", routes=routes)
            self.assertEqual(settings.load_routes(), routes)
