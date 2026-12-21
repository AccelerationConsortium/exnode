"""
ExNode Type Registry

This module provides discovery and registration of ExNode Types.
Each ExNode Type is a self-contained package with:
  - primitives.py: Base driver class and state constants
  - drivers/: Driver registry and implementations (mock + hardware)
  - service.py: Unit operation handlers (uses core executor and database)
  - models.py: Pydantic request/response models
  - adapters/: REST (required for UI), MCP/Prefect optional

Discovery scans only the **immediate** subdirectories of this package (those not
starting with ``_``). A multi-device ExNode may nest a coupled SUB-DEVICE as a
deeper sub-package with its own ``primitives.py``/``drivers/``/``service.py``
(e.g. ``<parent>/<sub_device>/``); because it is nested, it is intentionally NOT
registered as a standalone ExNode Type — it attaches to its parent and runs on
the parent's single executor thread. See ``docs/MULTI_DEVICE_NODE.md``.

Usage:
    from execution_node.ex_node_types import registry

    # Get all registered ExNode Types
    all_types = registry.get_all()

    # Get a specific ExNode Type
    centrifuge = registry.get('centrifuge')
"""

import importlib
import pkgutil
from pathlib import Path
from typing import ClassVar


class ExNodeTypeInfo:
    """Metadata about an ExNode Type."""

    def __init__(
        self,
        name: str,
        module_path: str,
        has_ui: bool = False,
        has_adapters: bool = False,
        device_roles: list[str] | None = None,
        unit_operations: list[str] | None = None,
    ):
        self.name = name
        self.module_path = module_path
        self.has_ui = has_ui
        self.has_adapters = has_adapters
        self.device_roles = device_roles or []
        self.unit_operations = unit_operations or []

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "module_path": self.module_path,
            "has_ui": self.has_ui,
            "has_adapters": self.has_adapters,
            "device_roles": self.device_roles,
            "unit_operations": self.unit_operations,
        }


class ExNodeTypeRegistry:
    """
    Registry for discovering and accessing ExNode Types.

    ExNode Types are discovered automatically from subdirectories
    of the ex_node_types package.
    """

    _instance = None
    _types: ClassVar[dict[str, ExNodeTypeInfo]] = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._discover_types()
        return cls._instance

    def _discover_types(self):
        """Discover ExNode Types from package subdirectories."""
        package_path = Path(__file__).parent

        for item in package_path.iterdir():
            if item.is_dir() and not item.name.startswith("_"):
                self._register_type(item)

    def _register_type(self, type_dir: Path):
        """Register an ExNode Type from its directory."""
        name = type_dir.name
        module_path = f"execution_node.ex_node_types.{name}"

        # Check for UI and adapters
        has_ui = (type_dir / "ui").exists()
        has_adapters = (type_dir / "adapters").exists()

        # Try to load metadata from __init__.py
        device_roles = []
        unit_operations = []

        try:
            module = importlib.import_module(module_path)
            device_roles = getattr(module, "DEVICE_ROLES", [])
            unit_operations = getattr(module, "UNIT_OPERATIONS", [])
        except ImportError:
            pass

        self._types[name] = ExNodeTypeInfo(
            name=name,
            module_path=module_path,
            has_ui=has_ui,
            has_adapters=has_adapters,
            device_roles=device_roles,
            unit_operations=unit_operations,
        )

    def get(self, name: str) -> ExNodeTypeInfo | None:
        """Get an ExNode Type by name."""
        return self._types.get(name)

    def get_all(self) -> dict[str, ExNodeTypeInfo]:
        """Get all registered ExNode Types."""
        return self._types.copy()

    def list_names(self) -> list[str]:
        """List all registered ExNode Type names."""
        return list(self._types.keys())

    def get_with_ui(self) -> dict[str, ExNodeTypeInfo]:
        """Get ExNode Types that have UI components."""
        return {k: v for k, v in self._types.items() if v.has_ui}

    def refresh(self):
        """Re-discover ExNode Types (useful for development)."""
        self._types.clear()
        self._discover_types()


# Singleton registry instance
registry = ExNodeTypeRegistry()
