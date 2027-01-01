# Whole-Program HIR Rewrite Pass Design

This pass transforms extracted whole-program HIR JSON **before** Blood emission so that Rust features without direct Blood 0.0.25 equivalents compile to readable, idiomatic, safe Blood without a MIR backend, runtime bridge, or AI.

## Pipeline Position

```
rustc (nightly-2026-12-20) -> HIR JSON -> hir_rewrites.apply_rewrites(ir) -> rust_ir.py -> Blood
```

All rewrites operate strictly on the closed set of items inside the crate (plus `std` helpers). If a rewrite encounters an open/external/unsafe construct that cannot be faithfully closed, it leaves an explicit blocker rather than silently changing semantics.

## 1. `dyn Trait` -> Tagged Enum (Defunctionalized Dispatch)

- **Input:** A trait `T` used as `&dyn T`, `Box<dyn T>`, or `&mut dyn T` with a closed set of local concrete implementors `{A, B, ...}`.
- **Rewrite:**
  1. Synthesize `enum _Dyn_T { A { value: A }, B { value: B }, ... }`.
  2. Replace every `dyn T` / `&dyn T` / `Box<dyn T>` type annotation with `_Dyn_T`.
  3. Wrap coercions `a as &dyn T` (or passing `a` where `dyn T` is expected) in `_Dyn_T.A { value: a }`.
  4. Rewrite every trait method call `x.m(args...)` to a `match x { _Dyn_T.A { value } => A.m(value, args...), ... }`.
- **Blocked when:** Trait has external/unknown implementors, object-safety violations, or unsafe vtable casts.

## 2. Stored Closures -> Captured Data + Dispatch Functions (Defunctionalization)

- **Input:** A closure expression `|p1, ...| body` capturing free locals `{c1: T1, ...}` that is stored in a struct field, variable, collection, or returned from a function (non-capturing closures lower directly to Blood `fn(T) -> R` per Step 2 probe).
- **Rewrite:**
  1. For each unique closure signature group `Sig`, synthesize a closure-env enum `_Clos_Sig` with one variant per closure site carrying its captured fields `{ c1: T1, ... }`.
  2. Emit a top-level dispatch function `fn _clos_call_Sig(env: _Clos_Sig, p1: ..., ...) -> R` that matches on `env` and executes each closure body with captured fields bound.
  3. Rewrite closure creation to construct the corresponding `_Clos_Sig.<Variant>` value.
  4. Rewrite closure invocation `f(args...)` to `_clos_call_Sig(f, args...)`.
- **Blocked when:** Closure captures `&mut` references aliased across multiple live closures, captures `dyn Trait` with open implementors, or is passed to external FFI.

## 3. Specialization for Associated Types and Generic Trait Methods

- **Input:** Trait impls defining `type Assoc = Concrete;` or generic trait methods `fn m<U>(...)` called with concrete type arguments `U = Concrete`.
- **Rewrite:**
  1. Record the map `(ImplType, Trait, AssocName) -> ConcreteType` from HIR impl items.
  2. Substitute `Self::Assoc` and `<T as Trait>::Assoc` with `ConcreteType` in signatures and bodies.
  3. For each concrete instantiation `(ImplType, Method, [ConcreteU, ...])` reachable in the call graph, clone the method body under a mangled concrete name `ImplType__Method__ConcreteU`, substituting type params with concrete types.
  4. Rewrite call sites to invoke the specialized concrete function.
- **Blocked when:** Trait impl is recursive over an unbounded growing type instantiation (monomorphization divergence) or lacks concrete call-site type info.

## 4. Safe Copies for Returned Borrows

- **Input:** Functions or methods returning `&str`, `&[T]`, or `&Field`, or constructing tuples/structs/arrays containing borrowed views into a local or parameter collection.
- **Rewrite:**
  1. Detect borrowed views via `is_non_copy_borrowed_view(node)` (index projections, `as_str`, `as_bytes`, field borrows of non-Copy structs/strings/vecs).
  2. Insert `.clone()` when a non-Copy borrowed view escapes a return position, tuple, struct literal, or array literal, converting the return type to an owned value (`str`, `Vec<T>`, or `T`).
  3. Keep Copy scalars (`i8..i64`, `u8..u64`, `f32`, `f64`, `bool`, `char`, `()`) uncloned.
- **Blocked when:** Function returns `&mut T` intended for in-place mutation by the caller (copying would silently break shared mutation!).

## Behavior Risks & Soundness Rules

| Risk | Why It Matters | Mitigation / Rule |
|---|---|---|
| **Shared mutation** | Rust `&mut T` / `RefCell<T>` / `Rc<RefCell<T>>` allows mutating the same object through aliases. Copying on return or defunctionalizing closures that capture `&mut` would diverge silently. | Only copy immutable borrows (`&T`). Reject/block `RefCell`/`Rc`/aliased `&mut` captures. Use Blood `mut` pass-by-reference for single-owner `&mut` parameters. |
| **Drop order** | Rust runs `Drop::drop` deterministically in reverse declaration order at scope exit (including early `?` / `return` / panic). Blood 0.0.25 has no Rust `Drop` trait hook. | Safe pure-value types without custom `Drop` are unaffected. Any type with a custom `impl Drop` side effect is explicitly **blocked** (`impossible`). |
| **Integer rules** | Rust debug builds panic on overflow; release wraps. Blood defaults to `@overflow(trap)`. `u128`/`i128` are absent in Blood 0.0.25. `usize`/`isize` map to 64-bit. | Keep Blood `@overflow(trap)` for checked arithmetic. Emit explicit `@overflow(wrap)` only for `wrapping_*`. Emulate `u128`/`i128` explicitly in support library or block if unsupported. Bounds-check mixed-width shifts. |
| **Float rules** | IEEE-754 `NaN != NaN`, `-0.0 == +0.0`, `inf`/`-inf`, and rounding/formatting precision (`{:.2}`). | Compare floats via `.to_bits()` in oracle harnesses; use exact IEEE-754 checks (`x != x` for `is_nan`, `x == inf || x == -inf` for `is_infinite`). |
