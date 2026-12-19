import json
import logging
import shutil
import threading
import time
from contextlib import contextmanager

from .aws import aws
from .engines import gpu, local
from .media import normalize
from .models import ClipError, Edit

log = logging.getLogger(__name__)


def process(store, settings, job):
    key = job["id"]
    folder = store.clips / key
    options = json.loads(job["request"])
    options.update(title=job["title"])

    def progress(phase):
        store.phase(key, phase)

    try:
        progress("Preparing the video")
        duration, has_audio = normalize(folder)
        if not has_audio and not options["notes"]:
            raise ClipError("This clip has no audio. Add timestamped notes to make a recipe.")
        engine = "cpu" if options["notes"] else settings.engine
        if engine == "cpu" and not options["title"]:
            options["title"] = "Family recipe"
        recipe = {"gpu": gpu, "cpu": local, "aws": aws}[engine](
            folder, options, duration, settings, progress
        )
        recipe["frames"] = len(list(folder.glob("frame_*.jpg")))
        Edit(
            revision=1,
            title=recipe["title"],
            ingredients=recipe["ingredients"],
            steps=recipe["steps"],
        )
        shutil.rmtree(folder / "gpu", ignore_errors=True)
        (folder / "speech.wav").unlink(missing_ok=True)
        store.finish(key, recipe)
    except ClipError as exc:
        store.finish(key, error=str(exc))
    except Exception as exc:
        # Third-party errors sometimes embed transcripts, local paths or signed URLs.
        log.error("Job %s failed (%s)", key, type(exc).__name__)
        store.finish(
            key,
            error="Processing failed. Check the engine setup or try a timestamped transcript.",
        )


@contextmanager
def worker(store, settings):
    stop = threading.Event()

    def work():
        next_cleanup = 0
        while not stop.is_set():
            try:
                if time.monotonic() >= next_cleanup:
                    store.expire(settings.days)
                    next_cleanup = time.monotonic() + 3600
                job = store.claim()
                if job:
                    process(store, settings, job)
                else:
                    stop.wait(0.4)
            except Exception:
                log.exception("Queue unavailable")
                stop.wait(2)

    thread = threading.Thread(target=work, name="recipe-worker", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)
