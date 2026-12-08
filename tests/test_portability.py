"""Migration uses disposable fixtures; never the user's database or API."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
from time_partner.shared import time_store as db
from scripts.data_transfer import export_data,restore_data


class TransferTests(unittest.TestCase):
    def test_roundtrip_rebases_upload_and_refuses_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';target=root/'new-device';target.mkdir()
            with db.isolated_database(source/'.local/time-agent'):
                db.initialize()
                db.import_document('fixture.txt','仅用于测试的资料内容'.encode())
            (source/'.local/secret.env').write_text('do-not-export')
            archive=root/'private.zip';export_data(source,archive)
            with zipfile.ZipFile(archive) as z:
                self.assertNotIn('secret.env',z.namelist())
                self.assertTrue(all('.key' not in p for p in z.namelist()))
            restore_data(archive,target)
            with sqlite3.connect(target/'.local/time-agent/time-agent.sqlite3') as c:
                path=Path(c.execute('SELECT path FROM files').fetchone()[0])
                self.assertTrue(path.is_relative_to(target))
                self.assertEqual(path.read_text(),'仅用于测试的资料内容')
            with self.assertRaises(ValueError):restore_data(archive,target)
            with self.assertRaises(ValueError):export_data(source,archive)

    def test_archive_traversal_rejected_before_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);project=root/'project';project.mkdir();archive=root/'bad.zip'
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('manifest.json',json.dumps({'format':1}))
                z.writestr('time-agent/uploads/../../../escape.txt','bad')
            with self.assertRaises(ValueError):restore_data(archive,project)
            self.assertFalse((project/'.local').exists())
            self.assertFalse((root/'escape.txt').exists())

if __name__=='__main__':unittest.main()
