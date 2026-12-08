from datetime import date,datetime,timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from time_partner.shared import time_store as db
from time_partner.planner import time_schedule as schedule
from time_partner.agent import time_agent as agent

class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.p=patch.object(db,'ROOT',Path(self.temp.name));self.p.start();db.initialize()
    def tearDown(self):self.p.stop();self.temp.cleanup()
    def test_actual_plan_draft_confirmation_and_completion_views(self):
        day=db.now().date()+timedelta(days=1)
        ids=db.add_tasks([dict(goal_id='user-goal-1',title='隔离测试邮件',outcome='提交',estimate=30,priority=1)])
        pid,_=agent.draft_plan(day,'19:00-20:00',ids,buffer=0)
        self.assertEqual(schedule.records(day,day),[])
        self.assertEqual(len(schedule.records(day,day,True)),1)
        agent.confirm_plan(pid)
        records=schedule.records(day,day);self.assertEqual(len(records),1)
        rows=schedule.segments(records,day,day)
        self.assertEqual(rows[0]['开始'],1140);self.assertEqual(rows[0]['结束'],1170)
        self.assertEqual(rows[0]['状态'],'已确认')
        with db.connect() as c:c.execute("UPDATE tasks SET status='done' WHERE id=?",(ids[0],))
        self.assertEqual(schedule.segments(schedule.records(day,day),day,day)[0]['状态'],'已完成')
        app=AppTest.from_string('from time_partner.planner import time_schedule as s\ns.render()',default_timeout=20).run()
        self.assertFalse(app.exception)
        for mode in schedule.VIEWS:
            app.selectbox(key='schedule-view').set_value(mode).run();self.assertFalse(app.exception)
        self.assertEqual(db.meta('schedule_view'),'任务清单')
        with db.connect() as c:c.execute("UPDATE plans SET state='superseded' WHERE id=?",(pid,))
        self.assertEqual(schedule.records(day,day,True),[])
    def test_week_bounds_timezone_midnight_and_empty_grid(self):
        first,last=schedule.span(date(2026,12,2),'周时间表')
        self.assertEqual((first,last),(date(2026,11,30),date(2026,12,6)))
        blocks=[{'title':'跨午夜','start_at':'2026-12-02T15:30:00+00:00','end_at':'2026-12-02T16:30:00+00:00'}]
        rows=schedule.segments(blocks,first,last)
        self.assertEqual([(r['日期'],r['开始'],r['结束']) for r in rows],[('2026-12-02',1410,1440),('2026-12-03',0,30)])
        schedule.calendar_chart(rows,first,last).to_dict()
        schedule.calendar_chart([],first,last).to_dict()

    def test_equal_priority_preserves_planned_order(self):
        day=db.now().date()+timedelta(days=1)
        titles=['邮件写作','口语练习','复盘']
        ids=db.add_tasks([dict(goal_id='user-goal-1',title=t,outcome='完成',estimate=15,priority=2) for t in titles])
        pid,_=agent.draft_plan(day,'19:00-21:00',ids,buffer=0)
        self.assertEqual([b['title'] for b in db.rows('blocks','WHERE plan_id=? ORDER BY start_at',(pid,))],titles)

if __name__=='__main__':unittest.main()
