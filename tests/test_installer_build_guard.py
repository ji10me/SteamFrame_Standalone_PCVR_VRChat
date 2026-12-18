from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

from installer import frame_setup as setup

GIB=1024**3
ZONE='cpu4-bottom-thermal'


class Child:
    pid=12345
    returncode=None
    def __init__(self,polls=4):self.polls=polls
    def poll(self):
        self.polls-=1
        if self.polls<=0:self.returncode=0
        return self.returncode
    def wait(self,timeout):self.returncode=-15;return self.returncode


def samples(*temps):
    """Temperatures, or (temperature, free RAM) pairs, one per sensor read."""
    return [(t,4*GIB,ZONE) if not isinstance(t,tuple) else (*t,ZONE) for t in temps]


class BuildGuardTests(unittest.TestCase):
    def test_each_limit_has_a_distinct_reason_and_numeric_context(self):
        for args,reason in [((95,4*GIB,10*GIB,1,10),'温度上限'),
                            ((60,GIB-1,10*GIB,1,10),'空きRAM不足'),
                            ((60,4*GIB,100,1,10),'空き容量不足'),
                            ((60,4*GIB,10*GIB,11,10),'作業時間の上限')]:
            message=setup.resource_error(*args,'build-fex',zone=ZONE)
            self.assertIn(reason,message)
            for field in ['温度=','空きRAM=','空き容量=','作業時間=']:self.assertIn(field,message)
        self.assertIn(ZONE,setup.resource_error(95,4*GIB,10*GIB,1,10,'copy-proton',zone=ZONE))
        self.assertIsNone(setup.resource_error(94.9,GIB,512*1024**2,10,10,'build-fex'))

    def test_temperature_must_hold_at_the_limit_before_stopping(self):
        self.assertIsNone(setup.resource_error(99,4*GIB,10*GIB,1,10,'copy-proton',hot_for=2.9))
        self.assertIn('温度上限95℃（3秒継続）',setup.resource_error(95,4*GIB,10*GIB,1,10,'copy-proton',hot_for=3))

    def run_build(self,temps,*,label='build-fex',polls=4,timeout=7200,sleep_step=None):
        child=Child(polls);now=[0];signals=[];messages=[]
        def sleep(seconds):now[0]+=sleep_step if sleep_step is not None else seconds
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(setup,'sensors',side_effect=samples(*temps)), \
             patch.object(setup.shutil,'disk_usage',return_value=type('Disk',(),{'free':10*GIB})()), \
             patch.object(setup.subprocess,'Popen',return_value=child), \
             patch.object(setup.os,'killpg',side_effect=lambda p,s:signals.append((p,s))), \
             patch.object(setup.time,'monotonic',side_effect=lambda:now[0]), \
             patch.object(setup.time,'sleep',side_effect=sleep), \
             patch.object(setup,'emit',side_effect=lambda *a:messages.append(a)):
            try:
                setup.run(['synthetic-build'],Path(tmp),label,timeout=timeout)
            except Exception as error:
                return error,signals,messages
        return None,signals,messages

    def test_single_hot_sample_neither_pauses_nor_stops(self):
        # Issue #1: one core spiking past 95℃ for a sample aborted the whole installation.
        error,signals,_=self.run_build([78,97,80,78],label='copy-proton',polls=4)
        self.assertIsNone(error)
        self.assertEqual(signals,[])

    def test_any_step_pauses_after_92_holds_and_resumes_at_85(self):
        error,signals,messages=self.run_build([78]+[93]*7+[89,85],label='copy-proton',polls=10)
        self.assertIsNone(error)
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGCONT)])
        self.assertTrue(any(stage=='cooling' and 'copy-proton' in msg and ZONE in msg for stage,msg in messages))
        self.assertTrue(any('再開' in msg for stage,msg in messages))

    def test_repeated_pause_cycles_are_announced_once(self):
        error,signals,messages=self.run_build([78]+([93]*7+[85])*3,polls=25)
        self.assertIsNone(error)
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGCONT)]*3)
        self.assertEqual([stage for stage,_ in messages],['cooling','build-fex'])

    def test_95_held_for_3_seconds_stops_the_step(self):
        error,signals,_=self.run_build([78]+[95]*20,polls=30)
        self.assertIn('温度上限95℃',str(error))
        self.assertIn(ZONE,str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGTERM),(Child.pid,signal.SIGCONT)])

    def test_low_memory_while_paused_terminates_and_unstops_own_group(self):
        error,signals,_=self.run_build([78]+[93]*7+[(90,GIB-1)],polls=11)
        self.assertIn('空きRAM不足',str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGTERM),(Child.pid,signal.SIGCONT)])

    def test_cooling_is_not_charged_to_active_build_timeout(self):
        error,signals,_=self.run_build([78,93,93,85],polls=4,timeout=6,sleep_step=5)
        self.assertIsNone(error)
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGCONT)])

    def test_cooling_has_a_finite_total_budget(self):
        error,signals,_=self.run_build([78,93,93,90],polls=10,sleep_step=901)
        self.assertIn('温度調整が合計15分',str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGSTOP),(Child.pid,signal.SIGTERM),(Child.pid,signal.SIGCONT)])

    def test_hot_start_waits_before_creating_the_child(self):
        error,signals,messages=self.run_build([97,85,74],polls=2)
        self.assertIsNone(error)
        self.assertEqual(signals,[])
        self.assertTrue(any('開始前' in msg for stage,msg in messages))

    def test_hot_start_that_stays_at_the_limit_stops(self):
        error,signals,_=self.run_build([97]*6)
        self.assertIn('温度上限95℃',str(error))
        self.assertEqual(signals,[])

    def test_active_timeout_still_stops_build(self):
        error,signals,_=self.run_build([78,78,78],sleep_step=2,timeout=1)
        self.assertIn('作業時間の上限',str(error))
        self.assertEqual(signals,[(Child.pid,signal.SIGTERM)])


class SensorTests(unittest.TestCase):
    def test_reads_hottest_cpu_or_gpu_zone_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i,(name,milli) in enumerate([('cpu4-bottom-thermal',86000),('gpuss-0-thermal',88500),
                                              ('pm8550-thermal',99000),('camera0-thermal',98000)]):
                (root/f'thermal_zone{i}').mkdir()
                (root/f'thermal_zone{i}/type').write_text(name+'\n')
                (root/f'thermal_zone{i}/temp').write_text(str(milli)+'\n')
            temp,mem,zone=setup.sensors(root)
        self.assertEqual((temp,zone),(88.5,'gpuss-0-thermal'))
        self.assertGreater(mem,0)

    def test_missing_cpu_and_gpu_zones_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'thermal_zone0').mkdir()
            (Path(tmp)/'thermal_zone0/type').write_text('pm8550-thermal\n')
            (Path(tmp)/'thermal_zone0/temp').write_text('40000\n')
            with self.assertRaises(RuntimeError):setup.sensors(Path(tmp))
