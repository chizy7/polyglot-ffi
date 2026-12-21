"""
Build real bindings with OCaml and call them from Python.

These tests generate bindings for a small OCaml library, compile them with
dune, and check the values that cross the boundary in both directions. They
are skipped when the OCaml toolchain (dune, ocamlfind, ctypes) is missing.
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from polyglot_ffi.commands.generate import generate_bindings

MLI = """\
type user = { name : string; age : int }
type status = Active | Inactive

val make_user : string -> int -> user
val user_name : user -> string
val user_age : user -> int
val users : int -> user list
val oldest : user list -> user option
val status_of : int -> status
val status_code : status -> int
val collect : unit -> unit
val add_impl : int -> int -> int
val tagged : int -> (user * string) list

type id = int
type label = string
type ids = id list
type session
type table = (string, int) Hashtbl.t

val bump : id -> id
val relabel : label -> label option
val sum_ids : ids -> id
val open_session : int -> session
val session_id : session -> id
val table_of : (label * id) list -> table
val table_get : table -> label -> id option

val wide : int64 -> int64
val narrow : int32 -> int32
val native : nativeint -> nativeint
val wides : int64 list -> int64 option
val mixed : int32 * int64 * nativeint -> nativeint * int64 * int32
val next_char : char -> char
val chars : string -> char list
val implode : char list -> string
val rev_bytes : bytes -> bytes
val chunks : bytes list -> (bytes * int32) list
val digest : string -> bytes

val byte_length : string -> int
val bad_utf8 : unit -> string
val with_nul : unit -> string

val lambda : int -> int
val pass : int -> int
val sys : int -> int
val ctypes : int -> int
val int : float -> int
val str : int -> string
val init : int -> int
val _lib : int -> int
val _to_ptr : int -> int

(* Layouts and constructs the parser has to cope with.
   val commented_out : int -> int
   (* nested comment with a "*)" string *) *)
val labelled : x:int -> y:string -> string
val optional :
  ?scale:int ->
  int ->
  int
val reformatted
  : int
  -> string
  -> (int * string) list [@@ocaml.warning "-32"]
val f' : int -> int  (* primes are valid in OCaml names *)

val to_array : int list -> int array val array_sum : int array -> int
val std_types : String.t -> Int.t -> Bool.t
type 'a box = { mutable v : 'a }
type shape =
  | Circle of float
  | Square
and pen = {
  width : int; (* in pixels; a comment with a semicolon *)
  shape : shape;
}
val box : int -> int box
val unbox : int box -> int
val make_pen : int -> shape option -> pen
val pen_width : pen -> int
val circle : float -> shape
val either : int -> (int, string) result
val either_ok : (int, string) result -> bool
external identity : int -> int = "%identity"
module Inner : sig
  val not_bound : int -> int
end
val version : string

val fail : int -> int
val fail_list : int -> string list
val not_found : string -> string
val missing : int -> int

val add : int -> int -> int
(** Add two integers. *)

(** Add five integers.

    All of them. *)
val add5 : int -> int -> int -> int -> int -> int
val half : float -> float
val negate : bool -> bool
val echo : string -> string
val log : string -> unit
val answer : unit -> int
val unit_mid : int -> unit -> int
val unit_first : unit -> int -> int

val opt_int : int option -> int
val opt_str : string option -> string
val find_int : int -> int option
val find_bool : int -> bool option
val find_float : int -> float option
val find_str : int -> string option
val opt_opt : int -> int option option

val sum : int list -> int
val range : int -> int list
val bools : bool list -> bool list
val floats : float list -> float list
val names : string list -> string list
val zip : int list -> string list -> (int * string) list
val nested : int -> int list list
val deep : int list list list -> int
val opt_list : int -> int list option
val list_opt : unit -> int option list
val tuple_list_in : (string * int) list -> int
val units : unit list -> unit list

