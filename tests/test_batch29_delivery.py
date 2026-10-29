"""Integrity and publication boundary checks; no network calls."""
from copy import deepcopy
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/deliver_batch29.py"
SPEC = importlib.util.spec_from_file_location("delivery", SCRIPT)
D = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(D)


def record(size=1):
    return {"bytes": size, "sha256": "a" * 64}


def manifest():
    videos = [{"path": f"29.{i}.mp4", **record(), "video": {
        "width": 1080, "height": 1920, "duration": 30.0, "mirror": i != 1
    }} for i in range(1, 5)]
    graphics = [{"path": p, **record()} for p in sorted(D.GRAPHIC_PAGES | D.GRAPHIC_COPY | {f"{D.GRAPHIC_ROOT}/report.json"})]
    return {"schema_version": 1, "repository": D.REPOSITORY, "delivery_id": D.DELIVERY,
            "groups": [29], "raw_sources_included": False,
            "release_notes": "Graphics from this batch.", "video_release_notes": "Videos from this batch.",
            "archives": [{"archive_name": name, **record(100),
                          "parts": [{**record(100), "blob_sha": "b" * 40}], "files": files}
                         for name, files in [("29.zip", videos), ("29-graphics.zip", graphics)]]}


class DeliveryChecks(unittest.TestCase):
    def test_expected_contract(self):
        self.assertEqual(len(D.validate_manifest(manifest())), 2)

    def test_no_source_footage_or_wrong_number(self):
        for bad_name in ("source.mp4", "28.4.mp4", "subtitles.srt"):
            m = manifest()
            m["archives"][0]["files"][-1]["path"] = bad_name
            with self.subTest(name=bad_name), self.assertRaises(ValueError):
                D.validate_manifest(m)

    def test_traversal_and_hidden_paths(self):
        for name in ("../x", "/x", "a/../b", "a//b", ".env", "a/.secret", "a\\b", "c:x", "a\nx"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                D.safe_path(name)

    def test_parts_and_copy_are_required(self):
        for change in ("parts", "copy", "page", "notes", "raw"):
            m = manifest()
            if change == "parts":
                m["archives"][0]["parts"][0]["bytes"] = 99
            elif change == "copy":
                m["archives"][1]["files"] = [r for r in m["archives"][1]["files"] if r["path"] != f"{D.GRAPHIC_ROOT}/video-29/A/正文.txt"]
            elif change == "page":
                m["archives"][1]["files"] = [r for r in m["archives"][1]["files"] if r["path"] != f"{D.GRAPHIC_ROOT}/video-29/D/04.png"]
            elif change == "notes":
                m["release_notes"] = ""
            else:
                m["raw_sources_included"] = True
            with self.subTest(change=change), self.assertRaises(ValueError):
                D.validate_manifest(m)

    def test_zip_cannot_add_unlisted_member(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "test.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("known.txt", b"a")
                z.writestr("unexpected.txt", b"b")
            rec = {"bytes": archive.stat().st_size, "sha256": D.sha256(archive),
                   "files": [{"path": "known.txt", "bytes": 1, "sha256": hashlib.sha256(b"a").hexdigest()}]}
            with self.assertRaises(ValueError):
                D.verify_archive(archive, rec, root / "extracted")
            self.assertFalse((root / "extracted").exists())

    def test_public_repository_blocks_all_release_writes(self):
        env = {"GITHUB_REPOSITORY": D.REPOSITORY, "GITHUB_REF": "refs/heads/" + D.BRANCH,
               "GITHUB_EVENT_NAME": "push", "GITHUB_SHA": "c" * 40}
        with patch.dict(os.environ, env, clear=True), patch.object(D, "api", return_value={"private": False}) as api:
            with self.assertRaises(ValueError):
                D.publish(manifest(), Path("/tmp/unused"), D.RELEASES[0])
            api.assert_called_once_with("")

    def test_existing_foreign_release_is_never_changed(self):
        env = {"GITHUB_REPOSITORY": D.REPOSITORY, "GITHUB_REF": "refs/heads/" + D.BRANCH,
               "GITHUB_EVENT_NAME": "push", "GITHUB_SHA": "c" * 40}
        foreign = {"tag_name": D.RELEASES[0][1], "name": "Earlier delivery", "target_commitish": "d" * 40}
        with patch.dict(os.environ, env, clear=True), patch.object(D, "api", side_effect=[{"private": True}, foreign]) as api:
            with self.assertRaises(ValueError):
                D.publish(manifest(), Path("/tmp/unused"), D.RELEASES[0])
            self.assertEqual(api.call_count, 2)
            self.assertTrue(all("method" not in call.kwargs for call in api.call_args_list))

    def test_remote_digest_mismatch_blocks_publication(self):
        with patch.object(D, "api", return_value={"name": "29.zip", "size": 100,
                                                  "state": "uploaded", "digest": "sha256:" + "d" * 64}):
            with self.assertRaises(ValueError):
                D.asset_ready({"id": 1}, {"archive_name": "29.zip", **record(100)})


if __name__ == "__main__":
    unittest.main()
