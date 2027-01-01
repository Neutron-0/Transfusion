# HIR Coverage Matrix

Generated from `rustc 1.103.0-nightly (1e69bab43 2026-12-19)` (`nightly-2026-12-20`) in Docker.

**Totals:** `60` handled, `31` blocked, `0` missing (of `91` total HIR kinds).

| Category | Total | Handled | Blocked |
|---|---:|---:|---:|
| `ItemKind` | 17 | 9 | 8 |
| `ExprKind` | 37 | 28 | 9 |
| `PatKind` | 15 | 11 | 4 |
| `StmtKind` | 4 | 4 | 0 |
| `TyKind` | 18 | 8 | 10 |

## `hir::ItemKind` (9/17 handled)

| Variant | Status | Handler / Blocker |
|---|---|---|
| `ExternCrate` | `blocked` | external crate linkage not lowered directly; std-only crates resolved by rustc |
| `Use` | `handled` | rustc_ir.rs:StmtKind::Item (resolved in HIR; skipped at runtime) |
| `Static` | `blocked` | static items (global mutable/const storage) unsupported |
| `Const` | `handled` | rustc_ir.rs:ExprKind::Path (const_ref inline lowering) |
| `Fn` | `handled` | rustc_ir.rs:Extract::after_analysis ItemKind::Fn |
| `Macro` | `handled` | rustc_ir.rs:already expanded before HIR after_analysis |
| `Mod` | `handled` | rustc_ir.rs:tcx.hir_free_items flattens modules; rust_cli_convert.py mangles paths |
| `ForeignMod` | `blocked` | extern FFI blocks unsupported (unsafe/ABI boundary) |
| `GlobalAsm` | `blocked` | global_asm! unsupported (unsafe target-specific assembly) |
| `TyAlias` | `handled` | rustc_ir.rs:tcx typeck resolves aliases transparently in ty_str |
| `Enum` | `handled` | rustc_ir.rs:Extract::after_analysis ItemKind::Enum |
| `Struct` | `handled` | rustc_ir.rs:Extract::after_analysis ItemKind::Struct |
| `Union` | `blocked` | unsafe untagged unions unsupported |
| `Trait` | `blocked` | arbitrary user trait definitions not yet lowered (only Default/Hasher impls) |
| `TraitAlias` | `blocked` | unstable trait_alias feature unsupported |
| `Impl` | `handled` | rustc_ir.rs:Extract::after_analysis ItemKind::Impl (inherent + Default/Hasher + local trait impls w/ assoc_types) |
| `TestBinderConstraints` | `blocked` | rustc internal binder constraint item unsupported |

## `hir::ExprKind` (28/37 handled)

| Variant | Status | Handler / Blocker |
|---|---|---|
| `ConstBlock` | `handled` | rustc_ir.rs:ExprKind::ConstBlock (inline const body lowering) |
| `Array` | `handled` | rustc_ir.rs:ExprKind::Array |
| `Call` | `handled` | rustc_ir.rs:ExprKind::Call |
| `MethodCall` | `handled` | rustc_ir.rs:ExprKind::MethodCall |
| `Use` | `blocked` | ergonomic_clones .use expression unsupported |
| `Tup` | `handled` | rustc_ir.rs:ExprKind::Tup |
| `Binary` | `handled` | rustc_ir.rs:ExprKind::Binary |
| `Unary` | `handled` | rustc_ir.rs:ExprKind::Unary |
| `Lit` | `handled` | rustc_ir.rs:ExprKind::Lit |
| `Cast` | `handled` | rustc_ir.rs:ExprKind::Cast |
| `Type` | `handled` | rustc_ir.rs:ExprKind::Type (unwrap type ascription) |
| `DropTemps` | `handled` | rustc_ir.rs:ExprKind::DropTemps |
| `Let` | `handled` | rustc_ir.rs:ExprKind::If (if_let desugar) |
| `If` | `handled` | rustc_ir.rs:ExprKind::If |
| `Loop` | `handled` | rustc_ir.rs:ExprKind::Loop |
| `Match` | `handled` | rustc_ir.rs:ExprKind::Match (incl. TryDesugar & ForLoopDesugar) |
| `Closure` | `handled` | rustc_ir.rs:ExprKind::Closure (iterator callbacks; stored closures blocked) |
| `Block` | `handled` | rustc_ir.rs:ExprKind::Block |
| `Assign` | `handled` | rustc_ir.rs:ExprKind::Assign |
| `AssignOp` | `handled` | rustc_ir.rs:ExprKind::AssignOp |
| `Field` | `handled` | rustc_ir.rs:ExprKind::Field |
| `Index` | `handled` | rustc_ir.rs:ExprKind::Index |
| `Path` | `handled` | rustc_ir.rs:ExprKind::Path |
| `AddrOf` | `handled` | rustc_ir.rs:ExprKind::AddrOf |
| `Break` | `handled` | rustc_ir.rs:ExprKind::Break (labeled breaks blocked in rust_ir.py) |
| `Continue` | `handled` | rustc_ir.rs:ExprKind::Continue (labeled continues blocked in rust_ir.py) |
| `Ret` | `handled` | rustc_ir.rs:ExprKind::Ret |
| `Become` | `blocked` | unstable explicit tail-call become expression unsupported |
| `InlineAsm` | `blocked` | inline asm! unsupported (unsafe target-specific assembly) |
| `OffsetOf` | `blocked` | offset_of! layout expression unsupported |
| `RawHandle` | `blocked` | rustc internal raw handle expression unsupported |
| `Struct` | `handled` | rustc_ir.rs:ExprKind::Struct (struct update ..base blocked) |
| `Repeat` | `handled` | rustc_ir.rs:ExprKind::Repeat |
| `Yield` | `blocked` | coroutines/generators (yield) unsupported |
| `UnsafeBinderCast` | `blocked` | unstable unsafe binder cast unsupported |
| `ViewProjection` | `blocked` | rustc internal view projection expression unsupported |
| `Err` | `blocked` | compile-error recovery node unsupported |

