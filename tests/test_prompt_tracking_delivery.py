"""Archive safety checks for the actual media delivery recovery boundary."""
import copy
import hashlib
import importlib.util
import io
import pathlib
import stat
import tempfile
import unittest
import zipfile


SOURCE = pathlib.Path(__file__).parents[1] / "scripts/fetch_prompt_tracking_delivery.py"
spec = importlib.util.spec_from_file_location("prompt_delivery", SOURCE)
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)


def fixture():
    payloads = {"report.json": b'{"status":"completed"}'}
    videos, graphics = [], []
    for index, letter in enumerate("ABCD", 1):
        video, subtitle = f"{index}.mp4", f"{index}.srt"
        videos.append({"path": video, "subtitle": subtitle})
        payloads[video] = b"video fixture"
        payloads[subtitle] = b"subtitle fixture"
        images = [f"graphics/{letter}/{image}.png" for image in range(1, 5)]
        copy_files = {key: f"graphics/{letter}/{key}.txt" for key in ("title", "body", "pinned_comment", "sources")}
        graphics.append({"id": letter, "images": images, "copy": copy_files})
        payloads.update({path: b"fixture" for path in images + list(copy_files.values())})
    manifest = {"schema_version": 1, "repository": delivery.REPOSITORY, "batch": delivery.BATCH,
                "archive_name": delivery.BATCH + ".zip", "archive_root": "delivery",
                "bytes": 1, "sha256": "a" * 64, "raw_sources_included": False,
                "parts": [{"bytes": 1, "sha256": "a" * 64, "blob_sha": "b" * 40}],
                "files": [{"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                          for path, data in payloads.items()],
                "videos": videos, "graphic_sets": graphics, "summary_report": "report.json",
                "release_notes": "Reviewed delivery"}
    return manifest, payloads


def make_zip(payloads, extra=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in payloads.items():
            archive.writestr("delivery/" + path, data)
        if extra:
            archive.writestr(*extra)
    stream.seek(0)
    return stream


class DeliveryArchiveSafety(unittest.TestCase):
    def test_nested_graphics_and_references_extract_with_exact_hashes(self):
        manifest, payloads = fixture()
        payloads["research/paper.pdf"] = b"paper fixture"
        manifest["files"].append({"path": "research/paper.pdf", "bytes": len(payloads["research/paper.pdf"]),
                                  "sha256": hashlib.sha256(payloads["research/paper.pdf"]).hexdigest()})
        inventory = delivery.validate_manifest(manifest)
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            archive = root / "source.zip"
            archive.write_bytes(make_zip(payloads).getvalue())
            folder = delivery.extract_verified(archive, root / "extracted", manifest, inventory)
            self.assertEqual((folder / "research/paper.pdf").read_bytes(), b"paper fixture")
            self.assertEqual(len(list(folder.rglob("*.png"))), 16)

    def test_unlisted_file_and_parent_traversal_are_rejected_before_extract(self):
        manifest, payloads = fixture()
        inventory = delivery.validate_manifest(manifest)
        for name in ("delivery/../escape.txt", "/tmp/escape.txt", "delivery/secret.txt",
                     "delivery/a/../../escape.txt", "delivery/C:\\escape.txt"):
            with self.subTest(name=name), zipfile.ZipFile(make_zip(payloads, (name, b"bad"))) as archive:
                with self.assertRaises(ValueError):
                    delivery.checked_members(archive, manifest, inventory)

    def test_symlink_and_duplicate_members_are_rejected(self):
        manifest, payloads = fixture()
        inventory = delivery.validate_manifest(manifest)
        info = zipfile.ZipInfo("delivery/symlink.txt")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(make_zip(payloads, (info, b"../outside"))) as archive:
            with self.assertRaises(ValueError):
                delivery.checked_members(archive, manifest, inventory)
        with self.assertWarns(UserWarning):
            duplicate = make_zip(payloads, ("delivery/report.json", payloads["report.json"]))
        with zipfile.ZipFile(duplicate) as archive:
            with self.assertRaises(ValueError):
                delivery.checked_members(archive, manifest, inventory)

    def test_hash_mismatch_stops_recovery(self):
        manifest, payloads = fixture()
        inventory = delivery.validate_manifest(manifest)
        payloads["report.json"] = b'{"status":"tampered!"}'
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            archive = root / "source.zip"
            archive.write_bytes(make_zip(payloads).getvalue())
            with self.assertRaises(ValueError):
                delivery.extract_verified(archive, root / "extracted", manifest, inventory)

    def test_extra_mp4_or_repeated_carousel_is_rejected(self):
        manifest, _ = fixture()
        manifest["graphic_sets"][1]["images"] = manifest["graphic_sets"][0]["images"]
        with self.assertRaises(ValueError):
            delivery.validate_manifest(manifest)
        manifest, _ = fixture()
        extra = copy.deepcopy(manifest["files"][1])
        extra["path"] = "raw-source.mp4"
        manifest["files"].append(extra)
        with self.assertRaises(ValueError):
            delivery.validate_manifest(manifest)

    def test_zip_file_names_must_match_manifest_exactly(self):
        manifest, payloads = fixture()
        inventory = delivery.validate_manifest(manifest)
        payloads.pop("graphics/A/body.txt")
        with zipfile.ZipFile(make_zip(payloads)) as archive:
            with self.assertRaises(ValueError):
                delivery.checked_members(archive, manifest, inventory)


if __name__ == "__main__":
    unittest.main()
