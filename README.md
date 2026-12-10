# tkinter-embed

**Install Tkinter for Windows Embedded Python (AMD64)**

## Installation

### Option 1: Install with pip

1. Download [`pip.pyz`](https://bootstrap.pypa.io/pip/pip.pyz), or install pip with [`get-pip.py`](https://bootstrap.pypa.io/get-pip.py):

   ```cmd
   python.exe get-pip.py --target your_embed_folder
   ```

2. In your embedded Python folder, install `tkinter-embed`:

   ```cmd
   .\python.exe pip.pyz install tkinter-embed --target .
   ```

### Option 2: Manual installation

Download the `data.zip` file for your Python version, then copy all contents of the `cpxxx` directory into your embedded Python folder. Do not copy the `cpxxx` directory itself.

## Build Packages

Build wheels for all supported Python versions:

```cmd
python build_wheels.py
```

Build specific versions or set a custom patch version:

```cmd
python build_wheels.py 3.13 3.14
python build_wheels.py 3.14 --patch 1
```

## Test Installation

```cmd
pip install -v --target embed .\dist\tkinter_embed-3.13.0-cp313-cp313-win_amd64.whl
```

## Publish to PyPI

```cmd
python -m twine upload dist/*.whl
```

With uv:

```cmd
uv run --with twine python -m twine upload dist/*.whl
```

## License

The original code in this repository is released into the public domain.
You may use, copy, modify, and distribute it for any purpose, without permission or attribution.

Tcl/Tk files included in this package are third-party components extracted from the official CPython Windows AMD64 distribution and remain subject to their original licenses. The full license text is included in the distributed package files.
