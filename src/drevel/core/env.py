from __future__ import annotations

import os
from pathlib import Path


def load_dotenv_file(path: str | Path = ".env", *, override: bool = False) -> int:
    """Načíta premenné z lokálneho `.env` súboru bez externých závislostí.

    Nikdy neloguje ani nevracia tajné hodnoty; vracia iba počet nastavených premenných.
    """
    env_path = Path(path)
    if not env_path.exists():
        return 0

    loaded = 0
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue

        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue

        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]

        if override or not os.environ.get(key):
            os.environ[key] = value
            loaded += 1

    return loaded
