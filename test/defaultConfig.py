from typing import *
from dataclasses import dataclass
from runtime_type_checker import check_types
from turing_config import sync_config
from pathlib import Path

SELF = Path(__file__).parent.resolve()


@check_types
@dataclass
@sync_config(SELF / "myConfig.py")
class DefaultConfig:
    mode: Literal["dev", "prod", "test"] = "dev"
    port: int = 8000
