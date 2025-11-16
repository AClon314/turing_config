#!/bin/env python3
"""Configuration synchronization decorator with file watching capabilities."""

import logging
from pathlib import Path
from types import ModuleType
from typing import *  # type: ignore
import libcst as cst
import libcst.matchers as m
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver
from watchdog.events import FileSystemEventHandler, FileSystemEvent
import platformdirs
import importlib.util
import atexit

T = TypeVar("T")


class SyncConfigDecorator(Protocol):
    def __call__(self, cls: Type[T]) -> Type[T]: ...


logging.basicConfig(level=logging.DEBUG)
Log = logging.getLogger(__name__)


def _load_py_file(path: Path) -> ModuleType:
    """Dynamically load the configuration module."""
    spec = importlib.util.spec_from_file_location("config_module", path)
    if not spec or not spec.loader:
        raise ImportError(f"Cannot load config module from {path}")

    config_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config_module)
    return config_module


class CSTValueConverter:
    """Converts Python values to LibCST nodes."""

    @staticmethod
    def convert(value) -> cst.BaseExpression:
        """Convert Python value to appropriate CST node."""
        converters: Dict[Type, Callable[[Any], cst.BaseExpression]] = {
            str: lambda v: cst.SimpleString(f'"{v.replace('"', '\\"')}"'),
            bool: lambda v: cst.Name(str(v).lower()),
            int: lambda v: cst.Integer(str(v)),
            float: lambda v: cst.Float(str(v)),
            type(None): lambda v: cst.Name("None"),
            list: CSTValueConverter._convert_list,
            tuple: CSTValueConverter._convert_tuple,
            dict: CSTValueConverter._convert_dict,
        }

        converter = converters.get(type(value))
        if converter:
            return converter(value)

        # Fallback for unknown types
        try:
            return cst.parse_expression(repr(value))
        except Exception:
            return cst.SimpleString(f'"{repr(value)}"')

    @staticmethod
    def _convert_list(value: List[Any]) -> cst.List:
        """Convert list to CST List node."""
        elements = [CSTValueConverter.convert(item) for item in value]
        return cst.List([cst.Element(item) for item in elements])

    @staticmethod
    def _convert_tuple(value: Tuple[Any, ...]) -> cst.Tuple:
        """Convert tuple to CST Tuple node."""
        elements = [CSTValueConverter.convert(item) for item in value]
        return cst.Tuple([cst.Element(item) for item in elements])

    @staticmethod
    def _convert_dict(value: Dict[Any, Any]) -> cst.Dict:
        """Convert dictionary to CST Dict node."""
        elements: List[cst.DictElement] = []
        for k, v in value.items():
            key_node: cst.BaseExpression = (
                cst.SimpleString(f'"{k}"')
                if isinstance(k, str)
                else cst.Integer(str(k))
            )
            value_node = CSTValueConverter.convert(v)
            elements.append(cst.DictElement(key_node, value_node))
        return cst.Dict(elements)


class FileWatcher:
    """Handles configuration file change monitoring."""

    def __init__(
        self,
        config_instance,
        config_path: Path,
        config_class: Type,
        fields: List[Tuple[str, Type]],
        export_var: str = "CONFIG",
    ) -> None:
        self.config_instance = config_instance
        self.config_path = config_path
        self.config_class = config_class
        self.fields = fields
        self.export_var = export_var

    def start_watching(self) -> None:
        """Start monitoring the configuration file for changes."""
        observer = GlobalObserver.get_instance()
        handler = _FileChangeHandler(
            self.config_instance,
            self.config_path,
            self.config_class,
            self.fields,
            self.export_var,
        )
        observer.schedule(handler, path=str(self.config_path.parent), recursive=False)
        Log.debug(f"Started watching {self.config_path}")


class _FileChangeHandler(FileSystemEventHandler):
    """Internal file change event handler."""

    def __init__(
        self,
        instance,
        path: Path,
        cls: Type,
        fields: List[Tuple[str, Type]],
        export_var: str,
    ) -> None:
        self.instance = instance
        self.path = path
        self.cls = cls
        self.fields = fields
        self.export_var = export_var

    def on_modified(self, event: FileSystemEvent) -> None:
        """Handle file modification events."""
        if not event.is_directory and event.src_path == str(self.path):
            Log.debug(f"Config file changed: {event.src_path}")
            self._reload()

    def _reload(self) -> None:
        """Reload configuration from file and update instance."""
        try:
            config_module = self._load_py_file()
            config_obj = getattr(config_module, self.export_var)
            self._update_ram(config_obj)
            Log.debug("Config reloaded successfully")
        except Exception as e:
            Log.error(f"Failed to reload config: {e}")

    def _load_py_file(self) -> ModuleType:
        """Dynamically load the configuration module."""
        return _load_py_file(self.path)

    def _update_ram(self, config_obj) -> None:
        """Update instance attributes in **RAM memory** from loaded config object from **Disk file**."""
        self.instance._loading_from_file = True
        try:
            for field_name, _ in self.fields:
                if hasattr(config_obj, field_name):
                    new_value = getattr(config_obj, field_name)
                    setattr(self.instance, field_name, new_value)
        finally:
            self.instance._loading_from_file = False


