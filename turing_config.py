#!/bin/env python3
import logging
from pathlib import Path
import libcst as cst
import libcst.matchers as m
import watchdog
import platformdirs

logging.basicConfig(level=logging.DEBUG)
Log = logging.getLogger(__name__)


def _create_cst_value(value):
    """根据Python值创建相应的CST节点"""
    if isinstance(value, str):
        # 转义字符串中的引号
        escaped_value = value.replace('"', '\\"')
        return cst.SimpleString(f'"{escaped_value}"')
    elif isinstance(value, bool):
        return cst.Name(str(value).lower())
    elif isinstance(value, int):
        return cst.Integer(str(value))
    elif isinstance(value, float):
        return cst.Float(str(value))
    elif isinstance(value, list):
        elements = [_create_cst_value(item) for item in value]
        return cst.List([cst.Element(item) for item in elements])
    elif isinstance(value, tuple):
        elements = [_create_cst_value(item) for item in value]
        return cst.Tuple([cst.Element(item) for item in elements])
    elif isinstance(value, dict):
        elements = []
        for k, v in value.items():
            key_node = (
                cst.SimpleString(f'"{k}"')
                if isinstance(k, str)
                else cst.Integer(str(k))
            )
            value_node = _create_cst_value(v)
            elements.append(cst.DictElement(key_node, value_node))
        return cst.Dict(elements)
    elif value is None:
        return cst.Name("None")
    else:
        # 对于其他类型，尝试repr表示法而不是强制转换为字符串
        try:
            return cst.parse_expression(repr(value))
        except Exception:
            # 回退到字符串表示
            return cst.SimpleString(f'"{repr(value)}"')


class ConfigVisitor(cst.CSTTransformer):
    def __init__(
        self,
        clsInstance,
        clsName="",
        exportVarName="CONFIG",
    ):
        self.clsName = clsName if clsName else clsInstance.__class__.__name__
        self.instance = clsInstance
        self.changed_fields = set()
        self.exportVarName = exportVarName

    def leave_Call(self, original_node, updated_node):
        # 不匹配目标类名则直接返回原节点
        if not m.matches(updated_node, m.Call(func=m.Name(self.clsName))):
            return updated_node

        # 更新参数
        new_args = []
        has_changes = False

        for arg in updated_node.args:
            # 检查是否有关键字参数
            if not (arg.keyword and m.matches(arg.keyword, m.Name())):
                new_args.append(arg)
                continue

            arg_name = arg.keyword.value
            # 检查参数是否在字段字典中
            if not hasattr(self.instance, arg_name):
                new_args.append(arg)
                continue

            # 获取实例中对应属性的新值
            field_value = getattr(self.instance, arg_name)

            try:
                # 尝试从原始节点获取当前值进行比较
                new_value_node = _create_cst_value(field_value)

                # 简单比较值
                if repr(arg.value) != repr(new_value_node):
                    new_arg = arg.with_changes(value=new_value_node)
                    new_args.append(new_arg)
                    self.changed_fields.add(arg_name)
                    has_changes = True
                else:
                    new_args.append(arg)
            except Exception:
                # 发生异常时保守地更新
                new_value_node = _create_cst_value(field_value)
                new_arg = arg.with_changes(value=new_value_node)
                new_args.append(new_arg)
                self.changed_fields.add(arg_name)
                has_changes = True

        # 只有在确实有变化时才返回新节点
        return updated_node.with_changes(args=new_args) if has_changes else updated_node

    def init(self, path: Path, fields=[]):
        """生成默认配置文件"""
        # 获取包名
        package_name = (
            self.instance.__class__.__module__
            if hasattr(self.instance, "__class__")
            else "__package__"
        )

        # 创建导入语句
        import_stmt = cst.SimpleStatementLine(
            [
                cst.ImportFrom(
                    module=(
                        cst.Name(package_name)
                        if package_name != "__package__"
                        else None
                    ),
                    names=[cst.ImportAlias(name=cst.Name(self.clsName))],
                )
            ]
        )

        # 创建参数列表
        args = []
        for field_name, _ in fields:
            field_value = getattr(self.instance, field_name)
            value_node = _create_cst_value(field_value)
            args.append(
                cst.Arg(
                    keyword=cst.Name(field_name),
                    value=value_node,
                    equal=cst.AssignEqual(
                        whitespace_before=cst.SimpleWhitespace(""),
                        whitespace_after=cst.SimpleWhitespace(""),
                    ),
                )
            )

        # 创建函数调用
        call = cst.Call(func=cst.Name(self.clsName), args=args)

        # 创建赋值语句
        assign_stmt = cst.SimpleStatementLine(
            [
                cst.Assign(
                    targets=[cst.AssignTarget(cst.Name(self.exportVarName))], value=call
                )
            ]
        )

        # 创建模块
        module = cst.Module(
            body=[import_stmt, assign_stmt],
            encoding="utf-8",
            default_indent="    ",
        )

        # 写入文件
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(module.code)
        except IOError as e:
            Log.error(f"{path=}")
            raise


def sync_config(package="", name="", path: str | Path = ""):
    """
    decorator for sync config file.

    Args:
        path (str | Path): path to config file.
        package (str): package name, config will be stored in the user config dir like `~/.config/{package}/{name if name else package}.config.py`.

    Usage:
    ```python
    @check_types
    @dataclass
    @sync_config(package=__package__)   # @sync_config(path=Path('.config.py'))
    class DefaultConfig:
        mode: Literal["dev", "prod", "test"] = "dev"
        port: int = 8000
    ```
    """
    if package and path:
        raise ValueError("package and path can NOT be BOTH specified")
    elif not package and path:
        raise ValueError("package or path must be specified")
    elif package:
        path = (
            platformdirs.user_config_path()
            / package
            / f"{name if name else package}.config.py"
        )
    config = Path(path)
    Log.debug(f"{config=}")
    fields = []

    def decorator(cls):
        # 获取类属性
        for key, value in cls.__annotations__.items():
            fields.append((key, value))

        original_setattr = cls.__setattr__

        def __setattr__(self, name, value):
            Log.debug(f"__setattr__ {name=}")

            # 先设置属性值
            original_setattr(self, name, value)

            # 检查该属性是否是配置字段之一
            is_config_field = any(field_name == name for field_name, _ in fields)

            # 只有当这是配置字段时才更新配置文件
            if is_config_field:
                self._update_config_file(cls, fields, config)

        def _update_config_file(self, cls, fields, config):
            # 如果配置文件不存在，则生成默认配置文件
            if not config.exists():
                Log.debug(f"Create new config: {config}")
                updater = ConfigVisitor(self, cls.__name__)
                updater.init(config, fields)
                return

            # 读取现有的配置文件
            with open(config, "r", encoding="utf-8") as f:
                source_code = f.read()

            # 解析源代码为CST
            module = cst.parse_module(source_code)

            # 创建更新器并应用转换
            updater = ConfigVisitor(self, cls.__name__)
            new_module = module.visit(updater)

            # 只有在确实有更改时才写回文件
            if not updater.changed_fields:
                Log.debug(f"Skipped due to no changes")
                return

            # 写回文件
            with open(config, "w", encoding="utf-8") as f:
                Log.debug(f"{updater.changed_fields=} to {config=}")
                f.write(new_module.code)

        cls.__setattr__ = __setattr__
        # 添加内部方法到类中
        cls._update_config_file = _update_config_file
        return cls

    return decorator
