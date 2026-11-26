"""Double-click to start Downstream without a console window."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from downstream.__main__ import main  # noqa: E402

raise SystemExit(main())
