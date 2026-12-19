"""Проверки файлов и транзакций импорта без изменения рабочей PostgreSQL."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from sqlalchemy import MetaData, create_engine, event, func, select
from sqlalchemy.orm import Session

from backend.app.image_import import import_images
from backend.app.models import Dataset, ImageRecord
from backend.app.storage import ImageStorage, ImageValidationError, normalize_image_name


def image_bytes(format="PNG", size=(8, 6)):
    source = BytesIO()
    Image.new("RGB", size, "blue").save(source, format=format)
    return source.getvalue()


def upload(name, data=None):
    return SimpleNamespace(filename=name, file=BytesIO(image_bytes() if data is None else data))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = ImageStorage(Path(self.directory.name), 1024 * 1024, 1000)
        self.dataset_id = uuid4()

    def assert_rejected(self, filename, data, code):
        with self.assertRaises(ImageValidationError) as raised:
            self.storage.save(self.dataset_id, filename, BytesIO(data))
        self.assertEqual(raised.exception.code, code)
        self.assertFalse(any(path.is_file() for path in self.storage.root.rglob("*")))

    def test_jpeg_and_png_are_preserved(self):
        from hashlib import sha256
        for suffix, format in [(".jpg", "JPEG"), (".jpeg", "JPEG"), (".PNG", "PNG")]:
            with self.subTest(suffix=suffix):
                data = image_bytes(format)
                stored = self.storage.save(self.dataset_id, "класс/пример" + suffix, BytesIO(data))
                self.assertEqual((stored.width, stored.height), (8, 6))
                self.assertEqual(stored.size_bytes, len(data))
                self.assertEqual(stored.sha256, sha256(data).hexdigest())
                self.assertEqual(self.storage.path_for(stored.storage_key).read_bytes(), data)
                self.assertNotIn("пример", stored.storage_key)

    def test_corrupt_png(self):
        self.assert_rejected("bad.png", b"not an image", "invalid_image")

    def test_truncated_jpeg(self):
        self.assert_rejected("bad.jpg", image_bytes("JPEG")[:-10], "invalid_image")

    def test_empty_file(self):
        self.assert_rejected("empty.png", b"", "empty_file")

    def test_format_mismatch(self):
        self.assert_rejected("fake.jpg", image_bytes(), "format_mismatch")

    def test_unsupported_extension(self):
        self.assert_rejected("image.gif", image_bytes("GIF"), "unsupported_format")

    def test_size_limit(self):
        self.storage.max_bytes = 10
        self.assert_rejected("big.png", image_bytes(), "file_too_large")

    def test_pixel_limit(self):
        self.storage.max_pixels = 20
        self.assert_rejected("big.png", image_bytes(), "too_many_pixels")

    def test_animated_png(self):
        source = BytesIO()
        Image.new("RGB", (8, 6), "blue").save(
            source, format="PNG", save_all=True,
            append_images=[Image.new("RGB", (8, 6), "red")], duration=100, loop=0,
        )
        self.assert_rejected("animated.png", source.getvalue(), "animated_image")

    def test_unsafe_names(self):
        for name in ["../bad.png", "/bad.png", "C:\\bad.png", "a/../bad.png", "a//b.png", "", "bad\x00.png"]:
            with self.subTest(name=name):
                self.assert_rejected(name, image_bytes(), "invalid_filename")
        self.assertEqual(normalize_image_name("cats\\image.png"), "cats/image.png")

    def test_storage_path_cannot_escape_root(self):
        with self.assertRaises(ValueError):
            self.storage.path_for("../outside.png")

    def test_write_failure_removes_temporary_file(self):
        with patch.object(Path, "replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                self.storage.save(self.dataset_id, "image.png", BytesIO(image_bytes()))
        self.assertFalse(any(path.is_file() for path in self.storage.root.rglob("*")))

    def test_dataset_cleanup_is_repeatable(self):
        self.storage.save(self.dataset_id, "image.png", BytesIO(image_bytes()))
        self.storage.remove_dataset(self.dataset_id)
        self.storage.remove_dataset(self.dataset_id)
        self.assertFalse((self.storage.root / str(self.dataset_id)).exists())


class ImportTransactionTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = ImageStorage(Path(self.directory.name), 1024 * 1024, 1000)
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        # SQLite не поддерживает PostgreSQL-оператор ~; исключаем только этот CHECK.
        metadata = MetaData()
        datasets = Dataset.__table__.to_metadata(metadata)
        for constraint in list(datasets.constraints):
            if constraint.name == "ck_datasets_name_not_blank":
                datasets.constraints.remove(constraint)
        ImageRecord.__table__.to_metadata(metadata)
        metadata.create_all(self.engine)
        self.session = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.session.close)
        self.dataset = Dataset(id=uuid4(), name="Проверка")
        self.session.add(self.dataset)
        self.session.commit()

    def records(self):
        return list(self.session.scalars(select(ImageRecord)))

    def files(self):
        return [path for path in self.storage.root.rglob("*") if path.is_file()]

    def test_mixed_batch_saves_good_file_and_reports_bad_file(self):
        report = import_images(self.session, self.dataset, [upload("ok.png"), upload("bad.png", b"bad")], self.storage)
        self.assertEqual((report.uploaded_count, report.rejected_count), (1, 1))
        self.assertEqual(report.data_revision, 1)
        self.assertEqual(report.errors[0].code, "invalid_image")
        self.assertEqual(report.images[0].label, None)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(len(self.files()), 1)

    def test_duplicate_names_in_batch_and_later_import(self):
        report = import_images(self.session, self.dataset, [upload("ok.png"), upload("ok.png")], self.storage)
        self.assertEqual((report.uploaded_count, report.rejected_count), (1, 1))
        report = import_images(self.session, self.dataset, [upload("ok.png")], self.storage)
        self.assertEqual(report.errors[0].code, "duplicate_filename")
        self.assertEqual(report.data_revision, 1)
        self.assertEqual(len(self.records()), 1)

    def test_same_content_with_different_names_is_allowed(self):
        report = import_images(self.session, self.dataset, [upload("a.png"), upload("b.png")], self.storage)
        self.assertEqual(report.uploaded_count, 2)
        self.assertEqual(report.images[0].sha256, report.images[1].sha256)
        self.assertEqual(report.data_revision, 1)
        self.assertEqual(self.dataset.labels_revision, 0)

    def test_all_invalid_does_not_change_revision(self):
        report = import_images(self.session, self.dataset, [upload("bad.png", b"bad")], self.storage)
        self.assertEqual((report.uploaded_count, report.rejected_count, report.data_revision), (0, 1, 0))
        self.assertEqual(self.files(), [])
        self.assertEqual(self.records(), [])

    def test_commit_failure_rolls_back_metadata_revision_and_files(self):
        with patch.object(self.session, "commit", side_effect=RuntimeError("database failure")):
            with self.assertRaises(RuntimeError):
                import_images(self.session, self.dataset, [upload("ok.png")], self.storage)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.files(), [])
        self.assertEqual(self.dataset.data_revision, 0)

    def test_storage_failure_rolls_back_earlier_files(self):
        original_save = self.storage.save
        def save(dataset_id, filename, source):
            if filename == "second.png":
                raise OSError("disk error")
            return original_save(dataset_id, filename, source)
        with patch.object(self.storage, "save", side_effect=save):
            with self.assertRaises(OSError):
                import_images(self.session, self.dataset, [upload("first.png"), upload("second.png")], self.storage)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.files(), [])
        self.assertEqual(self.dataset.data_revision, 0)

    def test_deleting_dataset_cascades_metadata(self):
        import_images(self.session, self.dataset, [upload("ok.png")], self.storage)
        self.session.delete(self.dataset)
        self.session.commit()
        self.assertEqual(self.session.scalar(select(func.count()).select_from(ImageRecord)), 0)


if __name__ == "__main__":
    unittest.main()
