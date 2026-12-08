import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import timedelta
from time_partner.shared import time_store as db
from time_partner.knowledge import time_knowledge as knowledge
from time_partner.agent import time_agent as agent
from tests import test_time_conversation as fixtures
from tests.test_time_conversation import activity


class KnowledgeTests(unittest.TestCase):
    def test_category_filter_applies_before_ranking_and_excerpt_stays_in_file(self):
        with tempfile.TemporaryDirectory() as tmp,db.isolated_database(tmp):
            db.initialize()
            a=db.import_document('LMI原文.txt','书面目标 时间投入 优先级 反馈'.encode())
            b=db.import_document('课程要求.txt','书面目标 书面目标 时间投入 时间投入 优先级 反馈'.encode())
            knowledge.set_category(a['id'],'LMI方法');knowledge.set_category(b['id'],'学校课业')
            with patch('time_partner.knowledge.time_rag.retrieval_config',return_value={'mode':'text','top_k':1,'min_score':0.35}):
                result=knowledge.search_knowledge('书面目标 时间投入','LMI方法',None)
            self.assertEqual(len(result['sources']),1)
            h=result['sources'][0];self.assertEqual(h['file_id'],a['id']);self.assertTrue(h['version'])
            self.assertTrue(all(c['file_id']==a['id'] for c in knowledge.get_source_excerpt(h['id'])))

    def test_database_isolation_restores_outer_context(self):
        with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b,db.isolated_database(a):
            db.initialize();db.meta('sentinel','outer')
            with db.isolated_database(b):
                db.initialize();self.assertIsNone(db.meta('sentinel'));db.meta('sentinel','inner')
            self.assertEqual(db.meta('sentinel'),'outer')


class CorrectionTests(unittest.TestCase):
    setUp=fixtures.ConversationTests.setUp
    tearDown=fixtures.ConversationTests.tearDown
    send=fixtures.ConversationTests.send
    def test_correct_duration_and_direction_preserves_record_id(self):
        text='今天练了短文填空40分钟'
        self.send(text,lambda m,s,t,e:e('record_activity',activity(m,text)) and '已记录')
        original=db.rows('activity_entries')[0]
        correction='刚才说错了，是学校作业，25分钟'
        def run(m,s,t,e):
            r=activity(m,correction,kind='correct',entry_id=original['id'],title='学校作业',goal_id='user-goal-4',minutes=25)
            self.assertTrue(e('record_activity',r)['ok']);return '已更正'
        self.send(correction,run)
        rows=db.rows('activity_entries');self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['id'],rows[0]['minutes'],rows[0]['goal_id']),(original['id'],25,'user-goal-4'))
        self.assertEqual(agent.statistics(db.now().date(),db.now().date())['actual_minutes'],25)
        self.assertTrue(db.rows('audit',"WHERE action='correct_conversation_activity'"))


if __name__=='__main__':unittest.main()
