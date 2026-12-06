# The Rust fast paths (scc_native)

`scc_native` is a Rust module built from
[owenbparker/SCCBroadcast-ReWritten](https://github.com/owenbparker/SCCBroadcast-ReWritten)
at the commit in `SCC_NATIVE_REF`. The Windows build checks that repo out at
that commit, builds the wheel with maturin and installs it before the tests
and PyInstaller.

`scc_shared/native.py` uses it for screen capture (Windows Graphics Capture,
GDI, PrintWindow), template matching and Windows text recognition, and falls
back to the Python code whenever it isn't installed or a call can't be done
natively. `SCC_NATIVE=0` turns it off; `SCC_WGC=0` turns off only Windows
Graphics Capture. Settings > Performance shows which paths each program uses.

To move to a newer module, change the commit in `SCC_NATIVE_REF`.
