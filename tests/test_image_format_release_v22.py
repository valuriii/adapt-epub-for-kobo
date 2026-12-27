"""Synthetic regression coverage for an image MIME mismatch and fail-closed release."""
import io,json,subprocess,sys,tempfile,unittest,warnings
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile,ZIP_STORED
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import kobo_image_format_gate as images
import kobo_release_gate as release

def bitmap(fmt):
    b=io.BytesIO();Image.new('RGB',(17,23),(20,80,140)).save(b,format=fmt);return b.getvalue()

def fixture(path,items,extras=None,reference=None):
    # items: (filename, declared mime, bytes), optionally absent resource bytes
    attrs=''.join(f'<item id="i{i}" href="{n}" media-type="{t}"/>' for i,(n,t,_) in enumerate(items))
    ref=reference if reference is not None else (items[0][0] if items else '')
    css=f'body {{ background-image:url("{ref}") }}' if ref else ''
    with ZipFile(path,'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        z.writestr('OEBPS/content.opf',f'<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata><meta name="cover" content="i0"/></metadata><manifest>{attrs}<item id="p" href="page.xhtml" media-type="application/xhtml+xml"/><item id="c" href="style.css" media-type="text/css"/></manifest><spine><itemref idref="p"/></spine></package>')
        z.writestr('OEBPS/page.xhtml',f'<html xmlns="http://www.w3.org/1999/xhtml"><head><link href="style.css" rel="stylesheet"/></head><body><img src="{ref}"/><p>测试正文</p></body></html>')
        z.writestr('OEBPS/style.css',css)
        for n,t,b in items:
            if b is not None:z.writestr('OEBPS/'+n,b)
        for n,b in (extras or {}).items():z.writestr(n,b)
class FormatGateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.dir=Path(self.temp.name)
        self.a=self.dir/'a.epub';self.b=self.dir/'b.epub'
        self.j=bitmap('JPEG');self.png=bitmap('PNG')
    def tearDown(self):self.temp.cleanup()
    def test_valid(self):
        fixture(self.a,[('cover.jpg','image/jpeg',self.j),('other.png','image/png',self.png)])
        r=images.inspect(self.a);self.assertEqual(r['status'],'PASS');self.assertEqual(r['images_scanned'],2)
        self.assertEqual(r['sha256'],images.sha_file(self.a))
    def test_declared_png_jpeg_suffix_jpg(self):
        fixture(self.a,[('cover.jpg','image/png',self.j)])
        r=images.inspect(self.a);self.assertEqual(r['status'],'BLOCKED')
        self.assertEqual(r['issues'][0]['actual'],'JPEG')
    def test_mixed_formats_full_archive_repair_preserves_bytes(self):
        fixture(self.a,[('cover.png','image/png',self.j),('page.jpg','image/png',self.j),('unreferenced.png','image/png',self.j),('ok.png','image/png',self.png)])
        original=self.a.read_bytes()
        r=images.repair(self.a,self.b);self.assertEqual(r['status'],'PASS',r['errors']);self.assertEqual(self.a.read_bytes(),original)
        self.assertEqual(len(r['renames']),3)
        with ZipFile(self.b) as z:
            self.assertEqual(z.read('OEBPS/cover.jpg'),self.j);self.assertEqual(z.read('OEBPS/ok.png'),self.png)
            self.assertIn(b'cover.jpg',z.read('OEBPS/page.xhtml'));self.assertIn(b'cover.jpg',z.read('OEBPS/style.css'))
            self.assertIn(b'content="i0"',z.read('OEBPS/content.opf'))
        self.assertEqual(images.inspect(self.b)['status'],'PASS')
    def test_correct_mime_wrong_suffix(self):
        fixture(self.a,[('cover.png','image/jpeg',self.j)]);self.assertEqual(images.inspect(self.a)['status'],'BLOCKED')
    def test_wrong_mime_hidden_extension(self):
        fixture(self.a,[('cover.bin','application/octet-stream',self.j)])
        self.assertEqual(images.inspect(self.a)['issues'][0]['code'],'image_format_mismatch')
    def test_corrupt_image_fails_decode(self):
        fixture(self.a,[('cover.jpg','image/jpeg',self.j[:100])])
        self.assertEqual(images.inspect(self.a)['issues'][0]['code'],'image_decode_failed')
        self.assertEqual(images.repair(self.a,self.b)['status'],'BLOCKED');self.assertFalse(self.b.exists())
    def test_missing_manifest_image(self):
        fixture(self.a,[('cover.jpg','image/jpeg',None)])
        self.assertEqual(images.inspect(self.a)['issues'][0]['code'],'missing_image')
    def test_unmanifested_signature(self):
        fixture(self.a,[('cover.jpg','image/jpeg',self.j)],{'OEBPS/hidden.bin':self.png})
        self.assertTrue(any(x['code']=='unmanifested_image' for x in images.inspect(self.a)['issues']))
    def test_duplicate_zip(self):
        fixture(self.a,[('cover.jpg','image/jpeg',self.j)])
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with ZipFile(self.a,'a') as z:z.writestr('OEBPS/cover.jpg',self.j)
        self.assertEqual(images.inspect(self.a)['status'],'BLOCKED')
    def test_svg(self):
        fixture(self.a,[('cover.svg','image/svg+xml',b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>')])
        self.assertEqual(images.inspect(self.a)['status'],'PASS')
    def test_collision_no_output(self):
        fixture(self.a,[('cover.png','image/png',self.j),('cover.jpg','image/jpeg',self.j)])
        self.assertEqual(images.repair(self.a,self.b)['status'],'BLOCKED');self.assertFalse(self.b.exists())
    def test_encoded_residual_reference_blocks(self):
        fixture(self.a,[('cover art.png','image/png',self.j)],{'OEBPS/extra.json':b'{"srcset":"cover%20art.png 2x"}'})
        r=images.repair(self.a,self.b)
        self.assertEqual(r['status'],'BLOCKED');self.assertFalse(self.b.exists())
    def test_no_overwrite(self):
        fixture(self.a,[('cover.png','image/png',self.j)]);self.b.write_bytes(b'keep')
        self.assertEqual(images.repair(self.a,self.b)['status'],'BLOCKED');self.assertEqual(self.b.read_bytes(),b'keep')
    def test_missing_pillow_cli_fails_closed(self):
        fixture(self.a,[('cover.jpg','image/jpeg',self.j)])
        proc=subprocess.run([sys.executable,'-S',str(Path(images.__file__)),'scan',str(self.a)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0);self.assertEqual(json.loads(proc.stdout)['status'],'BLOCKED')
    def test_cli_mismatch_nonzero(self):
        fixture(self.a,[('cover.jpg','image/png',self.j)])
        proc=subprocess.run([sys.executable,str(Path(images.__file__)),'scan',str(self.a)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0);self.assertEqual(json.loads(proc.stdout)['status'],'BLOCKED')
    def test_legacy_cli_fails_on_mismatch_or_missing_dependency(self):
        fixture(self.a,[('cover.jpg','image/png',self.j)])
        proc=subprocess.run([sys.executable,str(Path(images.__file__).with_name('kobo_font_image_integrity.py')),'scan',str(self.a)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0);self.assertEqual(json.loads(proc.stdout)['status'],'BLOCKED')
    def test_release_no_file_on_image_failure(self):
        fixture(self.a,[('cover.jpg','image/png',self.j)]);src=self.dir/'source.epub';src.write_bytes(self.a.read_bytes())
        out=self.dir/'final.kepub.epub'
        r=release.release(self.a,src,self.dir/'c.json',self.dir/'t.json',out)
        self.assertEqual(r['status'],'BLOCKED');self.assertFalse(out.exists())
        self.assertEqual(r['checks']['image_format']['status'],'BLOCKED')
class ReleaseTests(unittest.TestCase):
    def mock_result(self,code,stdout):
        return subprocess.CompletedProcess([],code,stdout,'')
    def test_nonzero_even_with_pass(self):
        with patch.object(release.subprocess,'run',return_value=self.mock_result(1,'{"status":"PASS"}')):
            self.assertEqual(release.invoke('validator.py',[],'PASS')['status'],'BLOCKED')
    def test_zero_with_failure(self):
        with patch.object(release.subprocess,'run',return_value=self.mock_result(0,'{"status":"BLOCKED"}')):
            self.assertEqual(release.invoke('validator.py',[],'PASS')['status'],'BLOCKED')
    def test_missing_json(self):
        with patch.object(release.subprocess,'run',return_value=self.mock_result(0,'')):
            self.assertEqual(release.invoke('validator.py',[],'PASS')['status'],'BLOCKED')
    def test_zero_error_list(self):
        with patch.object(release.subprocess,'run',return_value=self.mock_result(0,'{"status":"PASS","errors":["bad"]}')):
            self.assertEqual(release.invoke('validator.py',[],'PASS')['status'],'BLOCKED')
    def test_release_missing_dependency_no_output(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);a=d/'a.epub';b=d/'b.epub';o=d/'final.kepub.epub';fixture(a,[('cover.jpg','image/jpeg',bitmap('JPEG'))]);b.write_bytes(a.read_bytes())
            with patch.object(release,'preflight',return_value={'status':'BLOCKED','errors':['tinycss2 missing']}):
                r=release.release(a,b,d/'c.json',d/'t.json',o)
            self.assertEqual(r['status'],'BLOCKED');self.assertFalse(o.exists());self.assertEqual(r['checks']['preflight']['status'],'BLOCKED')
    def test_release_candidate_mutation_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);a=d/'a.epub';b=d/'b.epub';o=d/'final.kepub.epub';a.write_bytes(b'changed');b.write_bytes(b'source')
            with patch.object(release,'check',return_value={'status':'PASS','sha256':'obsolete','errors':[]}):
                r=release.release(a,b,d/'c.json',d/'t.json',o)
            self.assertEqual(r['status'],'BLOCKED');self.assertFalse(o.exists())
    def test_release_copy_exact_bytes_after_gate(self):
        # Isolated copy/atomicity test only; no claim of complete ebook acceptance.
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);a=d/'a.epub';b=d/'b.epub';o=d/'final.kepub.epub';a.write_bytes(b'validated');b.write_bytes(b'source')
            with patch.object(release,'check',return_value={'status':'PASS','sha256':images.sha_file(a),'errors':[]}):
                r=release.release(a,b,d/'c.json',d/'t.json',o)
            self.assertEqual(r['status'],'PASS');self.assertEqual(a.read_bytes(),o.read_bytes())
if __name__=='__main__':unittest.main()