val swap : int * string -> string * int
val tup3 : int * bool * float -> float * bool * int
val nest_tuple : (int * (string * bool)) -> ((bool * string) * int)
val tuple_with_list : int -> int * string list
val tuple_with_opt : int -> int * string option
val complex : (string * int list) option list -> (string * int list) option list
"""

ML = """\
type user = { name : string; age : int }
type status = Active | Inactive

let make_user name age = { name; age }
let user_name u = u.name
let user_age u = u.age
let users n = List.init n (fun i -> { name = "user" ^ string_of_int i; age = i })
let oldest = function
  | [] -> None
  | first :: rest -> Some (List.fold_left (fun a b -> if b.age > a.age then b else a) first rest)
let status_of n = if n > 0 then Active else Inactive
let status_code = function Active -> 1 | Inactive -> 0
let collect () = Gc.compact ()
let add_impl a b = a + b
(* every third string is not valid UTF-8, which Python refuses to decode *)
let tagged n =
  List.init n (fun i -> ({ name = "u"; age = i }, if i mod 3 = 2 then "\\xff" else "ok"))

type id = int
type label = string
type ids = id list
type session = { sid : int; mutable hits : int }
type table = (string, int) Hashtbl.t

let bump n = n + 1
let relabel s = if s = "" then None else Some (String.uppercase_ascii s)
let sum_ids = List.fold_left ( + ) 0
let open_session sid = { sid; hits = 0 }
let session_id s = s.hits <- s.hits + 1; s.sid
let table_of pairs =
  let t = Hashtbl.create 8 in
  List.iter (fun (k, v) -> Hashtbl.replace t k v) pairs;
  t
let table_get t k = Hashtbl.find_opt t k

let wide n = Int64.add n 1L
let narrow n = Int32.neg n
let native n = Nativeint.sub n 1n
let wides l = match l with [] -> None | _ -> Some (List.fold_left Int64.add 0L l)
let mixed (a, b, c) = (c, b, a)
let next_char c = Char.chr ((Char.code c + 1) land 255)
let chars s = List.init (String.length s) (String.get s)
let implode l = String.init (List.length l) (List.nth l)
let rev_bytes b = let n = Bytes.length b in Bytes.init n (fun i -> Bytes.get b (n - 1 - i))
let chunks l = List.map (fun b -> (b, Int32.of_int (Bytes.length b))) l
let digest s = Bytes.of_string (Digest.string s)

let byte_length = String.length
let bad_utf8 () = "ok\\xff\\xfe"
let with_nul () = "ab\\000cd"

let lambda n = n + 1
let pass n = n + 2
let sys n = n + 3
let ctypes n = n + 4
let int f = int_of_float f
let str n = string_of_int n
let init n = n + 5
let _lib n = n + 6
let _to_ptr n = n + 7

let labelled ~x ~y = y ^ string_of_int x
let optional ?(scale = 10) n = n * scale
let reformatted n s = List.init n (fun i -> (i, s))
let f' n = n - 1
let to_array = Array.of_list
let array_sum = Array.fold_left ( + ) 0
let std_types s n = String.length s = n
type 'a box = { mutable v : 'a }
type shape = Circle of float | Square
and pen = { width : int; shape : shape }
let box v = { v }
let unbox b = b.v
let make_pen width shape = { width; shape = Option.value shape ~default:Square }
let pen_width p = p.width
let circle r = Circle r
let either n = if n >= 0 then Ok n else Error "negative"
let either_ok = Result.is_ok
external identity : int -> int = "%identity"
module Inner = struct let not_bound n = n end
let version = "1.0"

let fail n = if n > 0 then failwith "boom" else n
let fail_list n = if n > 0 then invalid_arg "bad list" else []
let not_found _ = raise Not_found
(* "missing" is declared in the interface but deliberately not registered *)
let missing n = n

let add a b = a + b
let add5 a b c d e = a + b + c + d + e
let half x = x /. 2.0
let negate b = not b
let echo s = s
let log _ = ()
let answer () = 42
let unit_mid n () = n + 1
let unit_first () n = n + 2

