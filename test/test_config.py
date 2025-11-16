import pytest
from defaultConfig import DefaultConfig


def test_runtime_check():
    """测试传入无效mode参数时应引发TypeError"""
    with pytest.raises(TypeError):
        DefaultConfig(mode="💩")  # type: ignore


def test_write():
    """写回配置文件"""
    DefaultConfig(mode="prod", port=8080)
