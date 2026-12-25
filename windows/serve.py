"""Server AHOX di dalam paket Windows. Dijalankan oleh launcher.go: serve.py <port> <port launcher>"""
import os
import socket
import sys
import threading
from pathlib import Path

from streamlit.web import cli


def exit_with_launcher(conn: socket.socket) -> None:
    try:
        conn.recv(1)  # launcher tidak pernah mengirim apa pun; kembali = launcher selesai atau mati
    except OSError:
        pass
    os._exit(0)


if __name__ == "__main__":
    # socket, bukan stdin: di Windows, thread yang membaca stdin mengunci handle itu dan server ikut macet
    launcher = socket.create_connection(("127.0.0.1", int(sys.argv[2])))
    threading.Thread(target=exit_with_launcher, args=(launcher,), daemon=True).start()
    # address 127.0.0.1: tidak memicu dialog Windows Firewall dan tidak terbuka ke jaringan
    sys.argv = ["streamlit", "run", str(Path(__file__).with_name("app_instan.py")), "--server.port", sys.argv[1],
                "--server.address", "127.0.0.1", "--server.headless", "true", "--server.fileWatcherType", "none",
                "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal"]
    cli.main()
