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

    def test_log_records_transitions_once_and_keeps_deleted_program_name(self):
        self.scheduler.reconcile()
        self.scheduler.reconcile()
        started = [e for e in self.scheduler.event_log.events if e['event'] == 'program_started']
        self.assertEqual(len(started), 2)
        self.scheduler.delete_program(1)
        self.scheduler.reconcile()
        stopped = self.scheduler.event_log.events[-1]
        self.assertEqual(stopped['event'], 'program_stopped')
        self.assertEqual(stopped['program_id'], 1)
        self.assertEqual(stopped['pin'], 'zona1')
        self.assertEqual(stopped['recorded_at'], '2026-11-09T10:00:00')
        self.assertEqual(stopped['timezone_offset_seconds'], -10800)

    def test_pause_reason_and_resume_are_logged(self):
        self.scheduler.reconcile()
        self.scheduler.set_irrigation_enabled(False)
        self.assertEqual(self.scheduler.event_log.events[-2]['event'], 'irrigation_disabled')
        self.assertEqual(self.scheduler.event_log.events[-1]['reason'], 'irrigation_disabled')
        self.scheduler.set_irrigation_enabled(True)
        self.assertEqual(self.scheduler.event_log.events[-1]['event'], 'program_started')

    def test_overlap_logs_each_window_without_turning_pin_off_early(self):
        self.scheduler.create_program(dict(pin='zona1', days=[0], periods=[dict(start='09:30', end='12:00')]))
        self.scheduler.reconcile()
        self.device.reset_mock()
        with patch('programs.now_local', return_value=(2026, 11, 9, 11, 30, 0, 0, 0)):
            self.scheduler.reconcile()
        self.assertNotIn(unittest.mock.call('zona1'), self.device.off.call_args_list)
        self.assertEqual(self.scheduler.pin_ref_counts['zona1'], 1)

    def test_event_write_error_does_not_interrupt_irrigation(self):
        with patch('programs.os.rename', side_effect=OSError('full disk')):
            self.scheduler.reconcile()
        self.assertEqual(len(self.scheduler.active_windows), 2)
        self.assertIsNotNone(self.scheduler.event_log.error)

    def test_failed_relay_does_not_log_success(self):
        self.device.on.side_effect = OSError('relay failure')
        with self.assertRaises(OSError):
            self.scheduler.reconcile()
        self.assertFalse(self.scheduler.active_windows)
        self.assertFalse(self.scheduler.pin_ref_counts)
        self.assertFalse(any(e['event'] == 'program_started' for e in self.scheduler.event_log.events))
