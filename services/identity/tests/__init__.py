import tempfile
from pathlib import Path

from shared.testing import apply_test_environment

apply_test_environment(UPLOAD_ROOT=str(Path(tempfile.gettempdir()) / "bfs-identity-test"))
