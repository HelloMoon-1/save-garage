import ipaddress
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'engine'), str(ROOT / 'vendor')]
import app
from poc import dt_source


class LocalIPv6Tests(unittest.TestCase):
    def setUp(self):
        self.sock = Mock()
        self.sock.getsockname.return_value = ('192.0.2.1', 1234)
        self.adapters = {
            'Wi-Fi': [SimpleNamespace(family=socket.AF_INET, address='192.0.2.1')],
            'VPN': [SimpleNamespace(family=socket.AF_INET6, address='fe80::1%9')],
        }

    def test_reconnect_after_enabling_ipv6_on_the_selected_adapter(self):
        with patch('psutil.net_if_addrs', return_value=self.adapters):
            with self.assertRaises(dt_source.LocalIPv6Unavailable) as failure:
                dt_source.local_link_local(self.sock)
            event = json.dumps({'issue': 'local_ipv6', 'adapter': failure.exception.adapter})
            self.assertEqual(app.upload_network_hint('[network] ' + event),
                             {'code': 'local_ipv6', 'adapter': 'Wi-Fi', 'platform': sys.platform})
            self.adapters['Wi-Fi'].append(SimpleNamespace(family=socket.AF_INET6, address='fe80::2%5'))
            self.assertEqual(dt_source.local_link_local(self.sock), ipaddress.IPv6Address('fe80::2').packed)

    def test_retry_uses_another_address_and_keeps_it_on_reconnect(self):
        adapters = {'Wi-Fi': ['192.0.2.1', 'fe80::4%5', 'fe80::2%5'], 'VPN': ['fe80::1%9']}
        self.sock.getpeername.return_value = ('192.0.2.2', 41234)
        attempts = {}
        with patch.object(dt_source, 'adapter_addresses', return_value=adapters):
            for retry, expected in [(0, 'fe80::2'), (1, 'fe80::4'), (None, 'fe80::4'), (2, 'fe80::2')]:
                self.assertEqual(dt_source.select_link_local(self.sock, attempts, retry),
                                 ipaddress.IPv6Address(expected).packed)
            self.sock.getpeername.return_value = ('192.0.2.3', 52345)
            self.assertEqual(dt_source.select_link_local(self.sock, attempts), ipaddress.IPv6Address('fe80::2').packed)

    def test_windows_fallback_without_psutil_uses_only_the_connected_adapter(self):
        rows = [{"InterfaceAlias": "VPN", "IPAddress": "fe80::1"},
                {"InterfaceAlias": "家庭网络", "IPAddress": "192.0.2.1"}]
        with patch.dict(sys.modules, psutil=None), patch.object(sys, 'platform', 'win32'), \
                patch.dict(dt_source.os.environ, SystemRoot='C:/Windows'), \
                patch.object(dt_source.subprocess, 'run') as query:
            query.return_value.stdout = json.dumps(rows)
            with self.assertRaises(dt_source.LocalIPv6Unavailable) as failure:
                dt_source.local_link_local(self.sock)
            self.assertEqual(failure.exception.adapter, '家庭网络')
            rows.append({"InterfaceAlias": "家庭网络", "IPAddress": "fe80::2%5"})
            query.return_value.stdout = json.dumps(rows)
            self.assertEqual(dt_source.local_link_local(self.sock), ipaddress.IPv6Address('fe80::2').packed)
            query.side_effect = OSError('unavailable')
            with self.assertRaisesRegex(ValueError, 'could not read Windows network adapters'):
                dt_source.local_link_local(self.sock)

    def upload_stages(self, lines, ended=True, error='upload_failed', count=1, logs=None, detail=None):
        with TemporaryDirectory() as directory, ExitStack() as stack:
            upload = Path(directory) / 'upload'
            upload.mkdir()
            records = [{'path': 'save' + str(i), 'size': 8} for i in range(count)]
            (upload / 'generated-upload-manifest.json').write_text(json.dumps({'1': {'files': records}}))
            state = {'session': directory, 'console': {'hostId': 'id', 'host': 'example', 'firmware': '0'},
                     'title': 'game', 'slots': [], 'user': {'name': 'example', 'id': '1'}, 'entryId': 1}
            stack.enter_context(patch.dict(app.STATE, state))
            stack.enter_context(patch.dict(app.JOB))
            for name in ('run_tool', 'backup_ready', 'prefix_path', 'relay', 'refused_key_request'):
                stack.enter_context(patch.object(app, name))
            def record(message):
                if logs is not None and not message.startswith('stage: '):
                    logs.append(message)
            stack.enter_context(patch.object(app, 'log', side_effect=record))
            stack.enter_context(patch.object(app.slotreuse, 'invalidate_group'))
            stack.enter_context(patch.object(app.time, 'sleep'))
            stack.enter_context(patch.object(app, 'spawn', return_value=SimpleNamespace(stdout=lines)))
            stages = stack.enter_context(patch.object(app, 'stage', wraps=app.stage))
            if ended:
                app.job_upload()
            else:
                with self.assertRaises(app.Fail) as failure:
                    app.job_upload()
                self.assertEqual(failure.exception.code, error)
                if detail is not None:
                    self.assertEqual(failure.exception.detail, detail)
                self.assertFalse((Path(directory) / 'uploaded').exists())
        return stages.call_args_list

    def test_power_diagnostics_distinguish_a_local_signal_from_a_sent_response(self):
        request = "[power] type 'power' to simulate the source console power button"
        signal = '[dt] power-button simulation signalled'
        sent = '[cmd] response complete cmd=0x91'
        lost = '[cmd] session ended: connection closed after 0/24 bytes'
        logs = []
        self.upload_stages([request, signal, lost], ended=False, logs=logs)
        self.assertEqual(logs, [app.UPLOAD_POWER_LOG[request], app.UPLOAD_POWER_LOG[signal],
                                'The control connection ended before the first file finished.'])
        logs.clear()
        self.upload_stages([request, signal, sent, "[data] connection from ('fe80::9', 54321, 0, 2)",
                            "[data] connection from ('fe80::9', 54322, 0, 2)",
                            'GFP5 file complete id=1 bytes=8 path=save0', 'response complete cmd=0xb3',
                            'response complete cmd=0x94'], logs=logs)
        self.assertEqual(logs, [*app.UPLOAD_POWER_LOG.values(), '[data] connection from the PS5 over IPv6'])

    def test_empty_control_close_waits_without_prompting_to_delete(self):
        close = '[cmd] response complete cmd=0x94'
        calls = self.upload_stages([close], ended=False)
        self.assertEqual(calls[-1].args, ('waiting_console',))
        self.assertEqual(calls[-1].kwargs, {'hint': 'upload_no_files_yet'})

    def test_empty_finished_session_still_prompts_retry(self):
        stages = self.upload_stages(['response complete cmd=0xb3', 'response complete cmd=0x94'], ended=False)
        self.assertEqual(stages[-1].kwargs.get('hint'), 'upload_no_files_yet')

    def test_reconnect_after_finished_files_keeps_receipts(self):
        stages = self.upload_stages(['GFP5 file complete id=1 bytes=8 path=save0',
                                    'response complete cmd=0xb3', '[tcp] connection from console',
                                    'response complete cmd=0x94'])
        self.assertEqual(stages[-1].args, ('uploaded',))

    def test_file_activity_clears_empty_close_hint_on_retry(self):
        lines = ['[cmd] response complete cmd=0x94', '[data] GFP5 id=1 type=0 path=save size=8',
                 '[data] GFP5 file complete id=1 bytes=8 path=save0', '[cmd] response complete cmd=0xb3',
                 '[cmd] response complete cmd=0x94']
        calls = self.upload_stages(lines)
        self.assertTrue(any(c.args == ('transferring',) and c.kwargs == {'hint': None} for c in calls))
        self.assertEqual(calls[-1].args, ('uploaded',))

    def test_repeated_control_disconnects_then_data_connection(self):
        retry = ['[tcp] connection from console', '[compat] the PS5 asked for the newer console info',
                 '[cmd] session ended: connection closed after 0/24 bytes']
        lines = retry * 2 + ['[cmd] response complete cmd=0x94', '[data] connection from console'] + retry * 2
        lines += ['GFP5 file complete id=1 bytes=8 path=save0', 'response complete cmd=0xb3', 'response complete cmd=0x94']
        calls = self.upload_stages(lines)
        warnings = [i for i, call in enumerate(calls) if isinstance(call.kwargs.get('hint'), dict)
                    and call.kwargs['hint'].get('code') == 'ipv6_data_unreached']
        self.assertEqual(len(warnings), 1)
        self.assertFalse(any(call.kwargs.get('hint') == 'upload_no_files_yet' for call in calls))
        self.assertTrue(any(call.args == ('console_connected',) and call.kwargs == {'hint': None}
                            for call in calls[warnings[0]+1:]))
        self.assertEqual(calls[-1].args, ('uploaded',))

    def test_duplicate_completion_cannot_cover_a_missing_slot(self):
        complete = 'GFP5 file complete id=1 bytes=8 path=save0'
        self.upload_stages([complete, complete, 'response complete cmd=0xb3', 'response complete cmd=0x94'],
                           ended=False, error='upload_incomplete', count=2, detail='1/2 · save1')

    def test_short_file_cannot_complete_transfer(self):
        self.upload_stages(['GFP5 file complete id=1 bytes=7 path=save0'], ended=False, error='upload_incomplete', detail='save0')

    def test_complete_close_skips_waiting_for_receipts(self):
        stages = self.upload_stages(['GFP5 file complete id=1 bytes=8 path=save0',
                                     'response complete cmd=0xb3', 'response complete cmd=0x94'])
        self.assertNotIn(('waiting_receipts',), [call.args for call in stages])
        self.assertEqual(stages[-1].args, ('uploaded',))

    def test_first_receipt_after_empty_close_clears_hint(self):
        stages = self.upload_stages(['response complete cmd=0x94', 'GFP5 file complete id=1 bytes=8 path=save0',
                                     'response complete cmd=0xb3'])
        empty = next(i for i, call in enumerate(stages) if call.kwargs.get('hint') == 'upload_no_files_yet')
        self.assertEqual(stages[empty + 1].args, ('transferring',))
        self.assertEqual(stages[empty + 1].kwargs, {'hint': None})

    def test_final_file_can_be_logged_after_control_closes(self):
        calls = self.upload_stages(['GFP5 file complete id=1 bytes=8 path=save0',
                                    'response complete cmd=0xb3', 'response complete cmd=0x94',
                                    'GFP5 file complete id=1 bytes=8 path=save1'], count=2)
        self.assertEqual(calls[-1].args, ('uploaded',))

    def test_retry_after_partial_transfer_verifies_a_fresh_manifest(self):
        first = ['GFP5 file complete id=1 bytes=8 path=save0', 'response complete cmd=0x94',
                 '[tcp] connection from console']
        last = ['GFP5 file complete id=1 bytes=8 path=save1', 'response complete cmd=0xb3',
                'response complete cmd=0x94']
        self.upload_stages(first + last, ended=False, error='upload_incomplete', count=2)
        calls = self.upload_stages(first + [first[0]] + last, count=2)
        self.assertEqual(calls[-1].args, ('uploaded',))

    def test_eof_before_console_close_preserves_retry(self):
        self.upload_stages(['GFP5 file complete id=1 bytes=8 path=save0', 'response complete cmd=0xb3'],
                           ended=False, error='upload_incomplete')

    def test_unknown_interface_and_unrelated_messages(self):
        with patch('psutil.net_if_addrs', return_value={}):
            with self.assertRaises(dt_source.LocalIPv6Unavailable) as failure:
                dt_source.local_link_local(self.sock)
            self.assertIsNone(failure.exception.adapter)
        for line in ('[cmd] session ended: timed out', '[network] invalid', '[network] {}'):
            self.assertIsNone(app.upload_network_hint(line))
