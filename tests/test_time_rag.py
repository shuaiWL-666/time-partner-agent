"""RAG behaviour against isolated fixture databases, including migration guards."""
from time_partner.paths import PROJECT_ROOT
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from time_partner.shared.core import AppError,corpus_id
from time_partner.shared import storage
from time_partner.shared import time_store as db
from time_partner.knowledge import time_rag as rag
from time_partner.agent import time_agent as agent


class RAGTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=patch.object(db,'ROOT',Path(self.tmp.name)/'time');self.p.start()
        self.s=patch.object(storage,'ROOT',Path(self.tmp.name)/'chat');self.s.start()
        db.initialize()
    def tearDown(self):self.p.stop();self.s.stop();self.tmp.cleanup()

    def test_chunk_coverage_overlap_and_page_boundaries(self):
        pages=[('第 1 页',('书面目标需要完成标准。\n\n'*90).strip()),('第 2 页',('第二页独立内容。'*40).strip())]
        with patch('time_partner.knowledge.time_rag.load_pages',return_value=pages):
            chunks=rag.document_chunks('fixture.pdf',b'fixture',{'size':240,'overlap':40,'strategy':'paragraph'})
        for location,text in pages:
            group=[c for c in chunks if c['location']==location]
            self.assertEqual(group[0]['detail']['start'],0);self.assertEqual(group[-1]['detail']['end'],len(text))
            for i,c in enumerate(group):
                detail=c['detail'];self.assertEqual(c['text'],text[detail['start']:detail['end']]);self.assertLessEqual(len(c['text']),240)
                if i:self.assertEqual(group[i-1]['text'][-40:],c['text'][:40])
        with self.assertRaises(AppError):rag.validate_config({'size':200,'overlap':100,'strategy':'fixed'})

    def test_rechunk_keeps_sources_versions_and_rejects_stale_preview(self):
        raw=('记录真实练习结果，复盘后调整计划。'*90).encode()
        db.import_document('fixture.txt',raw)
        files=db.rows('files');before=db.rows('chunks');version=corpus_id(before)
        config={'size':240,'overlap':40,'strategy':'paragraph'}
        proposed=rag.preview_existing(config)
        rag.apply_chunks(proposed,config,version,files)
        self.assertEqual(db.rows('files'),files);self.assertEqual(Path(files[0]['path']).read_bytes(),raw)
        self.assertFalse(rag.index_status()['ready'])
        with db.connect() as conn:
            saved=json.loads(conn.execute('SELECT body FROM index_versions').fetchone()[0])
            self.assertEqual(saved['chunks'],before)
        with self.assertRaises(AppError):rag.apply_chunks(proposed,config,version,files)
        self.assertEqual(len(db.rows('chunks')),len(proposed))

    def test_vector_parameters_empty_results_and_concurrent_change(self):
        db.import_document('a.txt','书面目标与完成标准。'.encode())
        db.import_document('b.txt','练习记录与复盘。'.encode())
        class Client:
            def embeddings(self,texts):return [[1.,0.],[0.,1.]] if len(texts)==2 else [[1.,0.]]
        c=Client();agent.build_index(c)
        self.assertTrue(rag.index_status()['ready'])
        hits=agent.search('目标',c,True,top_k=1,min_score=.5)
        self.assertEqual(len(hits),1);self.assertEqual(hits[0]['source'],'a.txt')
        self.assertEqual(hits[0]['retrieval_mode'],'vector')
        with patch.object(c,'embeddings',return_value=[[-1.,0.]]):self.assertEqual(agent.search('无关',c,True,top_k=2,min_score=.5),[])
        before=db.rows('vectors')
        class Bad:
            def embeddings(self,texts):return [[1.,0.]]
        with self.assertRaises(AppError):agent.build_index(Bad())
        self.assertEqual(db.rows('vectors'),before)
        class Concurrent:
            def embeddings(self,texts):
                db.import_document('new.txt','新加入的原文。'.encode());return [[1.,0.] for _ in texts]
        with self.assertRaises(AppError):agent.build_index(Concurrent())
        self.assertFalse(rag.index_status()['ready'])
        with self.assertRaises(AppError):agent.search('目标',c,True)

    def test_ui_four_sections_chunk_preview_and_persistent_retrieval(self):
        db.import_document('fixture.txt',('明确目标，记录结果。'*100).encode())
        app=AppTest.from_file(str((PROJECT_ROOT / 'app.py')),default_timeout=30)
        app.query_params['page']='time';app.session_state['ta_surface']='admin';app.run()
        self.assertEqual(app.radio(key='ta_page').options,['今天','目标与计划','复盘与趋势','资料库','学习跟进'])
        app.radio(key='ta_page').set_value('资料库').run()
        app.number_input(key='ta_chunk_size').set_value(240)
        app.number_input(key='ta_chunk_overlap').set_value(40)
        app.selectbox(key='ta_chunk_strategy').set_value('paragraph')
        app.button(key='ta_preview_chunks').click().run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        app.button(key='ta_apply_chunks').click().run()
        self.assertEqual(rag.chunk_config()['size'],240)
        app.radio(key='ta_library_view').set_value('检索实验').run()
        next(x for x in app.selectbox if x.label=='检索方式').set_value('text')
        next(b for b in app.button if b.label=='保存检索设置').click().run()
        self.assertEqual(rag.retrieval_config()['mode'],'text')
        app.text_area(key='ta_probe_question').set_value('明确目标').run()
        next(b for b in app.button if b.label=='检索并查看命中片段').click().run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertTrue(app.session_state.ta_probe[1])
        app.radio(key='ta_library_view').set_value('数据导入导出').run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        app.radio(key='ta_page').set_value('复盘与趋势').run()
        app.radio(key='ta_reflect_view').set_value('与 Agent 复盘').run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertFalse(db.rows('logs'))

if __name__=='__main__':unittest.main(verbosity=2)
