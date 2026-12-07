import io
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import app
import garlic
from test_retry_decrypt import CONSOLE, request


class SaveRetry(unittest.TestCase):
    def test_only_manual_retry_contacts_service_during_cooldown(self):
        client = garlic.Garlic('https://example.invalid', 'x' * 32, '')
        client.limited_until = time.monotonic() + 3600
        with patch.object(client, '_curl', return_value=(429, {'retry-after': '120'}, b'')) as request:
            with self.assertRaises(garlic.RateLimited):
                client._submit({'operation': 'encrypt'}, 'save.zip', 'workspace.zip')
            request.assert_not_called()
            with self.assertRaises(garlic.RateLimited) as caught:
                client._submit({'operation': 'encrypt'}, 'save.zip', 'workspace.zip', manual_retry=True)
            request.assert_called_once()
            self.assertEqual(caught.exception.retry_after, 120)

    def test_retry_button_applies_to_the_last_failed_slot_once(self):
        name = 'sdimg_SAVEDATASARC0005'
        state = {'console': CONSOLE, 'session': '/example', 'selectionId': 'selected', 'localEdit': False,
                 'slots': [{'file': name}]}
        body = {'slot': name, 'selectionId': 'selected', 'retryOf': 7}
        def start(kind, fn):
            fn()
            app.JOB.update(id=8, status='running')
            return 8
        with patch.dict(app.STATE, state), patch.dict(app.JOB, id=7, status='error', kind='patch',
                error={'code': 'garlic_rate_limited'}), patch.object(app.G, 'key', 'k' * 32), \
                patch.dict(app.SERVICE_SLOTS, {name: {'operation': 'encrypt', 'status': 'rate_limited'}}, clear=True), \
                patch.object(app, 'start_job', side_effect=start), patch.object(app, 'job_patch') as save:
            self.assertEqual(request('POST', '/api/patch', dict(body, slot='another'))[0], 409)
            self.assertEqual(request('POST', '/api/patch', body), (200, {'job': 8}))
            self.assertEqual(request('POST', '/api/patch', body)[0], 409)
            save.assert_called_once()
            self.assertTrue(save.call_args.kwargs['manual_retry'])

    def test_accepted_job_reused_after_poll_is_limited(self):
        client = garlic.Garlic('https://example.invalid', 'x' * 32, '')
        name = 'sdimg_SAVEDATASARC0005'
        slot = {'file': name, 'account': 'a' * 16}
        image = b'packed' * 1024
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr(name, image)
        responses = [(200, {}, b'{"job_id":"accepted-1","status":"queued"}'),
                     (429, {'retry-after': '3600'}, b''),
                     (200, {}, b'{"status":"done"}')]
        with tempfile.TemporaryDirectory() as folder:
            sess = Path(folder)
            mod = sess / 'mod' / name
            mod.mkdir(parents=True)
            (mod / 'SARC0005').write_bytes(b'test edit')
            def result(_, path):
                Path(path).write_bytes(data.getvalue())
            with patch.object(app, 'G', client), patch.object(app, 'console_dir', return_value=sess), \
                    patch.dict(app.STATE, user={'id': '00000001'}, title='PPSA01547', entryId=1), \
                    patch.dict(app.JOB, log=[]), patch.dict(app.SERVICE_SLOTS, clear=True), \
                    patch.object(client, '_curl', side_effect=responses) as request, \
                    patch.object(client, '_result', side_effect=result) as download, patch.object(app, 'run_tool'):
                with self.assertRaises(garlic.RateLimited):
                    app.encrypt_and_import(sess, slot, mod)
                out = app.encrypt_and_import(sess, slot, mod, manual_retry=True)
                self.assertEqual(out.read_bytes(), image)
                calls = [c.args[0] for c in request.call_args_list]
                self.assertEqual(sum('POST' in args for args in calls), 1)
                self.assertEqual(calls[1], calls[2])
                self.assertIn('accepted-1', calls[2][0])
                self.assertEqual(download.call_args.args[0], 'accepted-1')
                self.assertFalse((sess / 'enc' / (name + '.job.json')).exists())
