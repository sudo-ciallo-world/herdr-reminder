import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class EndTest(BaseException):
    pass


class Delivery(unittest.TestCase):
    def run_ticks(self, frames, fail_feed=False):
        mod = runpy.run_path(str(Path(__file__).with_name('reminder.pyw')))['run'].__globals__
        rpc, alerts = Mock(), []
        iterator=iter(frames)
        def call(method,*args):
            if method=='notification.show':
                alerts.append(args[0]['body'])
                return {}
            try: return {'agents': next(iterator)}
            except StopIteration: raise EndTest
        rpc.call=call
        with tempfile.TemporaryDirectory() as d:
            mod.update(single_instance=lambda:True, PID=Path(d)/'pid', SOUND_DIR=Path(d),
                       herdr_pipe=rpc, window_alert=Mock(), winsound=Mock(), log=Mock(),
                       time=Mock(time=lambda:10000), write_feed=Mock(side_effect=OSError if fail_feed else None))
            with self.assertRaises(EndTest): mod['run']()
        return alerts

    def test_failed_feed_does_not_repeat_desktop_delivery(self):
        def frame(status): return [dict(pane_id=n, terminal_id=n, agent_status=status) for n in ('a','b')]
        self.assertEqual(len(self.run_ticks([frame('working'),frame('done'),frame('done')],True)),1)

    def test_replacement_does_not_inherit_pending(self):
        def f(a,b,term='ta'):
            return [dict(pane_id='a',terminal_id=term,agent_status=a),
                    dict(pane_id='b',terminal_id='tb',agent_status=b)]
        alerts=self.run_ticks([f('working','working'),f('done','working'),f('done','done','new')])
        self.assertFalse(alerts)