let opt_int = function None -> -1 | Some n -> n
let opt_str = function None -> "none" | Some s -> "some:" ^ s
let find_int n = if n < 0 then None else Some n
let find_bool n = if n < 0 then None else Some (n > 0)
let find_float n = if n < 0 then None else Some (float_of_int n)
let find_str n = if n < 0 then None else Some (string_of_int n)
let opt_opt n = if n < 0 then None else if n = 0 then Some None else Some (Some n)

let sum l = List.fold_left ( + ) 0 l
let range n = List.init n (fun i -> i)
let bools l = List.map not l
let floats l = List.map (fun x -> x *. 2.0) l
let names l = List.map String.uppercase_ascii l
let zip a b = List.combine a b
let nested n = List.init n (fun i -> List.init i (fun j -> j))
let deep l = List.fold_left ( + ) 0 (List.concat (List.concat l))
let opt_list n = if n < 0 then None else Some (List.init n (fun i -> i))
let list_opt () = [ Some 1; None; Some 0 ]
let units l = () :: l
let tuple_list_in l = List.fold_left (fun acc (s, n) -> acc + String.length s + n) 0 l

let swap (n, s) = (s, n)
let tup3 (n, b, f) = (f, b, n)
let nest_tuple (n, (s, b)) = ((b, s), n)
let tuple_with_list n = (n, List.init n string_of_int)
let tuple_with_opt n = (n, if n < 0 then None else Some (string_of_int n))
let complex l = List.rev l

let () =
  Callback.register "make_user" make_user;
  Callback.register "user_name" user_name;
  Callback.register "user_age" user_age;
  Callback.register "users" users;
  Callback.register "oldest" oldest;
  Callback.register "status_of" status_of;
  Callback.register "status_code" status_code;
  Callback.register "collect" collect;
  Callback.register "add_impl" add_impl;
  Callback.register "tagged" tagged;
  Callback.register "bump" bump;
  Callback.register "relabel" relabel;
  Callback.register "sum_ids" sum_ids;
  Callback.register "open_session" open_session;
  Callback.register "session_id" session_id;
  Callback.register "table_of" table_of;
  Callback.register "table_get" table_get;
  Callback.register "wide" wide;
  Callback.register "narrow" narrow;
  Callback.register "native" native;
  Callback.register "wides" wides;
  Callback.register "mixed" mixed;
  Callback.register "next_char" next_char;
  Callback.register "chars" chars;
  Callback.register "implode" implode;
  Callback.register "rev_bytes" rev_bytes;
  Callback.register "chunks" chunks;
  Callback.register "digest" digest;
  Callback.register "byte_length" byte_length;
  Callback.register "bad_utf8" bad_utf8;
  Callback.register "with_nul" with_nul;
  Callback.register "lambda" lambda;
  Callback.register "pass" pass;
  Callback.register "sys" sys;
  Callback.register "ctypes" ctypes;
  Callback.register "int" int;
  Callback.register "str" str;
  Callback.register "init" init;
  Callback.register "_lib" _lib;
  Callback.register "_to_ptr" _to_ptr;
  Callback.register "labelled" labelled;
  Callback.register "optional" optional;
  Callback.register "reformatted" reformatted;
  Callback.register "f'" f';
  Callback.register "to_array" to_array;
  Callback.register "array_sum" array_sum;
  Callback.register "std_types" std_types;
  Callback.register "box" box;
  Callback.register "unbox" unbox;
  Callback.register "make_pen" make_pen;
  Callback.register "pen_width" pen_width;
  Callback.register "circle" circle;
  Callback.register "either" either;
  Callback.register "either_ok" either_ok;
  Callback.register "identity" identity;
  Callback.register "fail" fail;
  Callback.register "fail_list" fail_list;
  Callback.register "not_found" not_found;
  ignore missing;
  Callback.register "add" add;
  Callback.register "add5" add5;
  Callback.register "half" half;
  Callback.register "negate" negate;
  Callback.register "echo" echo;
  Callback.register "log" log;
  Callback.register "answer" answer;
  Callback.register "unit_mid" unit_mid;
  Callback.register "unit_first" unit_first;
  Callback.register "opt_int" opt_int;
  Callback.register "opt_str" opt_str;
  Callback.register "find_int" find_int;
  Callback.register "find_bool" find_bool;
  Callback.register "find_float" find_float;
  Callback.register "find_str" find_str;
  Callback.register "opt_opt" opt_opt;
  Callback.register "sum" sum;
  Callback.register "range" range;
  Callback.register "bools" bools;
  Callback.register "floats" floats;
  Callback.register "names" names;
  Callback.register "zip" zip;
  Callback.register "nested" nested;
  Callback.register "deep" deep;
  Callback.register "opt_list" opt_list;
  Callback.register "list_opt" list_opt;
  Callback.register "tuple_list_in" tuple_list_in;
  Callback.register "units" units;
  Callback.register "swap" swap;
  Callback.register "tup3" tup3;
  Callback.register "nest_tuple" nest_tuple;
  Callback.register "tuple_with_list" tuple_with_list;
  Callback.register "tuple_with_opt" tuple_with_opt;
  Callback.register "complex" complex
