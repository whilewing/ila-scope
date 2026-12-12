"""PyInstaller entry point; keep ila_scope.app loaded as a package module."""
from ila_scope.app import main

if __name__ == "__main__":
    main()
