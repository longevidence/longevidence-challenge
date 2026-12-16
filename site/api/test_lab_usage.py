"""Usage accounting only sees public task labels, provider counters and final messages."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from test_team import sandbox, worker


class MeterTests(unittest.TestCase):
    def test_summary_formats(self):
        for cli, obj, total in [
                ('claude',dict(result='answer',usage=dict(input_tokens=10,output_tokens=3,
                    cache_creation_input_tokens=4,cache_read_input_tokens=5)),22),
                ('agy',dict(response='answer',usage=dict(total_tokens=13,cache_read_tokens=5)),18)]:
            self.assertEqual(worker.agent_reply(cli,json.dumps(obj)),('answer',total,5))
        events=[dict(type='text',part=dict(text='answer')),dict(type='step_finish',
            part=dict(tokens=dict(input=3,output=5,cache=dict(read=2,write=1))))]
        self.assertEqual(worker.agent_reply('opencode','\n'.join(map(json.dumps,events))),('answer\n',11,2))

    def test_concurrent_sessions_and_reset(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(worker.LAB_TEAM,task='T-18',question='title'):
            path=Path(d)/'codex/.longevidence/pocket-lab.usage'
            meter=worker.Usage(path)
            reset=time.time()+3600
            def sample(left, until=reset):
                meter.sample(dict(checked_at=time.time(), windows={'weekly':dict(remaining_percent=left,resets_at=until)}))
            sample(90)
            lead=meter.start(0)
            helper=meter.start(1)
            sample(88)
            meter.finish(helper,100,20,False)
            sample(87)
            meter.finish(lead,500,130,False)
            rows=sandbox.usage_report(Path(d))[0]['runs']
            self.assertEqual([r['drop']['weekly'] for r in rows],[2,3])
            self.assertEqual(rows[0]['parent'],rows[1]['parent'])
            self.assertEqual(sum(r['tokens'] for r in rows),600)
            meter=worker.Usage(path)
            sample(87)
            lead=meter.start(0)
            sample(77,reset+3600)
            meter.finish(lead,0,0,True)
            self.assertEqual(lead['drop'],{})
            self.assertEqual(len(meter.runs),3)

    def test_codex_protocol_keeps_tools_out_of_submission(self):
        raw='\n'.join(map(json.dumps,[
            {'type':'item.completed','item':{'type':'command_execution','aggregated_output':'secret'}},
            {'type':'item.completed','item':{'type':'agent_message','text':'{"result":{}}'}},
            {'type':'turn.completed','usage':{'input_tokens':100,'cached_input_tokens':33,'output_tokens':7}}
        ]))
        with tempfile.TemporaryDirectory() as d, patch.dict(worker.LAB_TEAM, task='T-2'):
            path=Path(d)/'usage'
            def quota():
                return dict(can_start=True)
            quota.meter=worker.Usage(path)
            with patch.object(worker.subprocess,'Popen') as launch:
                proc=launch.return_value
                proc.communicate.return_value=(raw.encode(),b'')
                proc.returncode=0
                result=worker.run_agent(['codex','exec','-'],'prompt',30,d,quota,{})
                self.assertIn('--json',launch.call_args.args[0])
            self.assertEqual(result,'{"result":{}}')
            self.assertNotIn('secret',path.read_text())
            self.assertEqual(quota.meter.runs[0]['tokens'],107)
            self.assertEqual(quota.meter.runs[0]['cached'],33)

    def test_percentage_estimate_counts_overlapping_usage_once(self):
        reset = time.time()+3600
        def row(start,end,parent,tokens,drop,period=reset):
            return dict(start=start,end=end,parent=parent,assistant=int(parent!=start),tokens=tokens,
                        slot=1,partial=False,plan='prolite',before={'weekly':[91,period]},drop={'weekly':drop})
        report=dict(plan='prolite', windows={'weekly':[90,reset]},runs=[
            row(1,10,1,400,1),row(2,7,1,100,1),row(3,12,3,200,1),
            row(13,15,13,300,0),row(16,18,16,500,1,reset-604800)])
        sandbox.estimate_shares(report)
        self.assertEqual(report['calibration']['weekly'],dict(points=1,tokens=1000,runs=3))
        self.assertEqual([r['estimate']['weekly'] for r in report['runs'][:4]],[.4,.1,.2,.3])
        self.assertNotIn('estimate',report['runs'][-1])

    def test_flat_meter_waits_for_evidence(self):
        reset=time.time()+3600
        report=dict(windows={'weekly':[91,reset]},runs=[dict(start=1,end=2,parent=1,assistant=0,
            tokens=300,slot=1,partial=False,plan=None,before={'weekly':[91,reset]},drop={'weekly':0})])
        sandbox.estimate_shares(report)
        self.assertFalse(report['calibration'])
        self.assertNotIn('estimate',report['runs'][0])