## `hir::PatKind` (11/15 handled)

| Variant | Status | Handler / Blocker |
|---|---|---|
| `Missing` | `blocked` | missing parameter pattern recovery node unsupported |
| `Wild` | `handled` | rustc_ir.rs:PatKind::Wild |
| `Binding` | `handled` | rustc_ir.rs:PatKind::Binding |
| `Struct` | `handled` | rustc_ir.rs:PatKind::Struct (.. rest blocked) |
| `TupleStruct` | `handled` | rustc_ir.rs:PatKind::TupleStruct (.. rest blocked) |
| `Or` | `handled` | rustc_ir.rs:PatKind::Or |
| `Never` | `blocked` | never pattern (!) unsupported |
| `Tuple` | `handled` | rustc_ir.rs:PatKind::Tuple (.. rest blocked) |
| `Deref` | `handled` | rustc_ir.rs:PatKind::Deref (unwrap deref pattern) |
| `Ref` | `handled` | rustc_ir.rs:PatKind::Ref |
| `Expr` | `handled` | rustc_ir.rs:PatKind::Expr (lit + path) |
| `Guard` | `handled` | rustc_ir.rs:ExprKind::Match arm.guard (inline PatKind::Guard blocked) |
| `Range` | `handled` | rustc_ir.rs:PatKind::Range |
| `Slice` | `blocked` | slice destructuring pattern [a, .., b] unsupported |
| `Err` | `blocked` | compile-error recovery pattern unsupported |

## `hir::StmtKind` (4/4 handled)

| Variant | Status | Handler / Blocker |
|---|---|---|
| `Let` | `handled` | rustc_ir.rs:StmtKind::Let (incl. let_else & let_pat) |
| `Item` | `handled` | rustc_ir.rs:StmtKind::Item (Const/Use allowed; others blocked) |
| `Expr` | `handled` | rustc_ir.rs:StmtKind::Expr |
| `Semi` | `handled` | rustc_ir.rs:StmtKind::Semi |

## `hir::TyKind` (8/18 handled)

| Variant | Status | Handler / Blocker |
|---|---|---|
| `InferDelegation` | `blocked` | unstable fn delegation inferred type unsupported |
| `Slice` | `handled` | rustc_ir.rs:ty_str ty::Slice (&[u8] / Vec<T>) |
| `Array` | `blocked` | fixed-size array type [T; N] not yet lowered generally |
| `Ptr` | `blocked` | raw pointer types (*const T / *mut T) unsupported (unsafe) |
| `Ref` | `handled` | rustc_ir.rs:ty_str ty::Ref (&str, &[u8], &T, &mut T) |
| `FnPtr` | `blocked` | function pointer types fn(...) -> ... unsupported |
| `UnsafeBinder` | `blocked` | unstable unsafe<'a> binder type unsupported |
| `Never` | `handled` | hir_rewrites.py:rewrite_never_and_const_statics (! -> () diverging) |
| `Tup` | `handled` | rustc_ir.rs:ty_str ty::Tuple |
| `Path` | `handled` | rustc_ir.rs:ty_str ty::Adt / ty::Param / primitives |
| `OpaqueDef` | `handled` | rustc_ir.rs:classify_generics (impl Into<String> / impl AsRef<[u8]> params; returns blocked) |
| `TraitAscription` | `blocked` | rustc internal trait ascription type unsupported |
| `TraitObject` | `handled` | hir_rewrites.py:rewrite_dyn_to_enum (closed-world dyn Trait -> tagged enum) |
| `Err` | `blocked` | compile-error recovery type unsupported |
| `Pat` | `blocked` | unstable pattern types unsupported |
| `FieldOf` | `blocked` | rustc internal field_of type unsupported |
| `View` | `blocked` | rustc internal view type unsupported |
| `Infer` | `handled` | rustc_ir.rs:tcx typeck resolves inferred types before ty_str |
