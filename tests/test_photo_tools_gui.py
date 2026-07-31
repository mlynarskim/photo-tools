import os
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from photo_tools_gui import (
    MovePlan,
    OperationCancelled,
    move_planned_files,
    reverse_moved_files,
    scan_duplicates,
    scan_organize,
)


class PhotoToolsWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.logs = []

    def tearDown(self):
        self.temp_dir.cleanup()

    def log(self, message):
        self.logs.append(message)

    def create_media(self, relative_path, content=b"photo"):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        timestamp = datetime(2020, 4, 5, 12, 0).timestamp()
        os.utime(path, (timestamp, timestamp))
        return path

    def test_organize_scan_only_previews_then_move_and_reverse_restore(self):
        source = self.root / "source"
        destination = self.root / "destination"
        media = self.create_media("source/album/photo.jpg")

        plans = scan_organize(
            source,
            destination,
            False,
            self.log,
            threading.Event(),
        )

        self.assertEqual(len(plans), 1)
        self.assertTrue(media.exists())
        self.assertFalse(plans[0].target.exists())
        preview = "\n".join(self.logs)
        self.assertIn(str(media.resolve()), preview)
        self.assertIn(str(plans[0].target.resolve()), preview)

        moved, remaining = move_planned_files(plans, self.log, threading.Event())
        self.assertEqual(remaining, [])
        self.assertFalse(media.exists())
        self.assertTrue(moved[0].target.exists())

        history = reverse_moved_files(moved, self.log, threading.Event())
        self.assertEqual(history, [])
        self.assertTrue(media.exists())
        self.assertFalse(moved[0].target.exists())

    def test_organize_scan_reserves_unique_targets(self):
        source = self.root / "source"
        destination = self.root / "destination"
        self.create_media("source/one/photo.jpg", b"one")
        self.create_media("source/two/photo.jpg", b"two")

        plans = scan_organize(
            source,
            destination,
            False,
            self.log,
            threading.Event(),
        )

        self.assertEqual(len(plans), 2)
        self.assertEqual(len({plan.target for plan in plans}), 2)

    def test_duplicate_scan_previews_without_moving(self):
        source = self.root / "source"
        first = self.create_media("source/one/photo.jpg", b"same")
        second = self.create_media("source/two/copy.jpg", b"same")
        destination = source / "Duplicates"

        plans = scan_duplicates(
            source,
            destination,
            self.log,
            lambda done, total: None,
            threading.Event(),
        )

        self.assertEqual(len(plans), 1)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertFalse(plans[0].target.exists())
        preview = "\n".join(self.logs)
        self.assertIn(str(first.resolve()), preview)
        self.assertIn(str(second.resolve()), preview)

    def test_stop_prevents_scan_and_move(self):
        source = self.root / "source"
        media = self.create_media("source/photo.jpg")
        destination = self.root / "destination"
        stop_event = threading.Event()
        stop_event.set()

        with self.assertRaises(OperationCancelled):
            scan_organize(source, destination, False, self.log, stop_event)

        target = destination / "photo.jpg"
        moved, remaining = move_planned_files(
            [MovePlan(media, target)],
            self.log,
            stop_event,
        )
        self.assertEqual(moved, [])
        self.assertEqual(remaining, [MovePlan(media, target)])
        self.assertTrue(media.exists())
        self.assertFalse(target.exists())

    def test_reverse_does_not_overwrite_an_occupied_original_path(self):
        original = self.create_media("source/photo.jpg", b"original")
        moved_path = self.root / "destination" / "photo.jpg"
        moved_path.parent.mkdir(parents=True)
        original.replace(moved_path)
        original.write_bytes(b"new file")
        plan = MovePlan(original, moved_path)

        remaining = reverse_moved_files([plan], self.log, threading.Event())

        self.assertEqual(remaining, [plan])
        self.assertEqual(original.read_bytes(), b"new file")
        self.assertEqual(moved_path.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