"""

# (expression, expected value). Evaluated in a subprocess with the module as `m`.
CASES = [
    # Scalars. OCaml ints are 63 bits wide.
    ("m.add(2, 3)", 5),
    ("m.add(2**31 - 1, 1)", 2**31),
    ("m.add(2**62 - 1, 0)", 2**62 - 1),
    ("m.add(-(2**62), 0)", -(2**62)),
    ("m.add5(1, 2, 3, 4, 5)", 15),
    ("m.half(3.0)", 1.5),
    ("m.half(3)", 1.5),
    ("m.negate(True)", False),
    ("m.negate(False)", True),
    ("m.log('x')", None),
    ("m.answer()", 42),
    ("m.unit_mid(1)", 2),
    ("m.unit_first(1)", 3),
    # Strings, including empty, non-ASCII and embedded NUL
    ("m.echo('hello')", "hello"),
    ("m.echo('')", ""),
    ("m.echo('h\\u00e9llo \\u4e16\\u754c')", "h\u00e9llo \u4e16\u754c"),
    ("m.echo('a\\x00b')", "a\x00b"),
    # Options as parameters and results
    ("m.opt_int(5)", 5),
    ("m.opt_int(0)", 0),
    ("m.opt_int(None)", -1),
    ("m.opt_str('x')", "some:x"),
    ("m.opt_str('')", "some:"),
    ("m.opt_str(None)", "none"),
    ("m.find_int(7)", 7),
    ("m.find_int(0)", 0),
    ("m.find_int(-1)", None),
    ("m.find_bool(1)", True),
    ("m.find_bool(0)", False),
    ("m.find_bool(-1)", None),
    ("m.find_float(0)", 0.0),
    ("m.find_float(-1)", None),
    ("m.find_str(12)", "12"),
    ("m.find_str(-1)", None),
    ("m.opt_opt(-1)", None),
    ("m.opt_opt(3)", 3),
    # Lists
    ("m.sum([1, 2, 3])", 6),
    ("m.sum([])", 0),
    ("m.sum([2**40, -1])", 2**40 - 1),
    ("m.range(4)", [0, 1, 2, 3]),
    ("m.range(0)", []),
    ("m.bools([True, False, True])", [False, True, False]),
    ("m.floats([1.0, 2.5])", [2.0, 5.0]),
    ("m.names(['a', '', 'bc'])", ["A", "", "BC"]),
    ("m.zip([1, 2], ['a', 'b'])", [(1, "a"), (2, "b")]),
    ("m.nested(3)", [[], [0], [0, 1]]),
    ("m.deep([[[1, 2], []], [[3]], []])", 6),
    ("m.opt_list(2)", [0, 1]),
    ("m.opt_list(0)", []),
    ("m.opt_list(-1)", None),
    ("m.list_opt()", [1, None, 0]),
    ("m.tuple_list_in([('a', 1), ('bc', 2)])", 6),
    ("m.tuple_list_in([])", 0),
    ("m.units([None, None])", [None, None, None]),
    # Tuples, including zero, false and negative elements
    ("m.swap((1, 'a'))", ("a", 1)),
    ("m.swap((0, ''))", ("", 0)),
    ("m.swap((-1, 'a'))", ("a", -1)),
    ("m.tup3((0, False, 0.0))", (0.0, False, 0)),
    ("m.tup3((-5, True, -1.5))", (-1.5, True, -5)),
    ("m.nest_tuple((1, ('ab', True)))", ((True, "ab"), 1)),
    ("m.tuple_with_list(3)", (3, ["0", "1", "2"])),
    ("m.tuple_with_list(0)", (0, [])),
    ("m.tuple_with_opt(3)", (3, "3")),
    ("m.tuple_with_opt(-1)", (-1, None)),
    (
        "m.complex([('a', [1, 2]), None, ('', [])])",
        [("", []), None, ("a", [1, 2])],
    ),
    # Named types are passed as handles
    ("m.user_name(m.make_user('bob', 3))", "bob"),
    ("m.user_age(m.make_user('bob', 3))", 3),
    ("[m.user_name(u) for u in m.users(3)]", ["user0", "user1", "user2"]),
    ("m.user_age(m.oldest(m.users(5)))", 4),
    ("m.oldest([])", None),
    # Handles that only the argument refers to are kept alive for the call
    ("m.user_age(m.oldest(m.make_user('u', i) for i in range(50)))", 49),
    ("[m.user_age(u) for u, tag in m.tagged(2)]", [0, 1]),
    # Labels name the Python parameters; an optional argument is an Optional
    ("m.labelled(x=1, y='n')", "n1"),
    ("m.labelled(2, 'n')", "n2"),
    ("(m.optional(None, 3), m.optional(scale=2, arg1=3))", (30, 6)),
    # Declarations spread over several lines, sharing a line, or with attributes
    ("m.reformatted(2, 'a')", [(0, "a"), (1, "a")]),
    ("m.array_sum(m.to_array([1, 2, 3]))", 6),
    ("m.f_prime(10)", 9),
    ("m.std_types('abc', 3)", True),
    ("m.identity(7)", 7),
    # Parameterised, mutually recursive and built-in opaque types are handles
    ("m.unbox(m.box(5))", 5),
    ("(type(m.box(1)).__name__, type(m.to_array([])).__name__)", ("Box", "Array")),
    ("m.pen_width(m.make_pen(4, m.circle(1.5)))", 4),
    ("m.pen_width(m.make_pen(2, None))", 2),
    ("(m.either_ok(m.either(1)), m.either_ok(m.either(-1)))", (True, False)),
    # Comments, nested modules and constants produce no bindings
    ("[n for n in ('commented_out', 'not_bound', 'version') if hasattr(m, n)]", []),
    # Documentation comments become docstrings
    (
        "(m.add.__doc__, m.add5.__doc__)",
        ("Add two integers.", "Add five integers.\n\n    All of them.\n    "),
    ),
    ("m.half.__doc__", "Call OCaml half function"),
    # Type aliases are passed as the type they stand for
    ("m.bump(41)", 42),
    ("(m.relabel('abc'), m.relabel(''))", ("ABC", None)),
    ("m.sum_ids([1, 2, 3])", 6),
    # Abstract types, and aliases of types that cannot be converted, are handles
    ("m.session_id(m.open_session(9))", 9),
    ("type(m.open_session(1)).__name__", "Session"),
    ("m.table_get(m.table_of([('a', 1), ('b', 2)]), 'b')", 2),
    ("m.table_get(m.table_of([]), 'b')", None),
    # Fixed-width integers
    ("m.wide(2**62)", 2**62 + 1),
    ("(m.wide(-(2**63)), m.wide(2**63 - 2))", (-(2**63) + 1, 2**63 - 1)),
    ("(m.narrow(2**31 - 1), m.narrow(-5))", (-(2**31) + 1, 5)),
    ("(m.native(0), m.native(-(2**63) + 1))", (-1, -(2**63))),
    ("(m.wides([2**40, 2**40, -1]), m.wides([]))", (2**41 - 1, None)),
    ("m.mixed((-1, 2**50, 3))", (3, 2**50, -1)),
    # Characters and bytes
    ("(m.next_char('a'), m.next_char('\\xff'), m.next_char('\\x00'))", ("b", "\x00", "\x01")),
    ("m.chars('héllo')", ["h", "Ã", "©", "l", "l", "o"]),
    ("m.implode(['a', '\\x00', 'b'])", "a\x00b"),
    ("m.rev_bytes(b'\\x00\\xff\\x01abc')", b"cba\x01\xff\x00"),
    ("m.rev_bytes(bytearray(b'ab'))", b"ba"),
    ("m.rev_bytes(b'')", b""),
    ("m.chunks([b'', b'\\x00\\x00', b'xyz'])", [(b"", 0), (b"\x00\x00", 2), (b"xyz", 3)]),
    ("(type(m.digest('abc')).__name__, len(m.digest('abc')))", ("bytes", 16)),
    # Strings are byte sequences: nothing is truncated or refused
    ("(m.with_nul(), m.byte_length('a\\x00b'))", ("ab\x00cd", 3)),
    ("m.bad_utf8()", "ok\udcff\udcfe"),
    ("m.byte_length(m.bad_utf8())", 4),
    ("m.echo(m.bad_utf8()) == m.bad_utf8()", True),
    ("m.bad_utf8().encode('utf-8', 'surrogateescape')", b"ok\xff\xfe"),
    ("[t for u, t in m.tagged(3)]", ["ok", "ok", "\udcff"]),
    # Names that are Python keywords, or that the generated module uses itself
    ("(m.lambda_(1), m.pass_(1), m.sys_(1), m.ctypes_(1))", (2, 3, 4, 5)),
    ("(m.int_(3.7), m.str_(12), m.init(1))", (3, "12", 6)),
    ("(m._lib_(1), m._to_ptr_(1))", (7, 8)),
    ("(m.range(3), m.sum(m.range(4)))", ([0, 1, 2], 6)),
    ("[n for n in ('lambda', 'pass', 'int', 'str') if hasattr(m, n)]", []),
    ("m.sys is __import__('sys')", True),
    # "add" and "add_impl" are distinct C symbols
    ("(m.add(1, 2), m.add_impl(3, 4))", (3, 7)),
    ("(m.status_code(m.status_of(1)), m.status_code(m.status_of(0)))", (1, 0)),
    ("(type(m.make_user('a', 1)).__name__, isinstance(m.status_of(1), m.Status))", ("User", True)),
    # A failed call leaves the module usable
    ("[m.fail(0) for _ in range(2)]", [0, 0]),
    # Large values survive the OCaml garbage collector running mid-conversion
    ("len(m.names([str(i) * 20 for i in range(100000)]))", 100000),
    ("m.sum(m.range(200000))", 199999 * 200000 // 2),
    ("m.complex([('k' * 50, list(range(50)))] * 20000)[-1]", ("k" * 50, list(range(50)))),
]

# (expression, text expected in the error). The call must fail before reaching OCaml.
REJECTED = [
    ("m.add(2**62, 0)", "does not fit in an OCaml int"),
    ("m.add(1.5, 0)", "expected int"),
    ("m.sum([1, 'a'])", "expected int"),
    ("m.echo(b'bytes')", "expected str"),
    ("m.swap((1,))", "expected a tuple of 2 elements"),
    ("m.bools([1, 0])", "expected bool"),
    # Handles are typed, and cannot be forged or used after close()
    ("m.user_name(m.status_of(1))", "expected User, got Status"),
    ("m.user_name(12345)", "expected User, got int"),
    ("m.oldest([m.make_user('a', 1), None])", "expected User, got NoneType"),
    ("u = m.make_user('a', 1); u.close(); m.user_name(u)", "User handle is closed"),
    # OCaml exceptions and missing registrations become Python exceptions
    ("m.fail(1)", 'fail failed: Failure("boom")'),
    ("m.fail_list(1)", 'Invalid_argument("bad list")'),
    ("m.not_found('x')", "not_found failed: Not_found"),
    ("m.array_sum(m.box(1))", "expected Array, got Box"),
    ("m.labelled(x='1', y='n')", "expected int, got str"),
    ("m.wide(2**63)", "does not fit in an OCaml int64"),
    ("m.narrow(2**31)", "does not fit in an OCaml int32"),
    ("m.native(-(2**63) - 1)", "does not fit in an OCaml nativeint"),
    ("m.wides([1, 2.0])", "expected int, got float"),
    ("m.next_char('ab')", "expected one character in the range 0-255"),
    ("m.next_char('€')", "expected one character in the range 0-255"),
    ("m.next_char(97)", "expected a one-character str, got int"),
    ("m.rev_bytes('text')", "expected bytes, got str"),
    ("m.echo(b'raw')", "expected str, got bytes"),
    ("m.echo('\\ud800')", "surrogates not allowed"),
    ("m.negate('false')", "expected bool, got str"),
    ("m.negate(1)", "expected bool, got int"),
    ("m.half('1e3')", "expected float, got str"),
    ("m.half(True)", "expected float, got bool"),
    ("m.floats(['2.5'])", "expected float, got str"),
    ("m.missing(1)", "OCaml function 'missing' is not registered"),
    ("m.missing(1)", 'Callback.register "missing" missing'),
]


def _have_toolchain() -> bool:
    if sys.platform == "win32" or not shutil.which("dune") or not shutil.which("ocamlfind"):
        return False
    probe = subprocess.run(
        ["ocamlfind", "query", "ctypes", "ctypes.foreign"], capture_output=True, text=True
    )
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _have_toolchain(), reason="OCaml toolchain not installed")


@pytest.fixture(scope="module")
def bindings(tmp_path_factory) -> Path:
    """Generate and build the bindings once; return the directory holding them."""
    root = tmp_path_factory.mktemp("marshal")
    (root / "shapes.mli").write_text(MLI, encoding="utf-8")
    (root / "shapes.ml").write_text(ML, encoding="utf-8")
    out = root / "generated"
    generate_bindings(
        source_file=str(root / "shapes.mli"),
        output_dir=str(out),
        module_name="shapes",
        target_langs=["python"],
        dry_run=False,
        force=True,
        verbose=False,
    )
    # The sources stay next to the interface; the dune file reads them from there
    build = subprocess.run(["dune", "build"], cwd=out, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    return out


def _evaluate(bindings: Path, body: str) -> subprocess.CompletedProcess:
    """Run Python code against the built module in a fresh interpreter."""
    code = "import shapes_py as m\n" + textwrap.dedent(body)
    return subprocess.run(
        [sys.executable, "-c", code], cwd=bindings, capture_output=True, text=True, timeout=300
    )


def test_stubs_compile_without_warnings(bindings):
    """The generated C is clean under -Wall -Wextra."""
    where = subprocess.run(["ocamlfind", "ocamlc", "-where"], capture_output=True, text=True)
    compiler = shutil.which("cc") or shutil.which("gcc")
    assert compiler, "no C compiler found"
    result = subprocess.run(
        [compiler, "-fsyntax-only", "-Wall", "-Wextra", "-Werror"]
        + ["-I", where.stdout.strip(), "shapes_stubs.c"],
        cwd=bindings,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("expression", "expected"), CASES, ids=[c[0][:60] for c in CASES])
def test_values_round_trip(bindings, expression, expected):
    result = _evaluate(bindings, f"print(repr({expression}))")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == repr(expected)


@pytest.mark.parametrize(("expression", "message"), REJECTED, ids=[c[0] for c in REJECTED])
def test_bad_arguments_are_rejected(bindings, expression, message):
    result = _evaluate(
        bindings,
        f"""
        try:
            {expression}
        except m.ShapesError as error:
            print(error)
        else:
            print("no error")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert message in result.stdout


