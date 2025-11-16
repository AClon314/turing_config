"""Usage:
```python
from typing import *
from dataclasses import dataclass
from runtime_type_checker import check_types
from turing_config import sync_config, bind_config
from pathlib import Path

@check_types
@dataclass
@sync_config(package=__package__) # or @config(path=Path(...)) manually
class Config:
    mode: Literal["dev", "prod", "test"] = "dev"
    port: int = 8000

CONFIG = bind_config(Config)
```
"""

from .turing_config import sync_config, bind_config
