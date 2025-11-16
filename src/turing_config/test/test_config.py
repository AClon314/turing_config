import pytest
from turing_config import bind_config
from turing_config.test import Config


def test_runtime_check():
    """测试传入无效mode参数时应引发TypeError"""
    with pytest.raises(TypeError, match="has wrong type"):
        Config(mode="💩")  # type: ignore


def test_write():
    """写回配置文件"""
    Config(mode="prod", port=8080)


def test_bind():
    """测试绑定配置类"""
    CONFIG = bind_config(Config)
