"""Tests for output-device selection and settings persistence.

These run without PortAudio, without a sound card and without a display: the
selection logic works on plain device dicts of the shape sounddevice returns.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import devices
import settings


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
SPEAKERS = device("Speakers (Realtek(R) Audio)")
HEADPHONES = device("Headphones (2- High Definition Audio Device)")
MIC = device("Microphone (Blue Yeti)", outputs=0, inputs=1)
CABLE_OUTPUT = device("CABLE Output (VB-Audio Virtual Cable)", outputs=0, inputs=2)


class OutputFilterTests(unittest.TestCase):
    def test_keeps_only_devices_that_can_play(self):
        pool = [SPEAKERS, MIC, CABLE, CABLE_OUTPUT]
        picked = devices.output_devices(pool)
        self.assertEqual([d["name"] for _, d in picked],
                         [SPEAKERS["name"], CABLE["name"]])

    def test_positions_are_relative_to_the_filtered_list(self):
        # The cable is third in the raw list but first among playable devices,
        # so the combobox position is 0 even though PortAudio numbers it 2.
        picked = devices.output_devices([MIC, CABLE_OUTPUT, CABLE, SPEAKERS])
        self.assertEqual(picked[0][0], 0)
        self.assertEqual(picked[0][1]["name"], CABLE["name"])
        self.assertEqual([position for position, _ in picked], [0, 1])

    def test_empty_pool(self):
        self.assertEqual(devices.output_devices([]), [])

    def test_each_device_carries_its_raw_portaudio_index(self):
        """The filtered position is not the PortAudio index.

        Opening a stream with the filtered position writes the microphone into
        whichever device happens to hold that raw index, so the audio never
        reaches the selected cable.  The raw index travels with the device.
        """
        raw = [MIC, SPEAKERS, CABLE_OUTPUT, CABLE, HEADPHONES]
        picked = devices.output_devices(raw)
        self.assertEqual([devices.portaudio_index(d) for _, d in picked], [1, 3, 4])
        self.assertEqual([d["name"] for _, d in picked],
                         [SPEAKERS["name"], CABLE["name"], HEADPHONES["name"]])

    def test_stream_index_matches_the_selected_device(self):
        """The index handed to sounddevice must name the selected device."""
        raw = [MIC, SPEAKERS, CABLE_OUTPUT, CABLE, HEADPHONES]
        picked = devices.output_devices(raw)
        for mode in (devices.MODE_PC_MIC, devices.MODE_SPEAKER):
            position = devices.pick_position([d for _, d in picked], mode)
            self.assertIsNotNone(position)
            stored_position, device = picked[position]
            self.assertEqual(stored_position, position)
            index = devices.portaudio_index(device)
            self.assertEqual(raw[index]["name"], device["name"])

    def test_refiltering_keeps_the_original_index(self):
        """Re-filtering an already-filtered pool must not renumber the devices."""
        raw = [MIC, SPEAKERS, CABLE_OUTPUT, CABLE, HEADPHONES]
        once = devices.output_devices(raw)
        twice = devices.output_devices([d for _, d in once])
        self.assertEqual([devices.portaudio_index(d) for _, d in twice],
                         [1, 3, 4])

    def test_portaudio_index_without_the_helper_is_none(self):
        """A hand-built device dict has no raw index, so the caller must fall back."""
        self.assertIsNone(devices.portaudio_index(SPEAKERS))


class CableDetectionTests(unittest.TestCase):
    def test_detects_cable_input(self):
        self.assertTrue(devices.is_cable_input(CABLE))
        self.assertTrue(devices.is_cable_input(device("VB-CABLE Input")))

    def test_rejects_speakers_and_cable_output(self):
        self.assertFalse(devices.is_cable_input(SPEAKERS))
        # CABLE Output is the read side; selecting it as an output is wrong.
        self.assertFalse(devices.is_cable_input(CABLE_OUTPUT))

    def test_find_cable_input_position(self):
        self.assertEqual(devices.find_cable_input([SPEAKERS, CABLE, HEADPHONES]), 1)

    def test_find_cable_input_missing(self):
        self.assertIsNone(devices.find_cable_input([SPEAKERS, HEADPHONES]))

    def test_has_virtual_cable(self):
        self.assertTrue(devices.has_virtual_cable([SPEAKERS, CABLE_OUTPUT]))
        self.assertFalse(devices.has_virtual_cable([SPEAKERS, HEADPHONES]))


class PcMicModeTests(unittest.TestCase):
    def test_selects_the_cable(self):
        pool = [SPEAKERS, HEADPHONES, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_PC_MIC), 2)

    def test_never_falls_back_to_a_speaker(self):
        """No cable means no selection, not a silent switch to speakers."""
        pool = [SPEAKERS, HEADPHONES]
        self.assertIsNone(devices.pick_position(pool, devices.MODE_PC_MIC))

    def test_remembers_the_cable_by_name(self):
        pool = [SPEAKERS, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_PC_MIC,
                                               saved_name=CABLE["name"]), 1)

    def test_ignores_a_remembered_speaker_in_pc_mic_mode(self):
        """A name saved from speaker mode must not leak into PC mic mode."""
        pool = [SPEAKERS, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_PC_MIC,
                                               saved_name=SPEAKERS["name"]), 1)

    def test_remembered_cable_that_is_gone_uses_any_cable(self):
        """The saved cable is gone, but another cable exists, so use it."""
        pool = [SPEAKERS, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_PC_MIC,
                                               saved_name="CABLE Input (removed)"), 1)

    def test_guidance_without_a_cable(self):
        text = devices.cable_guidance([SPEAKERS, HEADPHONES])
        self.assertIn("VB-CABLE", text)
        self.assertIn("설치되어 있지 않습니다", text)

    def test_guidance_when_only_the_output_side_exists(self):
        text = devices.cable_guidance([SPEAKERS, CABLE_OUTPUT])
        self.assertIn("CABLE Input", text)
        self.assertNotIn("설치되어 있지 않습니다", text)


class SpeakerModeTests(unittest.TestCase):
    def test_defaults_to_the_first_output_device(self):
        pool = [SPEAKERS, HEADPHONES, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_SPEAKER), 0)

    def test_remembers_the_chosen_device(self):
        pool = [SPEAKERS, HEADPHONES, CABLE]
        self.assertEqual(devices.pick_position(pool, devices.MODE_SPEAKER,
                                               saved_name=HEADPHONES["name"]), 1)

    def test_remembered_device_that_is_gone_falls_back(self):
        pool = [SPEAKERS, HEADPHONES]
        self.assertEqual(devices.pick_position(pool, devices.MODE_SPEAKER,
                                               saved_name="Headphones (gone)"), 0)

    def test_ambiguous_partial_name_is_not_guessed(self):
        """Two devices matching the saved name is ambiguous, so start fresh."""
        pool = [device("Headphones (USB)"), device("Headphones (Realtek)")]
        self.assertEqual(devices.pick_position(pool, devices.MODE_SPEAKER,
                                               saved_name="Headphones"), 0)

    def test_unique_partial_name_is_kept(self):
        pool = [SPEAKERS, device("Headphones (USB)")]
        self.assertEqual(devices.pick_position(pool, devices.MODE_SPEAKER,
                                               saved_name="Headphones"), 1)

    def test_empty_pool(self):
        self.assertIsNone(devices.pick_position([], devices.MODE_SPEAKER))


class LabelTests(unittest.TestCase):
    def test_includes_the_host_api(self):
        apis = [{"name": "Windows DirectSound"}, {"name": "MME"}]
        self.assertEqual(devices.label(0, device("Speakers", hostapi=1), apis),
                         "Speakers [MME]")

    def test_without_host_apis(self):
        self.assertEqual(devices.label(0, device("Speakers")), "Speakers")

    def test_out_of_range_host_index(self):
        self.assertEqual(devices.label(0, device("Speakers", hostapi=9), [{"name": "X"}]),
                         "Speakers")


class SettingsPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_defaults_when_no_file(self):
        saved = settings.load()
        self.assertEqual(saved, {"mode": settings.DEFAULT_MODE, "device_name": None,
                                 "main_geometry": None, "advanced_geometry": None})
        self.assertEqual(saved["mode"], settings.MODE_PC_MIC)

    def test_round_trip(self):
        settings.save(settings.MODE_SPEAKER, "Headphones (USB)")
        self.assertEqual(settings.load(), {"mode": settings.MODE_SPEAKER,
                                           "device_name": "Headphones (USB)",
                                           "main_geometry": None,
                                           "advanced_geometry": None})

    def test_file_lives_in_the_per_user_directory(self):
        settings.save(settings.MODE_PC_MIC, CABLE["name"])
        path = Path(self.tmp.name) / "DontBuyMic" / "settings.json"
        self.assertTrue(path.is_file())
        self.assertEqual(settings.settings_path(), path)

    def test_invalid_mode_falls_back_to_pc_mic(self):
        settings.save("speaker", "Speakers")
        path = settings.settings_path()
        path.write_text(json.dumps({"mode": "bluetooth", "device_name": "Speakers"}),
                        encoding="utf-8")
        self.assertEqual(settings.load()["mode"], settings.MODE_PC_MIC)

    def test_corrupt_file_does_not_raise(self):
        settings.save(settings.MODE_PC_MIC, None)
        settings.settings_path().write_text("{ not json", encoding="utf-8")
        self.assertEqual(settings.load(), {"mode": settings.MODE_PC_MIC,
                                           "device_name": None,
                                           "main_geometry": None,
                                           "advanced_geometry": None})

    def test_non_object_json_does_not_raise(self):
        settings.save(settings.MODE_PC_MIC, None)
        settings.settings_path().write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(settings.load(), {"mode": settings.MODE_PC_MIC,
                                           "device_name": None,
                                           "main_geometry": None,
                                           "advanced_geometry": None})

    def test_geometry_round_trip_accepts_negative_monitor_coordinates(self):
        settings.save(settings.MODE_SPEAKER, "Speakers", (520, 660, -1920, -120),
                      (480, 600, -1400, 80))
        saved = settings.load()
        self.assertEqual(saved["main_geometry"], (520, 660, -1920, -120))
        self.assertEqual(saved["advanced_geometry"], (480, 600, -1400, 80))

    def test_invalid_geometry_uses_missing_value_default(self):
        settings.settings_path().parent.mkdir(parents=True, exist_ok=True)
        settings.settings_path().write_text(json.dumps({
            "mode": settings.MODE_PC_MIC, "device_name": None,
            "main_geometry": [0, 600, -100, 20],
            "advanced_geometry": ["bad", 600, 0, 0],
        }), encoding="utf-8")
        saved = settings.load()
        self.assertIsNone(saved["main_geometry"])
        self.assertIsNone(saved["advanced_geometry"])

    def test_blank_device_name_is_dropped(self):
        settings.save(settings.MODE_SPEAKER, "   ")
        self.assertIsNone(settings.load()["device_name"])

    def test_device_name_is_trimmed(self):
        settings.save(settings.MODE_SPEAKER, "  Speakers (Realtek)  ")
        self.assertEqual(settings.load()["device_name"], "Speakers (Realtek)")

    def test_no_temporary_file_left_behind(self):
        settings.save(settings.MODE_SPEAKER, "Speakers")
        leftovers = [p.name for p in Path(self.tmp.name).rglob("*.new")]
        self.assertEqual(leftovers, [])

    def test_korean_device_name_survives(self):
        settings.save(settings.MODE_SPEAKER, "스피커 (리얼텍)")
        self.assertEqual(settings.load()["device_name"], "스피커 (리얼텍)")

    def test_saved_name_and_mode_drive_the_selection(self):
        pool = devices.output_devices([SPEAKERS, HEADPHONES, CABLE])
        settings.save(settings.MODE_SPEAKER, HEADPHONES["name"])
        saved = settings.load()
        position = devices.pick_position([d for _, d in pool], saved["mode"],
                                         saved["device_name"])
        self.assertEqual(pool[position][1]["name"], HEADPHONES["name"])

    def test_pc_mic_mode_stays_on_the_cable_after_restart(self):
        pool = devices.output_devices([SPEAKERS, CABLE])
        settings.save(settings.MODE_PC_MIC, CABLE["name"])
        saved = settings.load()
        position = devices.pick_position([d for _, d in pool], saved["mode"],
                                         saved["device_name"])
        self.assertTrue(devices.is_cable_input(pool[position][1]))


if __name__ == "__main__":
    unittest.main()
