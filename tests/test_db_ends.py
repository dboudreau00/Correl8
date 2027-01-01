"""A command that used the database says nothing more once it is done."""
import subprocess
import sys


def test_a_command_ends_without_a_word_of_its_own():
    said = subprocess.run([sys.executable, "-c", "from correl8.db import transaction, value\nwith transaction() as conn:\n    print(value(conn, 'SELECT 1'))"],
                          capture_output=True, text=True, timeout=60)
    assert (said.returncode, said.stdout.strip(), said.stderr) == (0, "1", "")
