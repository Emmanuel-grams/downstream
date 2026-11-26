"""Metalink files, and mirrors sharing a download's connections."""

import unittest

from downstream import metalink
from tests.fake_server import payload
from tests.test_engine import EngineTestCase

SHA256 = "a" * 64
META4 = f"""<?xml version="1.0" encoding="UTF-8"?>
<metalink xmlns="urn:ietf:params:xml:ns:metalink">
  <file name="isos/distro-24.04.iso">
    <size>1500000</size>
    <hash type="sha-1">{"b" * 40}</hash>
    <hash type="sha-256">{SHA256}</hash>
    <url location="de" priority="2">https://mirror.example.de/distro.iso</url>
    <url priority="1">https://main.example.org/distro.iso</url>
    <url priority="3">magnet:?xt=urn:btih:abc</url>
    <url>ftp://ftp.example.net/pub/distro.iso</url>
  </file>
  <file name="nothing-to-get.txt"><url>magnet:?xt=urn:btih:def</url></file>
</metalink>""".encode()

META3 = """<?xml version="1.0"?>
<metalink version="3.0" xmlns="http://www.metalinker.org/">
  <files><file name="tool.zip">
    <size>2048</size>
    <verification><hash type="md5">0123456789abcdef0123456789abcdef</hash><hash type="sha256">nonsense</hash></verification>
    <resources>
      <url type="http" preference="50">http://slow.example.com/tool.zip</url>
      <url type="http" preference="100">http://fast.example.com/tool.zip</url>
    </resources>
  </file></files>
</metalink>""".encode()


class ParseTests(unittest.TestCase):
    def test_metalink_4(self):
        (f,) = metalink.parse(META4)
        self.assertEqual(f.name, "distro-24.04.iso", "the file's own name, without folders")
        self.assertEqual(f.size, 1_500_000)
        self.assertEqual(f.urls, ["https://main.example.org/distro.iso", "https://mirror.example.de/distro.iso",
                                  "ftp://ftp.example.net/pub/distro.iso"], "best first; no magnet links")
        self.assertEqual((f.checksum_type, f.checksum), ("sha256", SHA256), "the strongest checksum")

    def test_metalink_3(self):
        (f,) = metalink.parse(META3)
        self.assertEqual(f.urls, ["http://fast.example.com/tool.zip", "http://slow.example.com/tool.zip"])
        self.assertEqual(f.checksum_type, "md5", "a checksum that isn't one is passed over")

    def test_what_isnt_a_metalink(self):
        for data in (b"<html></html>", b"not xml at all", b'<metalink xmlns="urn:ietf:params:xml:ns:metalink"/>'):
            with self.assertRaises(metalink.MetalinkError):
                metalink.parse(data)
        bomb = (b'<?xml version="1.0"?><!DOCTYPE m [<!ENTITY a "aaaaaaaaaa">'
                + b"".join(b'<!ENTITY %s "%s">' % (bytes([98 + i]), (b"&" + bytes([97 + i]) + b";") * 10)
                           for i in range(8))
                + b']><metalink xmlns="urn:ietf:params:xml:ns:metalink">&i;</metalink>')
        with self.assertRaises(metalink.MetalinkError):
            metalink.parse(bomb)  # (Python's parser stops entity expansion like this)


class MirrorTests(EngineTestCase):
    # (Every mirror here is another address on the one test server. With two local test servers at once, some
    # PCs' security software holds the connections up in 10-second steps - plain Python does the same there.)

    def test_mirrors_share_the_connections(self):
        # (Six connections reach every address in turn: the main one, the good mirror, the one with another
        # file, then the one that's gone.)
        data = payload(3_000_000, seed=71)
        path = "/file/3000000/m.bin?seed=71"
        task = self.mgr.create_task(self.server.url(path), connections=6, mirrors=[
            self.server.url(path + "&copy=2"), self.server.url("/file/6000000/m.bin"), self.server.url("/status/404")])
        self.mgr.add(task)
        self.wait(task, 30)
        self.assertDownloaded(task, data)
        self.assertTrue(any("copy=2" in p for p, _ in self.server.seen), "the good mirror served part of it")
        left_out = [m for _, m in task.log_lines if "left out" in m]
        self.assertTrue(any("different file" in m for m in left_out), left_out)
        self.assertTrue(any("404" in m for m in left_out), left_out)

    def test_a_login_stays_with_the_main_site(self):
        path = "/file/600000/s.bin?seed=72&rate=300000"
        mirror_url = self.server.url(path, host="localhost")  # another site (by its name), on the same server
        task = self.mgr.create_task(self.server.url(path), connections=3, auth_user="me", auth_password="pw",
                                    cookies="session=1", mirrors=[mirror_url])
        self.mgr.add(task)
        self.wait(task, 30)
        self.assertDownloaded(task, payload(600_000, seed=72))
        seen = [h for p, h in self.server.seen if "s.bin" in p and h.get("host", "").startswith("localhost")]
        self.assertTrue(seen, "the mirror was used")
        for headers in seen:
            self.assertNotIn("authorization", headers)
            self.assertNotIn("cookie", headers)

    def test_mirrors_are_kept_with_the_download(self):
        from downstream.engine.task import DownloadTask

        task = self.mgr.create_task("https://a.example/x.iso", mirrors=["https://b.example/x.iso", "",
                                                                         "https://a.example/x.iso"])
        self.assertEqual(task.mirrors, ["https://b.example/x.iso"])
        self.assertEqual(DownloadTask.from_dict(task.to_dict()).mirrors, ["https://b.example/x.iso"])
        self.assertNotIn("b.example", str(task.to_dict()["segments"]) + str(task.to_dict().get("mirrors")),
                         "saved encrypted, with the address")


if __name__ == "__main__":
    unittest.main()