class FileUpdater:
    """Handles configuration file creation and updates."""

    def __init__(
        self,
        instance,
        class_name: str,
        export_var: str = "CONFIG",
        _file_: Optional[str] = None,
        _package_: Optional[str] = None,
    ) -> None:
        self.instance = instance
        self.class_name = class_name
        self.export_var = export_var
        self._file_ = _file_
        self._package_ = _package_

    def create(self, path: Path, fields: List[Tuple[str, Type]]) -> None:
        """Generate initial configuration file."""
        module_code = self._generate_module_code(fields)
        self._write_file(path, module_code)

    def update(self, path: Path, fields: List[Tuple[str, Type]]) -> None:
        """Update existing configuration file with current values."""
        if not path.exists():
            self.create(path, fields)
            return

        source_code = self._read_file(path)
        module = cst.parse_module(source_code)

        visitor = _ConfigVisitor(self.instance, self.class_name, self.export_var)
        new_module = module.visit(visitor)

        if visitor.has_changes():
            self._write_file(path, new_module.code)
            Log.debug(f"Updated fields: {visitor.changed_fields} in {path}")
        else:
            Log.debug("No changes detected, skipping file update")

    def _generate_module_code(self, fields: List[Tuple[str, Type]]) -> str:
        """Generate complete module code for configuration file."""
        if self._package_ and self._file_:
            from pathlib import Path

            module_name = Path(self._file_).stem
            package_name = self._package_ + "." + module_name
        else:
            package_name = getattr(self.instance.__class__, "__module__", "")

        # Function to create CST node for dotted module name
        def create_module_node(dotted_name: str) -> Union[cst.Name, cst.Attribute]:
            parts = dotted_name.split(".")
            if len(parts) == 1:
                return cst.Name(parts[0])
            else:
                node: Union[cst.Name, cst.Attribute] = cst.Name(parts[0])
                for part in parts[1:]:
                    node = cst.Attribute(value=node, attr=cst.Name(part))
                return node

        # Create comment if _file_ is provided
        body = []
        if self._file_:
            comment = cst.EmptyLine(
                comment=cst.Comment(
                    value=f"# Auto-generate turing.config.py from {self._file_}"
                )
            )
            body.append(comment)
            body.append(cst.EmptyLine())  # Add extra newline after comment

        # Create import statement
        import_stmt = cst.SimpleStatementLine(
            [
                cst.ImportFrom(
                    module=create_module_node(package_name) if package_name else None,
                    names=[cst.ImportAlias(name=cst.Name(self.class_name))],
                )
            ]
        )
        body.append(import_stmt)

        # Create constructor call with arguments
        args = self._create_constructor_args(fields)
        call = cst.Call(func=cst.Name(self.class_name), args=args)

        # Create assignment statement
        assign_stmt = cst.SimpleStatementLine(
            [
                cst.Assign(
                    targets=[cst.AssignTarget(cst.Name(self.export_var))], value=call
                )
            ]
        )
        body.append(assign_stmt)

        module = cst.Module(body=body, encoding="utf-8", default_indent="    ")

        return module.code

    def _create_constructor_args(self, fields: List[Tuple[str, Type]]) -> List[cst.Arg]:
        """Create constructor arguments from field values."""
        args: List[cst.Arg] = []
        for field_name, _ in fields:
            field_value = getattr(self.instance, field_name)
            value_node = CSTValueConverter.convert(field_value)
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
        return args

    @staticmethod
    def _read_file(path: Path) -> str:
        """Read file content safely."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except IOError as e:
            Log.error(f"Failed to read {path}: {e}")
            raise

    @staticmethod
    def _write_file(path: Path, content: str) -> None:
        """Write content to file safely."""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except IOError as e:
            Log.error(f"Failed to write to {path}: {e}")
            raise


class _ConfigVisitor(cst.CSTTransformer):
    """LibCST transformer for updating configuration calls."""

    def __init__(self, instance, class_name: str, export_var: str = "CONFIG") -> None:
        self.instance = instance
        self.class_name = class_name
        self.export_var = export_var
        self.changed_fields: Set[str] = set()

    def leave_Call(self, original_node: cst.Call, updated_node: cst.Call) -> cst.Call:
        """Transform function calls matching the configuration class."""
        if not m.matches(updated_node, m.Call(func=m.Name(self.class_name))):
            return updated_node

        new_args: List[cst.Arg] = []
        has_changes = False

        for arg in updated_node.args:
            if not (arg.keyword and m.matches(arg.keyword, m.Name())):
                new_args.append(arg)
                continue

            arg_name = arg.keyword.value
            if not hasattr(self.instance, arg_name):
                new_args.append(arg)
                continue

            field_value = getattr(self.instance, arg_name)
            new_value_node = CSTValueConverter.convert(field_value)

            if self._values_differ(arg.value, new_value_node):
                new_args.append(arg.with_changes(value=new_value_node))
                self.changed_fields.add(arg_name)
                has_changes = True
            else:
                new_args.append(arg)

        return updated_node.with_changes(args=new_args) if has_changes else updated_node

    def has_changes(self) -> bool:
        """Check if any changes were made during transformation."""
        return bool(self.changed_fields)

    @staticmethod
    def _values_differ(
        old_node: cst.BaseExpression, new_node: cst.BaseExpression
    ) -> bool:
        """Compare two CST nodes to detect changes."""
        try:
            return repr(old_node) != repr(new_node)
        except Exception:
            return True  # Conservative approach: assume they differ


class GlobalObserver:
    """Singleton pattern for managing the global file observer."""

    _instance: BaseObserver | None = None

    @classmethod
    def get_instance(cls):
        """Get or create the singleton observer instance."""
        if cls._instance is None:
            cls._instance = Observer()
            cls._instance.start()
            atexit.register(cls._cleanup)
        return cls._instance

    @classmethod
    def _cleanup(cls) -> None:
        """Clean up the observer on program exit."""
        if cls._instance is not None:
            cls._instance.stop()
            cls._instance.join()
            cls._instance = None


def sync_config(
    _package_: Optional[str] = None,
    _name_: Optional[str] = None,
    _file_: Optional[str] = None,
    path: Optional[Union[str, Path]] = None,
    export_var: str = "CONFIG",
) -> SyncConfigDecorator:
    """
    Decorator for synchronizing configuration with file system.

    Args:
        package: Package name for config directory
        name: Config file name (defaults to package name)
        path: Direct path to config file
        export_var: Variable name in config file

    Usage:
        @sync_config(package="myapp")
        @dataclass
        class Config:
            debug: bool = False
            port: int = 8000
    """
    if _package_ and path:
        raise ValueError("package and path cannot both be specified")
    elif _package_:
        config_name = f"{_name_ or _package_}.config.py"
        config_path = platformdirs.user_config_path() / _package_ / config_name
    elif path:
        config_path = Path(path)
    else:
        raise ValueError("package and path cannot both be empty")
    Log.debug(f"Config path: {config_path}")

    def decorator(cls: Type) -> Type:
        # Extract field information
        fields: List[Tuple[str, Type]] = [
            (name, type_) for name, type_ in getattr(cls, "__annotations__", {}).items()
        ]

        # Enhance the class with configuration synchronization
        _enhance_class_with_sync(
            cls, config_path, fields, export_var, _file_, _package_=_package_
        )

        return cls

    return decorator


def _enhance_class_with_sync(
    cls: Type,
    config_path: Path,
    fields: List[Tuple[str, Type]],
    export_var: str,
    _file_: Optional[str],
    _package_: Optional[str] = None,
) -> None:
    """Add synchronization capabilities to the class."""
    cls._file_ = _file_  # Store _file_ on the class
    original_setattr = getattr(cls, "__setattr__", object.__setattr__)
    original_init = getattr(cls, "__init__", None)

    def __setattr__(self, name: str, value) -> None:
        original_setattr(self, name, value)

        # Skip file updates during loading or for non-config fields
        if getattr(self, "_loading_from_file", False) or not any(
            field_name == name for field_name, _ in fields
        ):
            return

        # Update configuration file
        updater = FileUpdater(
            self, cls.__name__, export_var, cls._file_, _package_=_package_
        )
        updater.update(config_path, fields)

    def __init__(self, *args, **kwargs) -> None:
        self._loading_from_file = False

        # Call original constructor if it exists
        if original_init and original_init is not object.__init__:
            original_init(self, *args, **kwargs)
        else:
            # Set attributes from kwargs if no custom __init__
            for key, value in kwargs.items():
                setattr(self, key, value)

        # Start file watching
        watcher = FileWatcher(self, config_path, cls, fields, export_var)
        watcher.start_watching()

    # Replace class methods
    cls.__setattr__ = __setattr__  # type: ignore
    cls.__init__ = __init__


def bind_config(config_class: Type[T]) -> T:
    """
    Load configuration from file and return an instance of the config class.

    Args:
        config_class: The configuration class to instantiate.

    Returns:
        An instance of config_class loaded from the configuration file.
    """
    # Infer package and config path from the class module
    full_module = config_class.__module__
    parts = full_module.split(".")
    if len(parts) < 1:
        raise ValueError(f"Invalid module name: {full_module}")
    _package_ = ".".join(parts[:-1]) if len(parts) > 1 else parts[0]
    config_name = f"{_package_}.config.py"
    config_path = platformdirs.user_config_path() / _package_ / config_name

    # Load the config module
    config_module = _load_py_file(config_path)
    config_obj = getattr(config_module, "CONFIG")
    return config_obj  # type: ignore
