import base64,hashlib,io,json,os,runpy,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT=Path(__file__).resolve().parents[1]/'scripts/fetch_delivery.py'
def digest(data):return hashlib.sha256(data).hexdigest()

class DeliveryExtrasTests(unittest.TestCase):
    def run_fetch(self,extra_name='carousel-11-pages.zip',declare=True,bad_hash=False):
        extra=b'finished carousel bytes';buf=io.BytesIO()
        with ZipFile(buf,'w') as z:
            for i in range(4):z.writestr(f'v{i}/video.mp4',b'video')
            z.writestr(extra_name,extra)
        data=buf.getvalue()
        m={'repository':'owner/repo','bytes':len(data),'sha256':digest(data),'blob_sha':'a'*40}
        if declare:m['extra_assets']=[{'path':extra_name,'bytes':len(extra),'sha256':'0'*64 if bad_hash else digest(extra)}]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);manifest=root/'manifest.json';manifest.write_text(json.dumps(m))
            response=io.BytesIO(json.dumps({'encoding':'base64','content':base64.b64encode(data).decode()}).encode())
            with patch.dict(os.environ,{'GITHUB_REPOSITORY':'owner/repo','GITHUB_TOKEN':'unit-test'}),patch.object(sys,'argv',['fetch',str(manifest),'--output-dir',str(root/'out')]),patch('urllib.request.urlopen',return_value=response):
                runpy.run_path(str(SCRIPT),run_name='__main__')
            self.assertEqual((root/'out'/extra_name).read_bytes(),extra)

    def test_verified_carousel_archive_is_extracted(self):self.run_fetch()
    def test_undeclared_archive_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'非成片内容'):self.run_fetch(declare=False)
    def test_changed_extra_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'附件校验失败'):self.run_fetch(bad_hash=True)
    def test_extra_cannot_escape_output(self):
        with self.assertRaisesRegex(ValueError,'安全文件名'):self.run_fetch(extra_name='../carousel.zip')

if __name__=='__main__':unittest.main()
