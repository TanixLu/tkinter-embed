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

Download the `.whl` file for your Python version from [PyPI](https://pypi.org/project/tkinter-embed/), extract it as a `.zip` archive, and copy `_tkinter.pyd`, the `.dll` files, `tkinter/`, and the `tcl/` folder (inside `*.data/data/`) into your embedded Python folder.

## Build & Publish (Python)

### Build Packages

Build wheels for all supported Python versions (downloads and caches official `tcltk.msi` under `.cache/`):

```cmd
python build.py build
```

Build specific versions, set a patch version, or build from `.cache/` offline:

```cmd
python build.py build 3.13 3.14
python build.py build --patch 2
python build.py build --offline --patch 2
```

### Test Installation

```cmd
pip install -v --python-version 3.13 --only-binary=:all: --target embed .\dist\tkinter_embed-3.13.2-cp313-cp313-win_amd64.whl
```

### Publish to PyPI

Verifies git is clean and pushed, rebuilds fresh wheels in `dist/`, and publishes:

```cmd
python build.py publish --patch 2 --tool twine --token <YOUR_TOKEN>
python build.py publish --patch 2 --tool twine --dry-run
```

If `TWINE_PASSWORD` is set in your environment:

```cmd
python build.py publish --patch 2 --tool twine
```

## Build & Publish (uv)

### Build Packages

Build wheels for all supported Python versions:

```cmd
uv run build.py build
```

Build specific versions, set a patch version, or build from `.cache/` offline:

```cmd
uv run build.py build 3.13 3.14
uv run build.py build --patch 2
uv run build.py build --offline --patch 2
```

### Test Installation

```cmd
uv pip install --python 3.13 --target embed .\dist\tkinter_embed-3.13.2-cp313-cp313-win_amd64.whl
```

### Publish to PyPI

```cmd
uv run build.py publish --patch 2 --token <YOUR_TOKEN>
uv run build.py publish --patch 2 --dry-run
```

If `UV_PUBLISH_TOKEN` is set in your environment:

```cmd
uv run build.py publish --patch 2
```

## License

The original code in this repository is released into the public domain.
You may use, copy, modify, and distribute it for any purpose, without permission or attribution.

Tcl/Tk files included in this package are third-party components extracted from the official CPython Windows AMD64 distribution and remain subject to their original licenses. The full license text is included in the distributed package files.