def test_handles_cannot_be_constructed(bindings):
    result = _evaluate(
        bindings,
        """
        try:
            m.User(1234)
        except TypeError as error:
            print(error)
        """,
    )
    assert result.returncode == 0, result.stderr
    assert "User values are created by OCaml functions" in result.stdout


def test_a_failed_call_does_not_end_the_process(bindings):
    result = _evaluate(
        bindings,
        """
        for _ in range(1000):
            try:
                m.fail(1)
            except m.ShapesError:
                pass
        print(m.add(1, 2), m.echo("still here"))
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "3 still here"


def test_handles_survive_garbage_collection(bindings):
    """Values behind handles stay valid across minor and compacting collections."""
    result = _evaluate(
        bindings,
        """
        first = m.make_user("persistent-user-name", 7)
        people = [m.make_user("user-%d" % i, i) for i in range(1000)]
        for _ in range(300):
            m.range(2000)
        m.collect()
        for _ in range(300):
            m.names(["x" * 100] * 200)
        m.collect()
        assert (m.user_name(first), m.user_age(first)) == ("persistent-user-name", 7)
        assert [m.user_age(p) for p in people] == list(range(1000))
        assert [m.user_name(p) for p in people] == ["user-%d" % i for i in range(1000)]
        print("ok")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_calls_from_many_threads(bindings):
    """Concurrent calls, including failing ones, from threads Python created."""
    result = _evaluate(
        bindings,
        """
        import threading

        errors = []

        def work(seed):
            try:
                for i in range(3000):
                    assert m.sum([1, 2, 3]) == 6
                    assert m.echo("abc") == "abc"
                    user = m.make_user("t%d" % seed, i)
                    assert m.user_age(user) == i
                    assert m.names(["a", "b"]) == ["A", "B"]
                    try:
                        m.fail(1)
                    except m.ShapesError as error:
                        assert "boom" in str(error)
                    else:
                        raise AssertionError("fail(1) did not raise")
            except BaseException as error:
                errors.append(repr(error))

        for _ in range(3):  # threads start and finish several times
            threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        print(errors or "ok")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_closing_a_handle_another_thread_is_using(bindings):
    """close() racing with calls either wins (the call is refused) or waits."""
    result = _evaluate(
        bindings,
        """
        import threading

        outcomes = set()

        def use(users):
            for user in users:
                try:
                    outcomes.add(m.user_age(user) == 7)
                except m.ShapesError as error:
                    outcomes.add("closed" if "handle is closed" in str(error) else str(error))

        def close(users):
            for user in users:
                user.close()

        for _ in range(20):
            users = [m.make_user("u", 7) for _ in range(500)]
            threads = [threading.Thread(target=use, args=(users,)) for _ in range(4)]
            threads.append(threading.Thread(target=close, args=(users,)))
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        print(sorted(outcomes, key=str))
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() in ("[True, 'closed']", "['closed']", "[True]")


def test_returned_values_are_freed(bindings):
    """Repeated calls that return strings, lists and tuples do not grow the process."""
    result = _evaluate(
        bindings,
        """
        import resource

        def rss():
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        def work(rounds):
            for _ in range(rounds):
                m.echo("x" * 10000)
                m.names(["abc"] * 500)
                m.tuple_with_list(200)
                m.complex([("key", [1, 2, 3])] * 200)
                m.find_str(5)
                m.oldest(m.users(100))
                m.tagged(30)
                m.rev_bytes(b"x" * 1000)
                m.chunks([b"abc"] * 50)
                m.wides([1] * 100)
                m.table_get(m.table_of([("k", 1)]), "k")
                try:
                    m.fail(1)
                except m.ShapesError:
                    pass

        work(200)
        before = rss()
        work(3000)
        after = rss()
        unit = 1 if sys.platform == "darwin" else 1024
        print((after - before) * unit)
        """.replace("import resource", "import resource, sys"),
    )
    assert result.returncode == 0, result.stderr
    grown = int(result.stdout.strip())
    # Without frees this workload leaks several hundred megabytes.
    assert grown < 20 * 1024 * 1024, f"memory grew by {grown} bytes"
