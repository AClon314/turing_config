from typing import *
from dataclasses import dataclass
from runtime_type_checker import check_types
from turing_config import sync_config

# HACK: pytest
if not __package__:
    __package__ = "turing_config.test"


@check_types
@dataclass
@sync_config(__package__, _file_=__file__)
class Config:
    mode: Literal["dev", "prod", "test"] = "dev"
    port: int = 8000
