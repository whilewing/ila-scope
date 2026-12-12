# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the standalone ILA scope. Build ON WINDOWS host:
#   cd <repo_root>
#   build_app_windows.cmd
# Output: dist\ILA_Scope\ILA_Scope.exe (single folder, double-click to run)
import os

block_cipher = None

a = Analysis(
    ['ila_scope_launcher.py'],
    pathex=[os.path.abspath('.')],
    binaries=[],
    datas=[],
    hiddenimports=['yaml', 'numpy', 'matplotlib', 'tkinter', 'tkinter.filedialog'],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ILA_Scope',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='ILA_Scope',
)
