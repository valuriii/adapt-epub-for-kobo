"""Valid XML comments must not make a dedicated cover unreadable to the audit."""
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile
from test_cover_page_integrity import fixture
from kobo_cover_page import describe


class CoverWithComments(unittest.TestCase):
    def test_comment_positions(self):
        cases = [
            ("OEBPS/content.opf", b"<metadata>"),
            ("OEBPS/Text/cover.xhtml", b"<body>"),
            ("OEBPS/nav.xhtml", b"<body>"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.epub"
            fixture(base, cover_at=0)
            for idx, (target, marker) in enumerate(cases):
                with self.subTest(target=target):
                    output = Path(tmp) / f"case-{idx}.epub"
                    with ZipFile(base) as source, ZipFile(output, "w") as dest:
                        for member in source.infolist():
                            data = source.read(member)
                            if member.filename == target:
                                self.assertEqual(data.count(marker), 1)
                                data = data.replace(marker, marker + b"<!-- valid comment -->", 1)
                            dest.writestr(member, data)
                    with ZipFile(output) as z:
                        self.assertEqual(describe(z)["status"], "OK")
