# Example 1: Simple Math Library

A basic example demonstrating OCaml → Python bindings for mathematical functions.

## Overview

This example shows:
- Primitive types (int, float)
- Multiple parameters
- Simple function signatures
- Basic project structure

## Project Structure

```
simple-math/
├── README.md
├── polyglot.toml           # Configuration
├── src/
│   ├── math.mli            # OCaml interface
│   └── math.ml             # OCaml implementation
├── generated/              # Auto-generated bindings
└── example.py              # Python usage example
```

## Step 1: Define OCaml Interface

**File: `src/math.mli`**

```ocaml
(** Add two integers *)
val add : int -> int -> int

(** Subtract two integers *)
val subtract : int -> int -> int

(** Multiply two floats *)
val multiply : float -> float -> float

(** Divide two floats *)
val divide : float -> float -> float

(** Calculate power *)
val power : float -> int -> float
```

## Step 2: Implement in OCaml

**File: `src/math.ml`**

```ocaml
let add x y = x + y

let subtract x y = x - y

let multiply x y = x *. y

let divide x y =
  if y = 0.0 then
    failwith "Division by zero"
  else
    x /. y

let power base exp =
  Float.pow base (float_of_int exp)
```

## Step 3: Configure Project

**File: `polyglot.toml`**

```toml
[project]
name = "math"
version = "0.1.0"
description = "Simple math library bindings"

[source]
language = "ocaml"
dir = "src"
files = ["math.mli"]

[[targets]]
language = "python"
output_dir = "generated"
enabled = true
```

## Step 4: Generate Bindings

This directory has a `polyglot.toml`, so from here:

```bash
# Generate bindings for src/math.mli into generated/
polyglot-ffi generate

# Or regenerate on every save during development
polyglot-ffi watch
```

## Step 5: Build OCaml Library

Put your implementation in `src/math.ml`, next to the interface. The generated dune file reads both from `src/`; you do not copy them.

```bash
# Generate and build in one step
polyglot-ffi generate --build

# Or build what is already generated
cd generated && dune build
```

This creates `generated/libmath.so`, which the Python wrapper loads.

## Step 6: Use from Python

**File: `example.py`**

```python
#!/usr/bin/env python3
"""Example usage of math bindings."""

import sys
sys.path.insert(0, 'generated')

from math_py import add, subtract, multiply, divide, power

# Integer operations
print(f"add(5, 3) = {add(5, 3)}")           # 8
print(f"subtract(10, 4) = {subtract(10, 4)}")  # 6

# Float operations
print(f"multiply(2.5, 4.0) = {multiply(2.5, 4.0)}")  # 10.0
print(f"divide(15.0, 3.0) = {divide(15.0, 3.0)}")    # 5.0

# Power
print(f"power(2.0, 10) = {power(2.0, 10)}")  # 1024.0

# Error handling
try:
    result = divide(10.0, 0.0)
except RuntimeError as e:
    print(f"Error: {e}")  # Division by zero
```

Run the example:

```bash
python example.py
```

## Generated Files

After running `polyglot-ffi generate`, you'll have:

### OCaml Functions (`generated/function_description.ml`)

```ocaml
module Functions (F : Ctypes.FOREIGN) = struct
  open F
  let add =
    F.foreign "ml_add"
      (int64_t @-> int64_t @-> returning int64_t)

  let multiply =
    F.foreign "ml_multiply"
      (double @-> double @-> returning double)

  (* ... similar for the other functions *)
end
```

### C Stubs (`generated/math_stubs.c`, `generated/math_stubs.h`)

The header declares one function per `val`, with its documentation comment:

```c
/* Add two integers */
int64_t ml_add(int64_t input, int64_t arg1);
```

The `.c` file implements each of them by calling the OCaml function registered under that name, and reports an OCaml exception as an error instead of crashing.

### Python Wrapper (`generated/math_py.py`)

```python
_lib.ml_add.argtypes = [ctypes.c_int64, ctypes.c_int64]
_lib.ml_add.restype = ctypes.c_int64

def add(input: int, arg1: int) -> int:
    """Add two integers"""
    try:
        result = _lib.ml_add(_check_int(input), _check_int(arg1))
        _check_error()
        return result
    except Exception as e:
        raise MathError(f"add failed: {e}") from e

# ... similar for other functions
```

The docstring comes from the comment in `math.mli`. Parameters are named `input`, `arg1`, ... unless the `.mli` uses labelled arguments (`val add : x:int -> y:int -> int`).

## Key Learnings

### 1. Primitive Types

The example demonstrates all primitive types:
- `int` → Python `int`
- `float` → Python `float`
- Automatic type conversion handled by generated code

### 2. Multiple Parameters

Functions can have multiple parameters:

```ocaml
val add : int -> int -> int
```

Becomes:

```python
def add(x: int, y: int) -> int:
```

### 3. Type Safety

The generated Python code includes type hints:

```python
def power(base: float, exp: int) -> float:
    """Calculate power."""
```

### 4. Error Handling

OCaml exceptions are converted to Python exceptions:

```ocaml
let divide x y =
  if y = 0.0 then failwith "Division by zero"
  else x /. y
```

```python
try:
    result = divide(10.0, 0.0)
except RuntimeError as e:
    print(f"Error: {e}")
```

## Next Steps

After mastering this example:

1. **Add More Functions**: Extend `math.mli` with more operations
2. **Complex Types**: See [crypto-lib](../crypto-lib/) for option types
3. **Lists**: See [data-processing](../data-processing/) for list handling
4. **Records**: See [web-api](../web-api/) for structured data

## Troubleshooting

### Common Issues

**Issue**: `ImportError: No module named 'math_py'`
- **Solution**: Ensure `generated/` is in Python path or run from project root

**Issue**: `ImportError: math_py cannot load the OCaml library libmath.so, which has not been built`
- **Solution**: Run `polyglot-ffi generate --build`, or `dune build` in `generated/`

**Issue**: `TypeError: Required argument 'x' (pos 1) not found`
- **Solution**: Check function signature matches generated bindings

## Resources

- [Polyglot FFI Documentation](https://docs.polyglot-ffi.dev)
- [OCaml Manual](https://ocaml.org/manual/)
- [Python ctypes](https://docs.python.org/3/library/ctypes.html)
