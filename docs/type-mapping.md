# Type Mapping Reference

**Version:** v0.6.0

Complete guide to type mappings across languages in Polyglot FFI.

## Implementation Status

| Type Category | Status | Notes |
|---------------|--------|-------|
| **Primitives** | Supported | `string`, `bytes`, `char`, `int`, `int32`, `int64`, `nativeint`, `float`, `bool`, `unit` |
| **Option Types** | Supported | `'a option` → `Optional[T]`, as parameters and results |
| **List Types** | Supported | `'a list` → `List[T]`, as parameters and results |
| **Tuple Types** | Supported | `'a * 'b` → `Tuple[T1, T2]`, as parameters and results |
| **Nested containers** | Supported | Any nesting of option, list and tuple, to any depth |
| **Type Aliases** | Supported | `type id = int` is generated as the type it stands for |
| **Record, Variant and Abstract Types** | Opaque handles | Returned as a typed Python handle object that keeps the OCaml value alive; fields are not converted |
| **Type Variables** | Not supported | Rejected at generation time |
| **Undeclared Types** | Not supported | A name that is neither built in nor declared in the `.mli` is rejected by the parser |
| **Function Types** | Not supported | Rejected by the parser |

Option, list and tuple are converted by one recursive scheme, so a shape such as
`(string * int list) option list` works the same way as `int list`. A type that
cannot be converted stops `polyglot-ffi generate` with an error that names the
function, before any file is written.

## Primitive Types

