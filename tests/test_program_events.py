import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import program_events

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'esp32'))
from programs import ProgramEventLog


class ProgramEventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'program_events.json'

    def test_firmware_retention_restart_and_invalid_clock(self):
        with patch('programs.now_local', return_value=(2000, 1, 1, 0, 0, 0, 0, 0)):
            log = ProgramEventLog(str(self.path), -10800, max_entries=3)
            for _ in range(5):
                log.record('scheduler_started')
        self.assertEqual([e['id'] for e in log.events], [3, 4, 5])
        self.assertIsNone(log.events[0]['recorded_at'])
        restored = ProgramEventLog(str(self.path), -10800)
        self.assertEqual(restored.stream, log.stream)
        restored.record('scheduler_started')
        self.assertEqual(restored.events[-1]['id'], 6)

    def test_firmware_caps_bytes_and_preserves_file_on_failed_write(self):
        log = ProgramEventLog(str(self.path), -10800)
        for _ in range(100):
            log.record('program_started', label='🌧' * 80)
        self.assertLessEqual(self.path.stat().st_size, 32768)
        before = self.path.read_bytes()
        with patch('programs.os.rename', side_effect=OSError('disk failure')):
            log.record('program_stopped')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIsNotNone(log.error)

    def test_archive_deduplication_gaps_retention_and_new_stream(self):
        store = program_events.ProgramEventStore(self.path, max_entries=3)
        payload = dict(stream='original', events=[dict(id=i, event='program_started') for i in (4, 5)])
        store.merge('test', payload)
        with patch('app.program_events.os.replace', side_effect=AssertionError('no changes to save')):
            store.merge('test', payload)
        self.assertEqual(len(store.get('test')['events']), 2)
        self.assertEqual(store.get('test')['missing_events'], 3)
        store.merge('test', dict(stream='original', events=[dict(id=6)]))
        store.merge('test', dict(stream='new', events=[dict(id=1)]))
        archive = program_events.ProgramEventStore(self.path).get('test')
        self.assertEqual([e['id'] for e in archive['events']], [5, 6, 1])
        self.assertEqual(archive['events'][-1]['stream'], 'new')

    def test_corrupt_archive_is_not_overwritten(self):
        self.path.write_text('invalid')
        with self.assertRaises(ValueError):
            program_events.ProgramEventStore(self.path).merge('test', dict(stream='test', events=[]))
        self.assertEqual(self.path.read_text(), 'invalid')

    def test_endpoint_sync_and_offline_cached_history(self):
        app = FastAPI()
        app.include_router(program_events.router)
        client = TestClient(app)  # No lifespan/startup: never contact real devices.
        archive = program_events.ProgramEventStore(self.path)
        device = dict(name='test', base_url='http://esp32', api_key='', enabled=True)
        original_client = httpx.AsyncClient
        with patch.object(program_events, 'event_store', archive), \
                patch.object(program_events.store, 'get_device', return_value=device):
            content = json.dumps({'stream': 'test', 'events': [dict(id=1, event='program_started')]}).encode()
            def serve(request):
                self.assertEqual(request.url.port, 81)
                self.assertEqual(request.url.path, '/files/program_events.json')
                return httpx.Response(200, content=content, headers={
                    'X-Content-SHA256': hashlib.sha256(content).hexdigest(),
                })
            transport = httpx.MockTransport(serve)
            with patch('app.files_api.httpx.AsyncClient', side_effect=lambda **kw: original_client(transport=transport, **kw)):
                response = client.get('/devices/test/program-events')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()['events']), 1)
            with patch.object(program_events, 'sync_program_events', side_effect=RuntimeError('offline')):
                response = client.get('/devices/test/program-events')
            self.assertEqual(response.json()['sync_error'], 'offline')
            self.assertEqual(len(response.json()['events']), 1)
            self.assertEqual(len(json.loads(self.path.read_text())['test']['events']), 1)
