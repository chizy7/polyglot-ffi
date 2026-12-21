# Simple Example

This is a minimal example showing how to use Polyglot FFI to generate bindings for basic OCaml functions.

## What This Example Shows

- Defining a simple OCaml interface (`.mli`)
- Implementing OCaml functions (`.ml`)
- Generating FFI bindings automatically
- Using the generated bindings from Python

## Files

```
simple/
├── README.md           # This file
├── crypto.mli          # OCaml interface definition
├── crypto.ml           # OCaml implementation
└── generated/          # Generated bindings (after running polyglot-ffi)
```

## Quick Start

### 1. Define Your OCaml Interface

**crypto.mli:**
```ocaml
val encrypt : string -> string
(** Encrypt a string using Caesar cipher *)

val decrypt : string -> string
(** Decrypt a string using Caesar cipher *)

val hash : string -> int
(** Simple hash function *)
```

### 2. Implement Your Functions

**crypto.ml:**
```ocaml
let encrypt s =
  String.map (fun c ->
    if c >= 'a' && c <= 'z' then
      Char.chr ((Char.code c - Char.code 'a' + 3) mod 26 + Char.code 'a')
    else c
  ) s

let decrypt s =
  String.map (fun c ->
    if c >= 'a' && c <= 'z' then
      Char.chr ((Char.code c - Char.code 'a' - 3 + 26) mod 26 + Char.code 'a')
    else c
  ) s

let hash s =
  String.fold_left (fun acc c -> acc * 31 + Char.code c) 0 s

(* Register functions for FFI *)
let () =
  Callback.register "encrypt" encrypt;
  Callback.register "decrypt" decrypt;
  Callback.register "hash" hash
```

### 3. Generate Bindings

From this directory:

```bash
polyglot-ffi generate crypto.mli -o generated/ -n crypto
```

This creates:
- `generated/type_description.ml` - OCaml type definitions
- `generated/function_description.ml` - OCaml ctypes foreign declarations
- `generated/crypto_stubs.c` - C wrapper functions
- `generated/crypto_stubs.h` - C header file
- `generated/crypto_py.py` - Python wrapper
- `generated/dune` - Dune build configuration
- `generated/dune-project` - Dune project file

### 4. Build (Optional - requires OCaml/Dune)

```bash
cd generated
dune build

# This creates libcrypto.so, the shared library that Python loads
```

The build reads `crypto.ml` and `crypto.mli` from this directory. Do not copy them into `generated/`.

### 5. Use from Python

```python
from generated.crypto_py import encrypt, decrypt, hash

# Test encryption
message = "hello"
encrypted = encrypt(message)
print(f"Original: {message}")
print(f"Encrypted: {encrypted}")  # Output: "khoor"

# Test decryption
decrypted = decrypt(encrypted)
print(f"Decrypted: {decrypted}")  # Output: "hello"

# Test hash
hash_value = hash(message)
print(f"Hash: {hash_value}")
```

## What Gets Generated

### OCaml Ctypes (function_description.ml)

```ocaml
open Ctypes

module Functions (F : Ctypes.FOREIGN) = struct
  let encrypt = F.foreign "ml_encrypt" (string @-> returning string)
  let decrypt = F.foreign "ml_decrypt" (string @-> returning string)
  let hash = F.foreign "ml_hash" (string @-> returning int)
end
```

### C Stubs (crypto_stubs.c, crypto_stubs.h)

One exported function per `val`. Strings cross the boundary as length-prefixed buffers, so they may contain any bytes:

```c
void* ml_encrypt(void* input);
void* ml_decrypt(void* input);
int64_t ml_hash(void* input);
```

Each one calls the OCaml function registered under that name and reports an OCaml exception as an error.

### Python Wrapper (crypto_py.py)

```python
def encrypt(input: str) -> str:
    """Call OCaml encrypt function"""
    keep: list = []
    try:
        result = _lib.ml_encrypt(_to_ptr(("string",), input, keep))
        _check_error()
        try:
            return _from_ptr(("string",), result)
        finally:
            _lib.polyglot_free_string(result)
    except Exception as e:
        raise CryptoError(f"encrypt failed: {e}") from e
# ... similar for decrypt and hash
```

A documentation comment (`(** ... *)`) on a `val` replaces the placeholder docstring.

## Key Concepts

### Type Safety
- OCaml types → IR → C types → Python types
- Type hints in Python wrapper
- Compile-time type checking in OCaml

### Memory Safety
- Proper CAMLparam/CAMLreturn macros in C
- Results are copied into Python and then freed by the wrapper
- OCaml exceptions become Python exceptions

### Zero Boilerplate
- Write interface once (`.mli`)
- Generate 100+ lines automatically
- Type-safe, memory-safe, ready to use

## Supported Types 

| OCaml | Python |
|-------|--------|
| `string` | `str` |
| `int` | `int` |
| `float` | `float` |
| `bool` | `bool` |
| `unit` | `None` |
| `'a option` | `Optional[T]` |
| `'a list` | `List[T]` |
| `'a * 'b` | `Tuple[T, U]` |

See [Type Mapping](../../docs/type-mapping.md) for the full list.

## Next Steps

- Try adding more functions to `crypto.mli`
- Regenerate with `polyglot-ffi generate crypto.mli -o generated/ -n crypto`
- Experiment with different types (int, float, bool)
- See [main documentation](../../docs/index.md) for more

## Troubleshooting

**"Command not found: polyglot-ffi"**
```bash
pip install -e ../..  # Install from repo root
```

**"Module not found: crypto_py"**
- Make sure you built the OCaml library with `dune build`
- The Python wrapper expects `libcrypto.so` next to it, and says so if it is missing

**Parse errors**
- Check `.mli` syntax matches `val name : type -> type` format
- Declarations that cannot be bound (nested modules, constants) are skipped with a warning

## Learn More

- [Quickstart Guide](../../docs/quickstart.md)
- [Type Mapping Reference](../../docs/type-mapping.md)
- [Architecture Overview](../../docs/architecture.md)
