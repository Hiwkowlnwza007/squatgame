"""Windows compatibility for the unmodified MediaPipe detector."""

from contextlib import contextmanager
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory


@contextmanager
def model_path_for_windows(detector):
    original_path = Path(detector.MODEL_PATH)
    if str(original_path).isascii():
        yield
        return

    # The native model loader on this machine cannot open a Unicode path.
    with TemporaryDirectory(prefix="squat-model-") as directory:
        model_path = Path(directory) / original_path.name
        if not str(model_path).isascii():
            raise RuntimeError("The Windows TEMP folder needs an ASCII path to load this model.")

        copyfile(original_path, model_path)
        detector.MODEL_PATH = model_path
        try:
            yield
        finally:
            detector.MODEL_PATH = original_path
