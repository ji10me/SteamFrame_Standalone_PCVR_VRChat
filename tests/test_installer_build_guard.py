from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

from installer import frame_setup as setup

GIB=1024**3


class Child:
    pid=12345
    returncode=None
    def __init__(self,polls=4):self.polls=polls
    def poll(self):
        self.polls-=1
        if self.polls<=0:self.returncode=0
        return self.returncode
    def wait(self,timeout):self.returncode=-15;return self.returncode


class BuildGuardTests(unittest.TestCase):
    def test_each_limit_has_a_distinct_reason_and_numeric_context(self):
        for args,reason in [((95,4*GIB,10*GIB,1,10),'温度上限'),
                            ((60,GIB-1,10*GIB,1,10),'空きRAM不足'),
                            ((60,4*GIB,100,1,10),'空き容量不足'),
                            ((60,4*GIB,10*GIB,11,10),'作業時間の上限')]:
            message=setup.resource_error(*args,'build-fex')
            self.assertIn(reason,message)
            for field in ['温度=','空きRAM=','空き容量=','作業時間=']:self.assertIn(field,message)
        self.assertIsNone(setup.resource_error(94.9,GIB,512*1024**2,10,10,'build-fex'))

    def run_build(self,samples,*,polls=4,timeout=7200,sleep_step=None):
        child=Child(polls);now=[0];signals=[]
        def sleep(seconds):now[0]+=sleep_step if sleep_step is not None else seconds
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(setup,'sensors',side_effect=samples), \
             patch.object(setup.shutil,'disk_usage',return_value=type('Disk',(),{'free':10*GIB})()), \
             patch.object(setup.subprocess,'Popen',return_value=child), \
             patch.object(setup.os,'killpg',side_effect=lambda p,s:signals.append((p,s))), \
             patch.object(setup.time,'monotonic',side_effect=lambda:now[0]), \
             patch.object(setup.time,'sleep',side_effect=sleep), \
             patch.object(setup,'emit'):
            try:
                setup.run(['synthetic-build'],Path(tmp),'build-fex',timeout=timeout)
            except Exception as error:
                return error,signals
        return None,signals

    def test_95_degree_hard_stop_is_preserved(self):
        error,signals=self.run_build([(78,4*GIB),(95,4*GIB)])
        self.assertIn('温度上限95℃',str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGTERM)])

    def test_active_timeout_still_stops_build(self):
        error,signals=self.run_build([(78,4*GIB),(78,4*GIB),(78,4*GIB)],sleep_step=2,timeout=1)
        self.assertIn('作業時間の上限',str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGTERM)])
