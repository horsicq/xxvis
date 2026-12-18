# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from layered_capped import capped

result = capped([sys.argv[1]], sys.argv[2])
print(result.stdout.decode(errors='replace'))
raise SystemExit(result.returncode)