| OCaml | IR | C (top level) | Python | Notes |
|-------|-------|-------|--------|-------|
| `string` | `STRING` | `void*` (`polyglot_string*`) | `str` | UTF-8; length-prefixed, so NUL bytes are preserved. See [Strings and Bytes](#strings-and-bytes) |
| `bytes` | `BYTES` | `void*` (`polyglot_string*`) | `bytes` | Binary data, passed unchanged; `bytearray` is also accepted |
| `char` | `CHAR` | `int` | `str` | One character with a code from 0 to 255 |
| `int` | `INT` | `int64_t` | `int` | Full 63-bit OCaml range; larger Python ints raise `OverflowError` |
| `int32` | `INT32` | `int32_t` | `int` | Out-of-range Python ints raise `OverflowError` |
| `int64` | `INT64` | `int64_t` | `int` | Out-of-range Python ints raise `OverflowError` |
| `nativeint` | `NATIVEINT` | `int64_t` | `int` | 64-bit platforms are assumed |
| `float` | `FLOAT` | `double` | `float` | IEEE 754 |
| `bool` | `BOOL` | `int` | `bool` | 0=false, 1=true |
| `unit` | `UNIT` | `void` | `None` | Not part of the C or Python signature |

## C Representation

Every value crosses the C boundary in one layout, declared in the generated
`<module>_stubs.h`:

```c
typedef union { int64_t i; double d; void* p; } polyglot_slot;
typedef struct { int64_t len; char data[]; } polyglot_string;
typedef struct { int64_t len; polyglot_slot items[]; } polyglot_list;
```

A slot holds one value:

| OCaml type | Slot field | Contents |
|------------|-----------|----------|
| `int`, `int32`, `int64`, `nativeint`, `char`, `bool`, `unit` | `i` | The value (`unit` is 0, `char` is its code) |
| `float` | `d` | The value |
| `string`, `bytes` | `p` | `polyglot_string*` |
| `'a option` | `p` | `NULL` for `None`, else a pointer to one slot holding the value |
| `'a list` | `p` | `polyglot_list*` |
| `'a * 'b * ...` | `p` | An array with one slot per element |
| record, variant, other named type | `p` | Handle: pointer to a GC-rooted box holding the OCaml value |

At the top level of a function, the types that use `i` or `d` are passed as
native C values and everything else as the pointer a slot would hold:

```c
/* val lookup : string -> (int * string) list option */
void* ml_lookup(void* input);
```

### Ownership

- **Arguments** are built and owned by the caller (the Python wrapper) and only
  read by the C stub.
- **Results** are allocated with `malloc`. Each distinct return type has one
  release function, `polyglot_free_<type>`, which frees the whole value. The
  Python wrapper copies the result into Python objects and then calls it, so
  callers of the Python API never manage memory.

```c
void polyglot_free_opt_list_tup2_int_string(void* ptr);
```

- **Handles** are the exception. Each one is a GC root holding one OCaml value
  and is released on its own with `polyglot_release_handle`, so freeing a
  result that contains handles leaves them valid. The Python wrapper ties this
  to the lifetime of the handle object.

### Errors

A stub never lets an OCaml exception escape, because that would end the whole
process. If the OCaml function raises, or was never registered with
`Callback.register`, the stub returns a zero value and stores a message for the
calling thread:

```c
char* polyglot_take_error(void);         /* NULL if the last call succeeded */
void polyglot_free_error(char* message);
```

The Python wrapper checks this after every call and raises the module's error
class, for example `ShapesError: fail failed: Failure("boom")`.

An exception raised while the OCaml module itself starts (a top-level
`let () = ...` that fails) makes `import` raise `ImportError` with the
exception's text.

Two failures cannot be turned into exceptions and still end the process: running
out of memory, and unbounded recursion in OCaml code (`Stack_overflow`), which
overflows the stack of the Python thread that made the call.

### Output and `at_exit`

What OCaml prints is buffered by OCaml. When Python exits, the wrapper calls
`polyglot_flush`, which runs the OCaml `at_exit` functions and so flushes
`stdout` and `stderr`. Output therefore appears at the latest when the process
ends; call `flush stdout`, or print with `print_endline` or `Printf.printf "...%!"`, to see it
earlier. A program that uses the C stubs without the Python wrapper should call
`polyglot_flush()` before it exits.

### Threads

The stubs can be called from any thread. Each call registers the calling thread
with the OCaml runtime if needed and holds the runtime lock while it runs, so
calls from several Python threads are safe and run one at a time. OCaml code is
not run in parallel.

### Conversions

```c
/* C -> OCaml */
Val_long(x)                                   /* int    */
caml_copy_double(x)                           /* float  */
Val_bool(x != 0)                              /* bool   */
caml_alloc_initialized_string(len, data)      /* string */

/* OCaml -> C */
Long_val(v)                                   /* int    */
Double_val(v)                                 /* float  */
Bool_val(v)                                   /* bool   */
memcpy(str->data, String_val(v), len)         /* string, with caml_string_length */
```

The Python wrapper validates arguments before the call: a value of the wrong
type, an `int` outside the OCaml range, or a tuple of the wrong length raises
the module's error class instead of reaching OCaml. Nothing is converted
silently, with one exception: an `int` is accepted where a `float` is expected.
A `bool` must be `True` or `False`, and a `str` is never read as a number.

### Strings and Bytes

An OCaml `string` is a sequence of bytes of any content. Python `str` is text.

- **`string`** is converted as UTF-8. Bytes that are not valid UTF-8 are kept:
  they appear in the Python `str` as lone surrogates (`"\udcff"` for the byte
  `0xFF`) and are turned back into the same bytes when the string is passed to
  OCaml. This is the convention Python itself uses for file names
  (`surrogateescape`). Such a string cannot be printed or encoded as plain
  UTF-8; recover the bytes with `s.encode("utf-8", "surrogateescape")`.
- **`bytes`** is passed unchanged in both directions. Declare a function with
  `bytes` when it handles binary data such as keys, digests or ciphertext:

```ocaml
val digest : string -> bytes      (* let digest s = Bytes.of_string (Digest.string s) *)
```

```python
digest("abc")   # b'\x90\x01P\x98<\xd2O\xb0\xd6\x96?}(\xe1\x7fr'
```

### Type Aliases

```ocaml
type id = int
type ids = id list
val find : ids -> id option      (* generated as: int list -> int option *)
```

An alias is replaced by the type it stands for. An alias of a type that cannot
be converted (`type table = (string, int) Hashtbl.t`, `type t = Foo.t`) and an
abstract type (`type session`) are passed as opaque handles, like records.

The standard library's names for the built-in types are understood: `String.t`
is `string`, `Int64.t` is `int64`, `int List.t` is `int list`, and so on.

### Opaque Types

Any type that cannot be converted is passed as a handle, so a function that
uses one can still be bound:

| In a signature | Python class |
|----------------|--------------|
| `int array`, `string ref`, `(int, string) result`, `exn` | `Array`, `Ref`, `Result`, `Exn` |
| A type from another module: `Buffer.t`, `(string, int) Hashtbl.t` | `Buffer_t`, `Hashtbl_t` |
| A type with parameters declared in the file: `int tree` | `Tree` |
| Polymorphic variants, objects, extensible types, given a name with `type` | the type's name |

The arguments of the type are not checked on the Python side: an `int array`
and a `string array` are both `Array`.

Every other name a signature mentions must be built in or declared in the same
`.mli`; anything else is reported as `Unknown type`.

### Labelled and Optional Arguments

```ocaml
val resize : width:int -> height:int -> image -> image
val connect : ?port:int -> string -> connection
```

```python
resize(width=800, height=600, arg2=img)
connect(None, "localhost")        # port: Optional[int]
```

A label becomes the name of the Python parameter. An optional argument is
passed as an option, so its Python type is `Optional[T]`; it has no default
and must be given, as `None` to use the OCaml default. Arguments are passed in
the order they are declared, so the order in the `.mli` must be the order in
the `.ml`. Parameters without a label are called `input`, `arg1`, `arg2`, ...
by position. A label that is a keyword in C or Python gets a trailing
underscore (`from` becomes `from_`).

### Names

Function names are used unchanged, with two exceptions that would otherwise
break the generated Python module. A trailing underscore is added to:

- Python keywords: `val lambda` is called as `lambda_`, `val pass` as `pass_`.
- Names the generated module uses itself: `sys`, `ctypes`, `struct`,
  `threading`, `int`, `float`, `bool`, `str`, `bytes`, and its private
  (underscore-prefixed) helpers.

Other builtins can be reused freely: a function called `range` or `len` is
generated as `range` and `len`. The C symbol is always `ml_<name>`, and the
library's own exported functions all start with `polyglot_`, so the two cannot
clash. If a value is declared more than once, the last declaration is used, as
in OCaml. A prime is written out: `val f'` is called as `f_prime`.

A label that C or Python cannot use as a parameter name also gets a trailing
underscore: `~from` is passed as `from_`, `~typeof` as `typeof_`.

A module cannot be called `c`, `ctypes`, `type_description`,
`function_description` or `types_generated`: the generated dune library
contains modules of those names. `generate` says so.

### Documentation Comments

```ocaml
(** Image helpers. *)

val resize : width:int -> height:int -> image -> image
(** Resize an image, keeping its aspect ratio. *)
```

```python
>>> help(images_py.resize)
resize(width: int, height: int, arg2: Image) -> Image
    Resize an image, keeping its aspect ratio.
```

A `(** ... *)` comment documents the declaration it touches: the one that ends
on the line above it or on its own line, or the one that starts on the line
below it. A blank line in between detaches it. The text becomes:

- the Python docstring of the function, and a comment above its prototype in
  the C header;
- for a type, the docstring of its handle class;
- for a comment at the top of the file that touches no declaration, the
  docstring of the Python module.

Ordinary comments (`(* ... *)`) and comments on record fields or constructors
are not copied. The text is copied as written, including odoc markup such as
`[code]` and `@param`.

### What Is Not Bound

The parser reads `val`, `external` and `type` declarations at the top level of
the file, however they are laid out, and ignores comments and attributes. The
following are skipped; `polyglot-ffi generate` prints a warning with the line
number for each one that could have been expected to produce a binding:

| Declaration | Result |
|-------------|--------|
| `module M : sig ... end`, `module type`, functors, `class` | Warning; nothing inside is bound |
| `include M` | Warning |
| A constant: `val version : string` | Warning (only functions can be called) |
| An operator: `val ( + ) : ...` | Warning |
| `exception`, `open` | Ignored |

A file in which nothing can be bound produces a warning rather than silently
generating empty bindings.

## Complex Types 

### Option Types

**OCaml:**
```ocaml
val find : string -> string option
val parse : string -> int option
```

**Type Mappings:**

| Language | Type | Representation |
|----------|------|----------------|
| OCaml | `'a option` | `Some x` or `None` |
| IR | `OPTION` | `IRType(kind=OPTION, params=[...])` |
| C | `void*` | `NULL` for `None`, else a pointer to one slot |
| Python | `Optional[T]` | `value` or `None` |
| Rust | `Option<T>` | `Some(value)` or `None` |

**Example:**
```python
# Python
user = find_user("john")  # Returns Optional[User]
if user is not None:
    print(user.name)
```

### List Types

**OCaml:**
```ocaml
val get_all : unit -> string list
val evens : int list -> int list
```

**Type Mappings:**

| Language | Type | Representation |
|----------|------|----------------|
| OCaml | `'a list` | `[x; y; z]` |
| IR | `LIST` | `IRType(kind=LIST, params=[...])` |
| C | `void*` | `polyglot_list*`: a length followed by one slot per element |
| Python | `List[T]` | `[x, y, z]` |
| Rust | `Vec<T>` | `vec![x, y, z]` |

**Example:**
```python
# Python
users = get_all_users()  # Returns List[User]
for user in users:
    print(user.name)
```

### Tuple Types

**OCaml:**
```ocaml
val pair : string -> int * string
val triple : unit -> int * string * float
```

**Type Mappings:**

| Language | Type | Representation |
|----------|------|----------------|
| OCaml | `'a * 'b` | `(x, y)` |
| IR | `TUPLE` | `IRType(kind=TUPLE, params=[...])` |
| C | `void*` | Array with one slot per element |
| Python | `Tuple[T1, T2]` | `(x, y)` |
| Rust | `(T1, T2)` | `(x, y)` |

**Example:**
```python
# Python
name, age = get_name_and_age(user)  # Returns Tuple[str, int]
print(f"{name} is {age} years old")
```

### Record Types

**OCaml:**
```ocaml
type user = {
  name: string;
  age: int;
  email: string option;
}

val create_user : string -> int -> string -> user
val get_name : user -> string
```

**Type Mappings:**

| Language | Type | Representation |
|----------|------|----------------|
| OCaml | `type t = { ... }` | Record with fields |
| IR | `RECORD` | `IRTypeDefinition(kind=RECORD, fields={...})` |
| C | `void*` | Handle that keeps the OCaml value alive |
| Python | `class User` | Generated handle class (no fields) |
| Rust | `struct User` | Rust struct |

**Example:**
```python
# Python (type hint generated)
def create_user(name: str, age: int, email: str) -> User:
    pass

user = create_user("John", 25, "john@example.com")   # <User handle 0x...>
get_name(user)                                        # "John"
```

A handle is an opaque reference: Python cannot read the fields, only pass the
value back to OCaml functions that take a `user`. The OCaml value stays alive
for as long as the Python object does, and is released when the object is
garbage collected or when `user.close()` is called. Passing a handle of the
wrong type, or a closed one, raises the module's error.

The class is named after the type, capitalized (`user` becomes `User`). A
trailing underscore is added if that name is a Python keyword or would hide a
name the module uses, so a type called `none` becomes `None_` and `optional`
becomes `Optional_`.

### Variant Types

**OCaml:**
```ocaml
type result = Ok of string | Error of string
type status = Active | Inactive | Pending

val process : string -> result
val check : user -> status
```

**Type Mappings:**

| Language | Type | Representation |
|----------|------|----------------|
| OCaml | `type t = A \| B of 'a` | Sum type with constructors |
| IR | `VARIANT` | `IRTypeDefinition(kind=VARIANT, variants={...})` |
| C | `void*` | Handle that keeps the OCaml value alive |
| Python | `class Result` | Generated handle class (constructors are not exposed) |
| Rust | `enum Result` | Rust enum |

**Example:**
```python
# Python
result = process("input")  # Returns a Result handle
# Inspect it with OCaml functions you expose, for example
#   val is_ok : result -> bool
```

### Type Variables (Polymorphic Types)

```ocaml
val identity : 'a -> 'a
```

Polymorphic functions are not supported: the C stub would not know how to
convert a value whose type is unknown. `polyglot-ffi generate` reports the
function and stops. Declare a monomorphic version instead, for example
`val identity_int : int -> int`.

### Complex Combinations

**Nested Types:**
```ocaml
val find : string -> user option
val get_optional_lists : unit -> int list option
val process : (int * string) list -> string list option
```

**Python Mappings:**
```python
def find(input: str) -> Optional[User]: ...
def get_optional_lists() -> Optional[List[int]]: ...
def process(pairs: List[Tuple[int, str]]) -> Optional[List[str]]: ...
```

## Complete Type Matrix

### All Supported Types

| OCaml Type | IR Kind | C Type | Python Type | Rust Type |
|------------|---------|--------|-------------|-----------|
| **Primitives** |
| `string` | `PRIMITIVE` | `void*` | `str` | `String` |
| `bytes` | `PRIMITIVE` | `void*` | `bytes` | `Vec<u8>` |
| `char` | `PRIMITIVE` | `int` | `str` | `u8` |
| `int` | `PRIMITIVE` | `int64_t` | `int` | `i64` |
| `int32` | `PRIMITIVE` | `int32_t` | `int` | `i32` |
| `int64` | `PRIMITIVE` | `int64_t` | `int` | `i64` |
| `nativeint` | `PRIMITIVE` | `int64_t` | `int` | `isize` |
| `float` | `PRIMITIVE` | `double` | `float` | `f64` |
| `bool` | `PRIMITIVE` | `int` | `bool` | `bool` |
| `unit` | `PRIMITIVE` | `void` | `None` | `()` |
| **Containers** |
| `'a option` | `OPTION` | `void*` | `Optional[T]` | `Option<T>` |
| `'a list` | `LIST` | `void*` | `List[T]` | `Vec<T>` |
| `'a * 'b` | `TUPLE` | `void*` | `Tuple[T1, T2]` | `(T1, T2)` |
| **Custom** |
| `type t = {...}` | `RECORD` | `void*` | `T` (class) | `struct T` |
| `type t = A \| B` | `VARIANT` | `void*` | `T` (class) | `enum T` |
| **Combined** |
| `int list option` | nested | `void*` | `Optional[List[int]]` | `Option<Vec<i64>>` |
| `(int * string) list` | nested | `void*` | `List[Tuple[int, str]]` | `Vec<(i64, String)>` |
| `int list list` | nested | `void*` | `List[List[int]]` | `Vec<Vec<i64>>` |
| `(string * int list) option list` | nested | `void*` | `List[Optional[Tuple[str, List[int]]]]` | `Vec<Option<(String, Vec<i64>)>>` |
