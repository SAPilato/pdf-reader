import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_window import app, wait  # noqa: F401

from reader.one_copy import OneCopy


SECOND = """
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from reader.one_copy import OneCopy
app = QCoreApplication([])
copy = OneCopy(Path(sys.argv[1]))
sys.exit(0 if not copy.first and copy.tell_the_other(sys.argv[2]) else 1)
"""


def test_second_start_hands_its_file_to_the_first(app, tmp_path):  # noqa: F811
    first = OneCopy(tmp_path)
    got = []
    first.when_started_again(got.append)
    for path in (r"C:\My files\päper 1.pdf", ""):
        second = subprocess.Popen([sys.executable, "-c", SECOND, str(tmp_path), path], cwd=Path(__file__).parent.parent)
        wait(lambda: second.poll() is not None)
        assert second.returncode == 0 and got[-1] == path
    assert len(got) == 2
    first.close()


def test_closing_lets_the_next_one_start(app, tmp_path):  # noqa: F811
    OneCopy(tmp_path).close()
    again = OneCopy(tmp_path)
    assert again.first
    again.close()


def test_a_start_that_gets_no_answer_does_not_hang(app, tmp_path):  # noqa: F811
    first = OneCopy(tmp_path)
    first._server.close()
    assert not OneCopy(tmp_path).tell_the_other("", seconds=0.5)
    first.close()


def test_other_data_folder_is_a_separate_app(app, tmp_path):  # noqa: F811
    a, b = OneCopy(tmp_path), OneCopy(tmp_path / "..")
    assert a.first and b.first
    a.close(), b.close()
