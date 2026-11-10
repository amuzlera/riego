import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'esp32'))
from programs import WeeklyProgramScheduler


class ProgramPauseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'programs.json')
        self.device = Mock()
        self.scheduler = WeeklyProgramScheduler(self.device, self.path)
        self.clock = patch('programs.now_local', return_value=(2026, 11, 9, 10, 0, 0, 0, 0))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        plausible = patch('programs.local_time_is_plausible', return_value=True)
        plausible.start()
        self.addCleanup(plausible.stop)
        for pin in ('zona1', 'zona6'):
            self.scheduler.create_program(dict(pin=pin, days=[0], periods=[dict(start='09:00', end='11:00')]))

    def test_pause_stops_irrigation_keeps_lights_and_programs(self):
        original = self.scheduler.list_programs()
        self.scheduler.reconcile()
        self.device.reset_mock()
        self.scheduler.set_irrigation_enabled(False)
        self.device.off.assert_called_once_with('zona1')
        self.assertEqual(self.scheduler.list_programs(), original)
        self.assertEqual([v['pin'] for v in self.scheduler.active_programs().values()], ['zona6'])
        self.device.reset_mock()
        self.scheduler.reconcile()
        self.device.on.assert_not_called()
        self.scheduler.set_irrigation_enabled(True)
        self.device.on.assert_called_once_with('zona1')

    def test_pause_survives_restart_and_program_edits(self):
        self.scheduler.set_irrigation_enabled(False)
        self.scheduler.update_program(1, {'label': 'Nuevo nombre'})
        restored = WeeklyProgramScheduler(self.device, self.path)
        self.assertFalse(restored.irrigation_enabled)
        self.device.reset_mock()
        restored.reconcile()
        self.device.on.assert_called_once_with('zona6')

    def test_pause_stops_active_irrigation_without_clock(self):
        self.scheduler.reconcile()
        self.device.reset_mock()
        with patch('programs.local_time_is_plausible', return_value=False):
            self.scheduler.set_irrigation_enabled(False)
        self.device.off.assert_called_once_with('zona1')

    def test_invalid_value_and_failed_save_preserve_state(self):
        with self.assertRaises(ValueError):
            self.scheduler.set_irrigation_enabled('false')
        with patch.object(self.scheduler, '_save_to_disk', side_effect=OSError):
            with self.assertRaises(OSError):
                self.scheduler.set_irrigation_enabled(False)
        self.assertTrue(self.scheduler.irrigation_enabled)

    def test_old_file_defaults_to_enabled(self):
        restored = WeeklyProgramScheduler(self.device, self.path)
        self.assertTrue(restored.irrigation_enabled)
