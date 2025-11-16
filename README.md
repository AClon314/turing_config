# turning_config

Use program language like python for config, when json/yaml/toml is not enough. This sacrificed runtime safety, so **only run trusted code**(Beware `eval(), exec()` used and `import` packages)

## Usage

see [defaultConfig.py](test/defaultConfig.py)

```python
# defaultConfig.py
from typing import *
from dataclasses import dataclass
from runtime_type_checker import check_types
from turing_config import config
from pathlib import Path

@check_types
@dataclass
@config(package=__package__) # or @config(path=Path(...)) manually
class DefaultConfig:
    mode: Literal["dev", "prod", "test"] = "dev"
    port: int = 8000

# TODO: load by import or importlib?
```

```python
```

```python
# myApp.py
from 
```