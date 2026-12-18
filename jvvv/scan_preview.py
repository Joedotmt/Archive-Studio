"""Capture media during hashing for metadata inspection and offline previews."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import tempfile
from threading import Event

from .archive_job import MediaInput, check_archive_write_locations
from .database import format_timestamp
from .media_metadata import MediaInspectionCancelled
from .preview_cache import PreviewError
from .utils import physical_disk_key


def separate_disks(source, locations, tape_source=False):
    if os.name == "nt" or tape_source:
        other = [physical_disk_key(path) for path in locations]
        if tape_source:
            # LTFS has no disk number. A positively identified disk is separate.
            return all(key is not None for key in other)
        disk = physical_disk_key(source)
        return disk is not None and all(key is not None and key != disk for key in other)
    return all(source.stat().st_dev != path.stat().st_dev for path in locations)


class ScanPreviewPreparation:
    """One encoder, one input being hashed. Only compressed previews accumulate."""

    @classmethod
    def open(cls, source, service, cancelled, tape_source=False):
        scratch = Path(tempfile.gettempdir())
        store = service.root if service is not None else None
        locations = (scratch, store) if store is not None else (scratch,)
        try:
            if not separate_disks(source, locations, tape_source):
                return None
            check_archive_write_locations(source, *locations)
            with ExitStack() as resources:
                inputs = resources.enter_context(tempfile.TemporaryDirectory(prefix="jvvv-scan-input-", dir=scratch))
                outputs = worker = None
                if store is not None:
                    outputs = Path(resources.enter_context(
                        tempfile.TemporaryDirectory(prefix=".jvvv-scan.tmp-", dir=store)
                    ))
                    worker = resources.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="scan-preview"))
                return cls(service, cancelled, Path(inputs), outputs, worker, resources.pop_all(), tape_source)
        except OSError:
            return None

    def __init__(self, service, cancelled, inputs, outputs, worker, resources, tape_source):
        self.service = service
        self.tape_source = tape_source
        self.cancelled = cancelled
        self.inputs = inputs
        self.outputs = outputs
        self.worker = worker
        self.resources = resources
        self.stop = Event()
        self.pending = None
        self.current = None

    def begin(self, kind, suffix, info, previous):
        self.discard_input()
        preview = self.service is not None and kind in {"image", "video"}
        if not preview and not (self.tape_source and kind in {"audio", "video", "image"}):
            return
        try:
            # Avoid reopening a tape file to probe it, even with previews off.
            # Likely cache hits still get the normal full hash validation.
            if (previous is not None and previous["content_hash"]
                    and previous["size_bytes"] == info.st_size
                    and (not self.tape_source or previous["status"] == "complete")
                    and previous["modified_at"] == format_timestamp(info.st_mtime)):
                if not preview:
                    return
                cache = self.service.cache
                if (previous["content_hash_algorithm"] == cache.hash_algorithm
                        and cache.preview_path(kind, previous["content_hash"]).is_file()):
                    return
            if info.st_size > shutil.disk_usage(self.inputs).free // 2:
                return
            self.current = MediaInput(self.inputs, suffix, info.st_size, share_video=kind == "video", check=self._check)
        except (OSError, PreviewError):
            self.discard_input()

    def write(self, block):
        try:
            self.current.write(block)
        except (OSError, MemoryError, ValueError):
            # A growing file can exceed its mapping. Let the hash stability
            # check decide whether to retry the file.
            self.discard_input()

    def _check(self):
        if self.cancelled():
            raise MediaInspectionCancelled("Media inspection cancelled.")

    def _check_worker(self):
        if self.stop.is_set():
            raise MediaInspectionCancelled("Media inspection cancelled.")

    def inspect(self, extractor, extension):
        try:
            return self.current.inspect(extractor, extension, self.cancelled)
        except (OSError, ValueError, MemoryError):
            self.discard_input()
            return None

    def discard_input(self):
        if self.current is not None:
            try:
                self.current.close()
            except OSError:
                pass
            self.current = None

    def output(self, kind, digest):
        name = self.service.cache.preview_path(kind, digest).name
        return self.outputs / digest.hex()[:2] / name

    def submit(self, kind, digest, metadata):
        if self.current is None:
            return
        try:
            if self.service.cache.preview_path(kind, digest).is_file():
                return
            self.finish()  # Bound scratch use while the next file is being hashed.
            if self.stop.is_set():
                return
            output = self.output(kind, digest)
            if not output.exists():
                self.current.check = self._check_worker
                self.pending = self.worker.submit(self._encode, self.current, output, kind, metadata)
                self.current = None  # The worker now owns the input.
        except OSError:
            # A lost scratch or preview drive does not invalidate the hash.
            pass
        finally:
            self.discard_input()

    def _encode(self, captured, output, kind, metadata):
        cancelled = self.stop.is_set
        try:
            if kind == "image":
                self.service.image_generator.generate(captured.materialize(), output, cancel_callback=cancelled)
            elif self.service.video_generator is not None:
                staged = captured.shared is not None
                self.service.video_generator.generate(
                    captured.path if staged else captured.materialize(), output,
                    **({"staged_video": captured} if staged else {}),
                    expected_duration_ms=metadata.duration_ms if metadata else None,
                    video_codec=metadata.video_codec if metadata else None, cancel_callback=cancelled,
                )
        except Exception:
            # Preparation is optional. The normal preview phase diagnoses failures
            # against the original and records the usual per-file outcome.
            output.unlink(missing_ok=True)
        finally:
            captured.close()

    def finish(self):
        if self.pending is not None:
            try:
                # Only the scan thread calls the caller's cancellation callback.
                while not self.pending.done():
                    if self.cancelled():
                        self.stop.set()
                    wait((self.pending,), timeout=0.1)
                self.pending.result()
            except OSError:
                # The captured input or private output vanished during cleanup.
                pass
            finally:
                self.pending = None

    def close(self):
        self.stop.set()
        self.discard_input()
        try:
            self.resources.close()
        except OSError as exc:
            if self.service is not None:
                self.service._log(f"Could not clean up temporary scan previews: {exc}")
