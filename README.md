# tkinter-embed

**Install Tkinter for Windows Embedded Python (AMD64)**

## Installation

### Option 1: Install with `pip.pyz`

1. Download [`pip.pyz`](https://bootstrap.pypa.io/pip/pip.pyz) into your embedded Python folder.

2. Install `tkinter-embed`:

   ```cmd
   .\python.exe pip.pyz install tkinter-embed --target .
   ```

### Option 2: Install with `get-pip.py`

1. Download [`get-pip.py`](https://bootstrap.pypa.io/get-pip.py) into your embedded Python folder and install pip:

   ```cmd
   .\python.exe get-pip.py --target .
   ```

2. Install `tkinter-embed`:

   ```cmd
   .\python.exe -m pip install tkinter-embed --target .
   ```

### Option 3: Manual installation

Download the `data.zip` file for your Python version, then copy all contents of the `cpxxx` directory into your embedded Python folder. Do not copy the `cpxxx` directory itself.

## Build & Publish (Python)

### Build Packages

Build wheels for all supported Python versions:

```cmd
python build_wheels.py
```

Build specific versions or set a custom patch version:

```cmd
python build_wheels.py 3.13 3.14
python build_wheels.py 3.14 --patch 1
```

### Test Installation

```cmd
pip install -v --target embed .\dist\tkinter_embed-3.13.0-cp313-cp313-win_amd64.whl
```

### Publish to PyPI

```cmd
python -m twine upload -u __token__ -p <YOUR_TOKEN> dist/*.whl
```

## Build & Publish (uv)

### Build Packages

Build wheels for all supported Python versions:

```cmd
uv run build_wheels.py
```

Build specific versions or set a custom patch version:

```cmd
uv run build_wheels.py 3.13 3.14
uv run build_wheels.py 3.14 --patch 1
```

### Test Installation

```cmd
uv pip install --python 3.13 --target embed .\dist\tkinter_embed-3.13.1-cp313-cp313-win_amd64.whl
```

### Publish to PyPI

```cmd
uv publish --token <YOUR_TOKEN> dist/*.whl
```

## License

The original code in this repository is released into the public domain.
You may use, copy, modify, and distribute it for any purpose, without permission or attribution.

Tcl/Tk files included in this package are third-party components extracted from the official CPython Windows AMD64 distribution and remain subject to their original licenses. The full license text is included in the distributed package files.
