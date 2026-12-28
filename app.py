"""
CS2 AutoFragmovie Desktop Launcher Entry Point.
Confines runtime temp/cache directories inside the local application folder before booting CustomTkinter GUI.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import enforce_workspace_temp  # noqa: E402

enforce_workspace_temp()

from ui.main_window import AutoFragmovieApp  # noqa: E402


def main():
    app = AutoFragmovieApp()
    app.mainloop()


if __name__ == "__main__":
    main()
