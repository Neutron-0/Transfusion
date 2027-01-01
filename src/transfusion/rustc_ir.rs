#![feature(rustc_private)]
extern crate rustc_ast;
extern crate rustc_driver;
extern crate rustc_hir;
extern crate rustc_interface;
extern crate rustc_middle;
extern crate rustc_span;

use rustc_ast as ast;
use rustc_hir as hir;
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults};
use std::env;

fn esc(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn def_id_key<'tcx>(tcx: TyCtxt<'tcx>, did: rustc_span::def_id::DefId) -> String {
    let kname = tcx.crate_name(did.krate).to_string();
    let dph = format!("{:?}", tcx.def_path_hash(did));
    let clean: String = dph.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '_').collect();
    format!("{}:{}", kname, clean)
}

fn canonical_def_path<'tcx>(tcx: TyCtxt<'tcx>, did: rustc_span::def_id::DefId) -> String {
    let s = tcx.def_path_str(did);
    if did.is_local() {
        let kname = tcx.crate_name(did.krate).to_string();
        if s.starts_with(&format!("{}::", kname)) || s == kname {
            s
        } else {
            format!("{}::{}", kname, s)
        }
    } else {
        s
    }
}

fn orig_ty_str<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> String {
    match ty.kind() {
        ty::Int(ty::IntTy::Isize) => "isize".to_string(),
        ty::Uint(ty::UintTy::Usize) => "usize".to_string(),
        ty::Ref(_, inner, ast::Mutability::Not) if !matches!(inner.kind(), ty::Str) && !matches!(inner.kind(), ty::Slice(_)) => {
            orig_ty_str(tcx, inner)
        }
        _ => ty_str(tcx, ty),
    }
}

fn is_non_str_ref<'tcx>(ty: Ty<'tcx>) -> bool {
    matches!(ty.kind(), ty::Ref(_, inner, _) if !matches!(inner.kind(), ty::Str | ty::Slice(_)))
}

fn format_type_params_json(params: &[(String, Vec<String>)]) -> String {
    let items: Vec<String> = params
        .iter()
        .map(|(name, bounds)| {
            let bs: Vec<String> = bounds.iter().map(|b| esc(b)).collect();
            format!("{{\"name\":{},\"bounds\":[{}]}}", esc(name), bs.join(","))
        })
        .collect();
    format!("[{}]", items.join(","))
}

fn classify_generics<'tcx>(
    tcx: TyCtxt<'tcx>,
    def_id: rustc_span::def_id::DefId,
    is_async: bool,
    kind_label: &str,
    only_own: bool,
) -> Result<(Vec<(String, Vec<String>)>, bool), String> {
    let generics = tcx.generics_of(def_id);
    let mut type_params: Vec<(String, Vec<String>)> = Vec::new();
    let mut param_idx_map: Vec<(u32, usize)> = Vec::new();
    let mut has_lifetime = false;
    let mut has_impl_trait = false;
    for param in &generics.own_params {
        match param.kind {
            ty::GenericParamDefKind::Lifetime => {
                has_lifetime = true;
            }
            ty::GenericParamDefKind::Const { .. } => {
                return Err(format!("const generic {} unsupported", kind_label));
            }
            ty::GenericParamDefKind::Type { .. } => {
                let pname = param.name.as_str().to_string();
                if pname.starts_with("impl ") {
                    has_impl_trait = true;
                }
                param_idx_map.push((param.index, type_params.len()));
                type_params.push((pname, Vec::new()));
            }
        }
    }
    if is_async {
        if !type_params.is_empty() {
            return Err(format!("async generic {} unsupported", kind_label));
        }
        return Err(format!("async {} unsupported", kind_label));
    }
    if !only_own && generics.parent.is_some() && type_params.is_empty() {
        return Ok((type_params, has_lifetime));
    }
    if has_lifetime && !type_params.is_empty() {
        return Err(format!("lifetime-parameterized generic {} unsupported", kind_label));
    }
    let predicates = tcx.clauses_of(def_id);
    for (pred, _span) in predicates.clauses {
        match pred.kind().skip_binder() {
            ty::ClauseKind::Trait(tp) => {
                let trait_did = tp.trait_ref.def_id;
                if tcx.lang_items().sized_trait() == Some(trait_did) {
                    continue;
                }
                let trait_name = tcx.item_name(trait_did).to_string();
                let trait_path = tcx.def_path_str(trait_did);
                if trait_name == "MetaSized" {
                    continue;
                }
                if trait_path.contains("::ops::")
                    && matches!(trait_name.as_str(), "Fn" | "FnMut" | "FnOnce")
                {
                    return Err(format!(
                        "closure-bounded generic {} unsupported (requires {})",
                        kind_label, trait_name
                    ));
                }
                if matches!(
                    trait_name.as_str(),
                    "Future" | "AsyncRead" | "AsyncWrite" | "AsyncSeek" | "AsyncBufRead" | "AsyncIterator" | "Stream"
                ) {
                    return Err(format!(
                        "async generic {} unsupported (requires {})",
                        kind_label, trait_name
                    ));
                }
                if matches!(
                    trait_path.as_str(),
                    "core::convert::AsRef" | "std::convert::AsRef"
                ) && tp.trait_ref.args.len() == 2 {
                    let target_s = ty_str(tcx, tp.trait_ref.args.type_at(1));
                    if target_s == "[u8]" || target_s == "&[u8]" {
                        if let ty::Param(p) = tp.trait_ref.self_ty().kind() {
                            if let Some((_, ti)) = param_idx_map.iter().find(|(pi, _)| *pi == p.index) {
                                let bounds = &mut type_params[*ti].1;
                                if !bounds.iter().any(|b| b == "AsRef:[u8]") {
                                    bounds.push("AsRef:[u8]".to_string());
                                }
                                continue;
                            }
                        }
                    }
                }
                if matches!(
                    trait_path.as_str(),
                    "core::convert::Into" | "std::convert::Into"
                ) && tp.trait_ref.args.len() == 2 {
                    let target_s = ty_str(tcx, tp.trait_ref.args.type_at(1));
                    if target_s == "String" || target_s == "str" {
                        if let ty::Param(p) = tp.trait_ref.self_ty().kind() {
                            if let Some((_, ti)) = param_idx_map.iter().find(|(pi, _)| *pi == p.index) {
                                let bounds = &mut type_params[*ti].1;
                                if !bounds.iter().any(|b| b == "Into:str") {
                                    bounds.push("Into:str".to_string());
                                }
                                continue;
                            }
                        }
                    }
                }
                let is_copy = tcx.lang_items().copy_trait() == Some(trait_did);
                let is_eq = matches!(
                    trait_path.as_str(),
                    "core::cmp::PartialEq" | "std::cmp::PartialEq" | "core::cmp::Eq" | "std::cmp::Eq"
                );
                let self_ty = tp.trait_ref.self_ty();
                let simple_eq_rhs = !is_eq
                    || tp.trait_ref.args.len() == 1
                    || (tp.trait_ref.args.len() == 2
                        && tp.trait_ref.args.type_at(1) == self_ty);
                if (is_copy || (is_eq && simple_eq_rhs)) && !has_impl_trait {
                    if let ty::Param(p) = self_ty.kind() {
                        let pname = p.name.as_str();
                        if let Some((_, bounds)) = type_params.iter_mut().find(|(n, _)| n == pname) {
                            let bound_name = if is_copy { "Copy" } else { "std.Eq" };
                            if !bounds.iter().any(|b| b == bound_name) {
                                bounds.push(bound_name.to_string());
                            }
                            continue;
                        }
                    }
                }
                return Err(format!(
                    "trait-bounded generic {} unsupported (requires {})",
                    kind_label, trait_name
                ));
            }
            ty::ClauseKind::RegionOutlives(_) | ty::ClauseKind::TypeOutlives(_) => {
                if !type_params.is_empty() {
                    return Err(format!(
                        "lifetime-bounded generic {} unsupported",
                        kind_label
                    ));
                }
            }
            _ => {
                return Err(format!(
                    "trait-bounded generic {} unsupported (complex where predicate)",
                    kind_label
                ));
            }
        }
    }
    if has_impl_trait && type_params.iter().any(|(n, bs)| n.starts_with("impl ") && bs.iter().all(|b| b != "Into:str" && b != "AsRef:[u8]")) {
        return Err(format!("trait-bounded generic {} unsupported (impl Trait)", kind_label));
    }
    Ok((type_params, has_lifetime))
}

fn adt_base_name<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<String> {
    match ty.kind() {
        ty::Adt(adt, _) => Some(tcx.item_name(adt.did()).to_string()),
        _ => None,
    }
}

fn ty_str<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> String {
    match ty.kind() {
        ty::Int(ty::IntTy::Isize) => "i64".to_string(),
        ty::Uint(ty::UintTy::Usize) => "u64".to_string(),
        ty::Int(i) => i.name_str().to_string(),
        ty::Uint(u) => u.name_str().to_string(),
        ty::Float(f) => f.name_str().to_string(),
        ty::Bool => "bool".to_string(),
        ty::Str => "str".to_string(),
        ty::Param(p) => p.name.to_string(),
        ty::Ref(_, inner, mutbl) => {
            if matches!(inner.kind(), ty::Str) && matches!(mutbl, ast::Mutability::Not) {
                "str".to_string()
            } else if matches!(inner.kind(), ty::Slice(elem) if matches!(elem.kind(), ty::Uint(ty::UintTy::U8)))
                && matches!(mutbl, ast::Mutability::Not)
            {
                "&[u8]".to_string()
            } else if matches!(mutbl, ast::Mutability::Not) {
                // Blood parameters borrow by default: `&T` maps to `T`.
                ty_str(tcx, inner)
            } else {
                format!("&mut {}", ty_str(tcx, inner))
            }
        }
        ty::Tuple(ts) if ts.is_empty() => "()".to_string(),
        ty::Adt(adt, args) if args.is_empty() => {
            let p = tcx.def_path_str(adt.did());
            if p.ends_with("::String") {
                "String".to_string()
            } else {
                tcx.item_name(adt.did()).to_string()
            }
        }
        ty::Adt(adt, args) => {
            let p = tcx.def_path_str(adt.did());
            if !p.starts_with("std::") && !p.starts_with("core::") && !p.starts_with("alloc::")
                && args.types().count() == args.len()
            {
                let name = tcx.item_name(adt.did()).to_string();
                let targs: Vec<String> = args.types().map(|a| ty_str(tcx, a)).collect();
                format!("{}<{}>", name, targs.join(", "))
            } else {
                format!("{}", ty)
            }
        }
        _ => format!("{}", ty),
    }
}

fn pat_json<'tcx>(tcx: TyCtxt<'tcx>, typeck: &TypeckResults<'tcx>, pat: &hir::Pat<'tcx>) -> String {
    match pat.kind {
        hir::PatKind::Binding(_, _, ident, None) => {
            format!("{{\"kind\":\"bind\",\"name\":{}}}", esc(ident.name.as_str()))
        }
        hir::PatKind::Wild => "{\"kind\":\"wild\"}".to_string(),
        hir::PatKind::Ref(inner, _, _) => pat_json(tcx, typeck, inner),
        hir::PatKind::Deref(inner) => pat_json(tcx, typeck, inner),
        hir::PatKind::TupleStruct(qpath, pats, dd) => {
            if dd.as_opt_usize().is_some() {
                return "{\"kind\":\"unsupported\",\"reason\":\".. in tuple struct pattern\"}".to_string();
            }
            let res = typeck.qpath_res(&qpath, pat.hir_id);
            let (name, did_s, dpath_s) = match res {
                hir::def::Res::Def(_, did) => (tcx.def_path_str(did), def_id_key(tcx, did), canonical_def_path(tcx, did)),
                _ => ("unknown".to_string(), String::new(), String::new()),
            };
            let items: Vec<String> = pats.iter().map(|p| pat_json(tcx, typeck, p)).collect();
            format!("{{\"kind\":\"tuple_struct\",\"path\":{},\"def_id\":{},\"def_path\":{},\"pats\":[{}]}}", esc(&name), esc(&did_s), esc(&dpath_s), items.join(","))
        }
        hir::PatKind::Struct(qpath, fields, rest) => {
            if rest.is_some() {
                return "{\"kind\":\"unsupported\",\"reason\":\".. in struct pattern\"}".to_string();
            }
            let res = typeck.qpath_res(&qpath, pat.hir_id);
            let (name, did_s, dpath_s) = match res {
                hir::def::Res::Def(_, did) => (tcx.def_path_str(did), def_id_key(tcx, did), canonical_def_path(tcx, did)),
                _ => ("unknown".to_string(), String::new(), String::new()),
            };
            let fs: Vec<String> = fields.iter()
                .map(|f| format!("{{\"name\":{},\"pat\":{}}}", esc(f.ident.name.as_str()), pat_json(tcx, typeck, f.pat)))
                .collect();
            format!("{{\"kind\":\"struct\",\"path\":{},\"def_id\":{},\"def_path\":{},\"fields\":[{}]}}", esc(&name), esc(&did_s), esc(&dpath_s), fs.join(","))
        }
        hir::PatKind::Or(pats) => {
            let items: Vec<String> = pats.iter().map(|p| pat_json(tcx, typeck, p)).collect();
            format!("{{\"kind\":\"or\",\"pats\":[{}]}}", items.join(","))
        }
        hir::PatKind::Tuple(pats, dd) => {
            if dd.as_opt_usize().is_some() {
                return "{\"kind\":\"unsupported\",\"reason\":\".. in tuple pattern\"}".to_string();
            }
            let items: Vec<String> = pats.iter().map(|p| pat_json(tcx, typeck, p)).collect();
            format!("{{\"kind\":\"tuple\",\"pats\":[{}]}}", items.join(","))
        }
        hir::PatKind::Range(lo_opt, hi_opt, end) => {
            let pat_expr_lit = |pe: &hir::PatExpr<'tcx>| -> Option<(String, String)> {
                if let hir::PatExprKind::Lit { lit, negated } = pe.kind {
                    let val = match lit.node {
                        ast::LitKind::Int(v, _) => format!("{}{}", if negated { "-" } else { "" }, v.get()),
                        ast::LitKind::Byte(b) if !negated => b.to_string(),
                        ast::LitKind::Char(c) if !negated => (c as u32).to_string(),
                        _ => return None,
                    };
                    let l_ty = ty_str(tcx, typeck.pat_ty(pat));
                    return Some((l_ty, val));
                }
                None
            };
            let lo_json = match lo_opt.and_then(pat_expr_lit) {
                Some((t, v)) => format!("{{\"ty\":{},\"value\":{}}}", esc(&t), esc(&v)),
                None if lo_opt.is_none() => "null".to_string(),
                None => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported range pattern start\"}".to_string(),
            };
            let hi_json = match hi_opt.and_then(pat_expr_lit) {
                Some((t, v)) => format!("{{\"ty\":{},\"value\":{}}}", esc(&t), esc(&v)),
                None if hi_opt.is_none() => "null".to_string(),
                None => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported range pattern end\"}".to_string(),
            };
            let incl = matches!(end, hir::RangeEnd::Included);
            format!("{{\"kind\":\"range\",\"lo\":{},\"hi\":{},\"inclusive\":{}}}", lo_json, hi_json, incl)
        }
        hir::PatKind::Expr(pat_expr) => {
            match pat_expr.kind {
                hir::PatExprKind::Lit { lit, negated } => {
                    let val = match lit.node {
                        ast::LitKind::Int(v, _) => format!("{}{}", if negated { "-" } else { "" }, v.get()),
                        ast::LitKind::Bool(b) => if b { "true" } else { "false" }.to_string(),
                        ast::LitKind::Byte(b) if !negated => b.to_string(),
                        ast::LitKind::Char(c) if !negated => (c as u32).to_string(),
                        ast::LitKind::Str(sym, _) if !negated => sym.as_str().to_string(),
                        _ => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported literal pattern\"}".to_string(),
                    };
                    let ty = ty_str(tcx, typeck.pat_ty(pat));
                    format!("{{\"kind\":\"lit\",\"ty\":{},\"value\":{}}}", esc(&ty), esc(&val))
                }
                hir::PatExprKind::Path(qpath) => {
                    let res = typeck.qpath_res(&qpath, pat_expr.hir_id);
                    let (path, did_s, dpath_s) = match res {
                        hir::def::Res::Def(_, did) => (tcx.def_path_str(did), def_id_key(tcx, did), canonical_def_path(tcx, did)),
                        _ => ("unknown".to_string(), String::new(), String::new()),
                    };
                    format!("{{\"kind\":\"path\",\"path\":{},\"def_id\":{},\"def_path\":{}}}", esc(&path), esc(&did_s), esc(&dpath_s))
                }
            }
        }
        _ => format!("{{\"kind\":\"unsupported\",\"reason\":{}}}", esc(&format!("unsupported pattern {:?}", pat.kind))),
    }
}

fn expr_json<'tcx>(tcx: TyCtxt<'tcx>, typeck: &TypeckResults<'tcx>, expr: &hir::Expr<'tcx>) -> String {
    let ty = ty_str(tcx, typeck.expr_ty(expr));
    match expr.kind {
        hir::ExprKind::Lit(lit) => {
            if let ast::LitKind::ByteStr(bytes, _) = &lit.node {
                let items: Vec<String> = bytes.as_byte_str().iter().map(|b| b.to_string()).collect();
                return format!("{{\"kind\":\"lit\",\"ty\":\"&[u8]\",\"value\":[{}]}}", items.join(","));
            }
            let val = match lit.node {
                ast::LitKind::Int(v, _) => v.get().to_string(),
                ast::LitKind::Bool(b) => if b { "true" } else { "false" }.to_string(),
                ast::LitKind::Byte(b) => b.to_string(),
                ast::LitKind::Char(c) => (c as u32).to_string(),
                ast::LitKind::Float(sym, _) => sym.as_str().to_string(),
                ast::LitKind::Str(sym, _) => sym.as_str().to_string(),
                _ => return format!("{{\"kind\":\"unsupported\",\"reason\":\"unsupported literal\"}}"),
            };
            format!("{{\"kind\":\"lit\",\"ty\":{},\"value\":{}}}", esc(&ty), esc(&val))
        }
        hir::ExprKind::Path(qpath) => {
            let res = typeck.qpath_res(&qpath, expr.hir_id);
            match res {
                hir::def::Res::Local(hir_id) => {
                    let name = tcx.hir_name(hir_id);
                    format!("{{\"kind\":\"local\",\"name\":{},\"ty\":{}}}", esc(name.as_str()), esc(&ty))
                }
                hir::def::Res::Def(hir::def::DefKind::Ctor(..), did) => {
                    let parent = tcx.parent(did);
                    let path = tcx.def_path_str(parent);
                    let did_s = def_id_key(tcx, parent);
                    let dpath_s = canonical_def_path(tcx, parent);
                    format!("{{\"kind\":\"ctor\",\"path\":{},\"def_id\":{},\"def_path\":{},\"ty\":{}}}", esc(&path), esc(&did_s), esc(&dpath_s), esc(&ty))
                }
                hir::def::Res::SelfCtor(impl_did) => {
                    let path = ty_str(tcx, tcx.type_of(impl_did).skip_binder());
                    format!("{{\"kind\":\"ctor\",\"path\":{},\"ty\":{}}}", esc(&path), esc(&ty))
                }
                hir::def::Res::Def(hir::def::DefKind::Const | hir::def::DefKind::AssocConst, did) => {
                    let path = tcx.def_path_str(did);
                    let did_s = def_id_key(tcx, did);
                    let dpath_s = canonical_def_path(tcx, did);
                    if let Some(local_did) = did.as_local() {
                        let body_id_opt = match tcx.hir_node_by_def_id(local_did) {
                            hir::Node::Item(item) => match item.kind {
                                hir::ItemKind::Const(_, _, _, hir::ConstItemRhs::Body(body_id)) => Some(body_id),
                                _ => None,
                            },
                            hir::Node::ImplItem(impl_item) => match impl_item.kind {
                                hir::ImplItemKind::Const(_, hir::ConstItemRhs::Body(body_id)) => Some(body_id),
                                _ => None,
                            },
                            _ => None,
                        };
                        if let Some(body_id) = body_id_opt {
                            let c_typeck = tcx.typeck(local_did);
                            let c_expr = expr_json(tcx, c_typeck, tcx.hir_body(body_id).value);
                            return format!("{{\"kind\":\"const_ref\",\"path\":{},\"def_id\":{},\"def_path\":{},\"ty\":{},\"expr\":{}}}",
                                           esc(&path), esc(&did_s), esc(&dpath_s), esc(&ty), c_expr);
                        }
                    }
                    format!("{{\"kind\":\"path\",\"path\":{},\"def_id\":{},\"def_path\":{},\"ty\":{}}}", esc(&path), esc(&did_s), esc(&dpath_s), esc(&ty))
                }
                hir::def::Res::Def(_, did) => {
                    let path = tcx.def_path_str(did);
                    let did_s = def_id_key(tcx, did);
                    let dpath_s = canonical_def_path(tcx, did);
                    format!("{{\"kind\":\"path\",\"path\":{},\"def_id\":{},\"def_path\":{},\"ty\":{}}}", esc(&path), esc(&did_s), esc(&dpath_s), esc(&ty))
                }
                _ => format!("{{\"kind\":\"unsupported\",\"reason\":\"unresolved path\"}}"),
            }
        }
        hir::ExprKind::Binary(op, l, r) => {
            format!(
                "{{\"kind\":\"bin\",\"op\":{},\"ty\":{},\"left\":{},\"right\":{}}}",
                esc(op.node.as_str()),
                esc(&ty),
                expr_json(tcx, typeck, l),
                expr_json(tcx, typeck, r),
            )
        }
        hir::ExprKind::Unary(op, inner) => {
            let op_s = match op {
                hir::UnOp::Neg => "-",
                hir::UnOp::Not => "!",
                hir::UnOp::Deref => "*",
            };
            format!("{{\"kind\":\"unary\",\"op\":{},\"ty\":{},\"expr\":{}}}",
                    esc(op_s), esc(&ty), expr_json(tcx, typeck, inner))
        }
        hir::ExprKind::If(cond, then_e, else_e) => {
            let else_s = match else_e {
                Some(e) => expr_json(tcx, typeck, e),
                None => "null".to_string(),
            };
            if let hir::ExprKind::Let(let_expr) = cond.kind {
                return format!(
                    "{{\"kind\":\"if_let\",\"ty\":{},\"pat\":{},\"expr\":{},\"then\":{},\"else\":{}}}",
                    esc(&ty),
                    pat_json(tcx, typeck, let_expr.pat),
                    expr_json(tcx, typeck, let_expr.init),
                    expr_json(tcx, typeck, then_e),
                    else_s,
                );
            }
            format!("{{\"kind\":\"if\",\"ty\":{},\"cond\":{},\"then\":{},\"else\":{}}}",
                    esc(&ty), expr_json(tcx, typeck, cond), expr_json(tcx, typeck, then_e), else_s)
        }
        hir::ExprKind::Block(blk, _) => {
            let mut stmts = Vec::new();
            for st in blk.stmts {
                match st.kind {
                    hir::StmtKind::Let(loc) => {
                        let init = match loc.init {
                            Some(e) => expr_json(tcx, typeck, e),
                            None => return "{\"kind\":\"unsupported\",\"reason\":\"uninitialized let\"}".to_string(),
                        };
                        if let Some(else_blk) = loc.els {
                            let else_json = expr_json(tcx, typeck, &hir::Expr {
                                hir_id: loc.hir_id,
                                kind: hir::ExprKind::Block(else_blk, None),
                                span: loc.span,
                            });
                            stmts.push(format!(
                                "{{\"kind\":\"let_else\",\"pat\":{},\"init\":{},\"else\":{}}}",
                                pat_json(tcx, typeck, loc.pat), init, else_json
                            ));
                            continue;
                        }
                        match loc.pat.kind {
                            hir::PatKind::Binding(_, _, ident, None) => {
                                let name = ident.name.as_str().to_string();
                                let lty = ty_str(tcx, typeck.pat_ty(loc.pat));
                                stmts.push(format!("{{\"kind\":\"let\",\"name\":{},\"ty\":{},\"init\":{}}}",
                                                   esc(&name), esc(&lty), init));
                            }
                            hir::PatKind::Wild => {
                                stmts.push(format!("{{\"kind\":\"expr_stmt\",\"expr\":{}}}", init));
                            }
                            hir::PatKind::Tuple(..) | hir::PatKind::TupleStruct(..) | hir::PatKind::Struct(..) => {
                                stmts.push(format!(
                                    "{{\"kind\":\"let_pat\",\"pat\":{},\"init\":{}}}",
                                    pat_json(tcx, typeck, loc.pat), init
                                ));
                            }
                            _ => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported let pattern\"}".to_string(),
                        }
                    }
                    hir::StmtKind::Expr(e) | hir::StmtKind::Semi(e) => {
                        stmts.push(format!("{{\"kind\":\"expr_stmt\",\"expr\":{}}}", expr_json(tcx, typeck, e)));
                    }
                    hir::StmtKind::Item(item_id) => {
                        // Local `const` items are inlined at their use sites via `const_ref`,
                        // and local `use` items are compile-time imports already resolved in HIR.
                        if !matches!(
                            tcx.hir_item(item_id).kind,
                            hir::ItemKind::Const(..) | hir::ItemKind::Use(..)
                        ) {
                            return "{\"kind\":\"unsupported\",\"reason\":\"unsupported local item statement\"}".to_string();
                        }
                    }
                    _ => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported statement\"}".to_string(),
                }
            }
            let tail = match blk.expr {
                Some(e) => expr_json(tcx, typeck, e),
                None => "null".to_string(),
            };
            format!("{{\"kind\":\"block\",\"ty\":{},\"stmts\":[{}],\"tail\":{}}}",
                    esc(&ty), stmts.join(","), tail)
        }
        hir::ExprKind::Struct(qpath, fields, base) => {
            if !matches!(base, hir::StructTailExpr::None) {
                return "{\"kind\":\"unsupported\",\"reason\":\"struct update syntax ..base\"}".to_string();
            }
            let res = typeck.qpath_res(qpath, expr.hir_id);
            let (path, did_s, dpath_s) = match res {
                hir::def::Res::Def(_, did) => (tcx.def_path_str(did), def_id_key(tcx, did), canonical_def_path(tcx, did)),
                _ => (ty.clone(), String::new(), String::new()),
            };
            let fs: Vec<String> = fields.iter()
                .map(|f| format!("{{\"name\":{},\"expr\":{}}}", esc(f.ident.name.as_str()), expr_json(tcx, typeck, f.expr)))
                .collect();
            format!("{{\"kind\":\"struct_lit\",\"path\":{},\"def_id\":{},\"def_path\":{},\"ty\":{},\"fields\":[{}]}}",
                    esc(&path), esc(&did_s), esc(&dpath_s), esc(&ty), fs.join(","))
        }
        hir::ExprKind::Field(base, ident) => {
            format!("{{\"kind\":\"field\",\"base\":{},\"field\":{},\"ty\":{}}}",
                    expr_json(tcx, typeck, base), esc(ident.name.as_str()), esc(&ty))
        }
        hir::ExprKind::Call(callee, args) => {
            let a_json: Vec<String> = args.iter().map(|a| expr_json(tcx, typeck, a)).collect();
            format!("{{\"kind\":\"call\",\"callee\":{},\"ty\":{},\"args\":[{}]}}",
                    expr_json(tcx, typeck, callee), esc(&ty), a_json.join(","))
        }
        hir::ExprKind::Match(scrut, arms, source) => {
            if matches!(source, hir::MatchSource::TryDesugar(_)) {
                if let hir::ExprKind::Call(_, [inner_arg]) = scrut.kind {
                    return format!(
                        "{{\"kind\":\"try_op\",\"ty\":{},\"expr\":{}}}",
                        esc(&ty),
                        expr_json(tcx, typeck, inner_arg),
                    );
                }
            }
            if matches!(source, hir::MatchSource::ForLoopDesugar) && arms.len() == 1 {
                if let hir::ExprKind::Call(_, [iter_arg]) = scrut.kind {
                    if let hir::ExprKind::Loop(loop_blk, _, _, _) = arms[0].body.kind {
                        let loop_expr_opt = loop_blk.expr.or_else(|| {
                            if loop_blk.stmts.len() == 1 {
                                match loop_blk.stmts[0].kind {
                                    hir::StmtKind::Expr(e) | hir::StmtKind::Semi(e) => Some(e),
                                    _ => None,
                                }
                            } else {
                                None
                            }
                        });
                        if let Some(loop_expr) = loop_expr_opt {
                            if let hir::ExprKind::Match(_, next_arms, _) = loop_expr.kind {
                                if next_arms.len() == 2 {
                                    let bind_pat_opt = match next_arms[1].pat.kind {
                                        hir::PatKind::TupleStruct(_, [bp], _) => Some(bp),
                                        hir::PatKind::Struct(_, [fp], _) => Some(fp.pat),
                                        _ => None,
                                    };
                                    if let Some(bind_pat) = bind_pat_opt {
                                        return format!(
                                            "{{\"kind\":\"for_loop\",\"ty\":\"()\",\"pat\":{},\"iter\":{},\"body\":{}}}",
                                            pat_json(tcx, typeck, bind_pat),
                                            expr_json(tcx, typeck, iter_arg),
                                            expr_json(tcx, typeck, next_arms[1].body),
                                        );
                                    }
                                }
                            }
                        }
                    }
                }
            }
            let arms_json: Vec<String> = arms.iter().map(|arm| {
                let guard_json = match arm.guard {
                    Some(g) => expr_json(tcx, typeck, g),
                    None => "null".to_string(),
                };
                format!("{{\"pat\":{},\"guard\":{},\"body\":{}}}", pat_json(tcx, typeck, arm.pat), guard_json, expr_json(tcx, typeck, arm.body))
            }).collect();
            format!("{{\"kind\":\"match\",\"ty\":{},\"scrut\":{},\"arms\":[{}]}}",
                    esc(&ty), expr_json(tcx, typeck, scrut), arms_json.join(","))
        }
        hir::ExprKind::Cast(inner, _) => {
            format!("{{\"kind\":\"cast\",\"ty\":{},\"expr\":{}}}",
                    esc(&ty), expr_json(tcx, typeck, inner))
        }
        hir::ExprKind::Tup(elems) => {
            let e_json: Vec<String> = elems.iter().map(|e| expr_json(tcx, typeck, e)).collect();
            format!("{{\"kind\":\"tuple\",\"ty\":{},\"elems\":[{}]}}", esc(&ty), e_json.join(","))
        }
        hir::ExprKind::Array(elems) => {
            let e_json: Vec<String> = elems.iter().map(|e| expr_json(tcx, typeck, e)).collect();
            format!("{{\"kind\":\"array\",\"ty\":{},\"elems\":[{}]}}", esc(&ty), e_json.join(","))
        }
        hir::ExprKind::Repeat(elem, _) => {
            format!("{{\"kind\":\"repeat\",\"ty\":{},\"elem\":{}}}", esc(&ty), expr_json(tcx, typeck, elem))
        }
        hir::ExprKind::AddrOf(_, mutbl, inner) => {
            let is_mut = matches!(mutbl, ast::Mutability::Mut);
            format!("{{\"kind\":\"addr_of\",\"mut\":{},\"ty\":{},\"expr\":{}}}",
                    is_mut, esc(&ty), expr_json(tcx, typeck, inner))
        }
        hir::ExprKind::Index(base, idx, _) => {
            format!("{{\"kind\":\"index\",\"ty\":{},\"base\":{},\"idx\":{}}}",
                    esc(&ty), expr_json(tcx, typeck, base), expr_json(tcx, typeck, idx))
        }
        hir::ExprKind::MethodCall(seg, recv, args, _) => {
            let a_json: Vec<String> = args.iter().map(|a| expr_json(tcx, typeck, a)).collect();
            let (did_s, dpath_s) = match typeck.type_dependent_def_id(expr.hir_id) {
                Some(did) => (def_id_key(tcx, did), canonical_def_path(tcx, did)),
                None => (String::new(), String::new()),
            };
            format!("{{\"kind\":\"method_call\",\"method\":{},\"def_id\":{},\"def_path\":{},\"ty\":{},\"recv\":{},\"args\":[{}]}}",
                    esc(seg.ident.name.as_str()), esc(&did_s), esc(&dpath_s), esc(&ty), expr_json(tcx, typeck, recv), a_json.join(","))
        }
        hir::ExprKind::DropTemps(inner) => expr_json(tcx, typeck, inner),
        hir::ExprKind::Type(inner, _) => expr_json(tcx, typeck, inner),
        hir::ExprKind::ConstBlock(cb) => {
            let body = tcx.hir_body(cb.body);
            let cb_typeck = tcx.typeck(cb.def_id);
            expr_json(tcx, cb_typeck, body.value)
        }
        hir::ExprKind::Closure(cl) => {
            let body = tcx.hir_body(cl.body);
            let mut params_json = Vec::new();
            for p in body.params {
                let mut pat_cur = p.pat;
                while let hir::PatKind::Ref(inner, _, _) = pat_cur.kind {
                    pat_cur = inner;
                }
                let pname = match pat_cur.kind {
                    hir::PatKind::Binding(_, _, ident, None) => Some(ident.name.as_str().to_string()),
                    hir::PatKind::Wild => Some("_".to_string()),
                    _ => None,
                };
                match pname {
                    Some(n) => params_json.push(esc(&n)),
                    None => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported closure parameter pattern\"}".to_string(),
                }
            }
            let body_s = expr_json(tcx, typeck, body.value);
            format!("{{\"kind\":\"closure\",\"ty\":{},\"params\":[{}],\"body\":{}}}",
                    esc(&ty), params_json.join(","), body_s)
        }
        hir::ExprKind::Loop(blk, opt_label, _, _) => {
            let body = expr_json(tcx, typeck, &hir::Expr {
                hir_id: expr.hir_id,
                kind: hir::ExprKind::Block(blk, None),
                span: expr.span,
            });
            let lbl = match opt_label {
                Some(l) => esc(l.ident.name.as_str()),
                None => "null".to_string(),
            };
            format!("{{\"kind\":\"loop\",\"ty\":{},\"label\":{},\"body\":{}}}", esc(&ty), lbl, body)
        }
        hir::ExprKind::Break(dest, None) => {
            let lbl = match dest.label {
                Some(l) => esc(l.ident.name.as_str()),
                None => "null".to_string(),
            };
            format!("{{\"kind\":\"break\",\"ty\":\"()\",\"label\":{}}}", lbl)
        }
        hir::ExprKind::Continue(dest) => {
            let lbl = match dest.label {
                Some(l) => esc(l.ident.name.as_str()),
                None => "null".to_string(),
            };
            format!("{{\"kind\":\"continue\",\"ty\":\"()\",\"label\":{}}}", lbl)
        }
        hir::ExprKind::Tup([]) => "{\"kind\":\"unit\",\"ty\":\"()\"}".to_string(),
        hir::ExprKind::Ret(opt_e) => {
            let e_s = match opt_e {
                Some(e) => expr_json(tcx, typeck, e),
                None => "null".to_string(),
            };
            format!("{{\"kind\":\"return\",\"ty\":\"()\",\"expr\":{}}}", e_s)
        }
        hir::ExprKind::Assign(lhs, rhs, _) => {
            format!("{{\"kind\":\"assign\",\"ty\":\"()\",\"lhs\":{},\"rhs\":{}}}",
                    expr_json(tcx, typeck, lhs), expr_json(tcx, typeck, rhs))
        }
        hir::ExprKind::AssignOp(op, lhs, rhs) => {
            format!("{{\"kind\":\"assign_op\",\"op\":{},\"ty\":\"()\",\"lhs\":{},\"rhs\":{}}}",
                    esc(op.node.as_str()), expr_json(tcx, typeck, lhs), expr_json(tcx, typeck, rhs))
        }
        _ => format!("{{\"kind\":\"unsupported\",\"reason\":{}}}", esc(&format!("unsupported expr {:?}", expr.kind))),
    }
}

struct Extract;

impl rustc_driver::Callbacks for Extract {
    fn after_analysis<'tcx>(
        &mut self,
        _compiler: &rustc_interface::interface::Compiler,
        tcx: TyCtxt<'tcx>,
    ) -> rustc_driver::Compilation {
        let mut structs = Vec::new();
        let mut enums = Vec::new();
        let mut functions = Vec::new();
        let mut methods = Vec::new();
        let mut consts = Vec::new();
        let mut custom_default_types: Vec<String> = Vec::new();

        for id in tcx.hir_free_items() {
            let item = tcx.hir_item(id);
            let def_id = item.owner_id.def_id;
            match item.kind {
                hir::ItemKind::Struct(_, _, _) => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    let (type_params, has_lifetime) = match classify_generics(tcx, def_id.to_def_id(), false, "struct", true) {
                        Ok(res) => res,
                        Err(reason) => {
                            structs.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                                 esc(&name), public, esc(&reason)));
                            continue;
                        }
                    };
                    if has_lifetime {
                        structs.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":\"lifetime-parameterized struct unsupported\"}}",
                                             esc(&name), public));
                        continue;
                    }
                    let adt = tcx.adt_def(def_id);
                    let variant = adt.non_enum_variant();
                    let is_tuple = matches!(variant.ctor_kind(), Some(hir::def::CtorKind::Fn));
                    let fs: Vec<String> = variant.fields.iter()
                        .map(|f| {
                            let fname = if is_tuple { format!("f{}", f.name.as_str()) } else { f.name.as_str().to_string() };
                            let fty = tcx.type_of(f.did).skip_binder();
                            format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{},\"public\":{}}}",
                                    esc(&fname), esc(&ty_str(tcx, fty)), esc(&orig_ty_str(tcx, fty)),
                                    tcx.visibility(f.did).is_public())
                        })
                        .collect();
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    let did_s = def_id_key(tcx, def_id.to_def_id());
                    let dpath_s = canonical_def_path(tcx, def_id.to_def_id());
                    structs.push(format!("{{\"name\":{},\"path\":{},\"def_id\":{},\"def_path\":{},\"public\":{},\"is_tuple\":{},\"type_params\":{},\"fields\":[{}],\"blocked_reason\":null}}",
                                         esc(&name), esc(&fpath), esc(&did_s), esc(&dpath_s), public, is_tuple, format_type_params_json(&type_params), fs.join(",")));
                }
                hir::ItemKind::Enum(_, _, _) => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    let (type_params, has_lifetime) = match classify_generics(tcx, def_id.to_def_id(), false, "enum", true) {
                        Ok(res) => res,
                        Err(reason) => {
                            enums.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                               esc(&name), public, esc(&reason)));
                            continue;
                        }
                    };
                    if has_lifetime {
                        enums.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":\"lifetime-parameterized enum unsupported\"}}",
                                           esc(&name), public));
                        continue;
                    }
                    let adt = tcx.adt_def(def_id);
                    let vs: Vec<String> = adt.variants().iter().map(|v| {
                        let kind = match v.ctor_kind() {
                            Some(hir::def::CtorKind::Const) => "unit",
                            Some(hir::def::CtorKind::Fn) => "tuple",
                            None => "struct",
                        };
                        let fs: Vec<String> = v.fields.iter()
                            .map(|f| {
                                let fty = tcx.type_of(f.did).skip_binder();
                                format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{}}}",
                                        esc(f.name.as_str()), esc(&ty_str(tcx, fty)), esc(&orig_ty_str(tcx, fty)))
                            })
                            .collect();
                        let vdid_s = def_id_key(tcx, v.def_id);
                        let vdpath_s = canonical_def_path(tcx, v.def_id);
                        format!("{{\"name\":{},\"def_id\":{},\"def_path\":{},\"kind\":{},\"fields\":[{}]}}", esc(v.name.as_str()), esc(&vdid_s), esc(&vdpath_s), esc(kind), fs.join(","))
                    }).collect();
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    let did_s = def_id_key(tcx, def_id.to_def_id());
                    let dpath_s = canonical_def_path(tcx, def_id.to_def_id());
                    enums.push(format!("{{\"name\":{},\"path\":{},\"def_id\":{},\"def_path\":{},\"public\":{},\"type_params\":{},\"variants\":[{}],\"blocked_reason\":null}}",
                                       esc(&name), esc(&fpath), esc(&did_s), esc(&dpath_s), public, format_type_params_json(&type_params), vs.join(",")));
                }
                hir::ItemKind::Fn { sig: _, generics: _, body: body_id, .. } => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    let is_async = tcx.asyncness(def_id.to_def_id()).is_async();
                    let (type_params, _has_lifetime) = match classify_generics(tcx, def_id.to_def_id(), is_async, "function", true) {
                        Ok(res) => res,
                        Err(reason) => {
                            functions.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                                   esc(&name), public, esc(&reason)));
                            continue;
                        }
                    };
                    let fn_sig = tcx.fn_sig(def_id).skip_binder().skip_binder();
                    if matches!(fn_sig.output().kind(), ty::Alias(_, ty::AliasTy { kind: ty::Opaque { .. }, .. })) {
                        let out_s = format!("{}", fn_sig.output());
                        let reason = if out_s.contains("Future") {
                            "async function unsupported (returns impl Future)".to_string()
                        } else {
                            format!("trait-bounded generic function unsupported (returns {})", out_s)
                        };
                        functions.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                               esc(&name), public, esc(&reason)));
                        continue;
                    }
                    let typeck = tcx.typeck(def_id);
                    let body = tcx.hir_body(body_id);
                    let params: Vec<String> = body.params.iter().zip(fn_sig.inputs().iter()).map(|(p, t)| {
                        let (pname, is_mut) = match p.pat.kind {
                            hir::PatKind::Binding(bm, _, ident, None) => (
                                ident.name.as_str().to_string(),
                                matches!(bm.1, ast::Mutability::Mut),
                            ),
                            _ => ("_".to_string(), false),
                        };
                        format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{},\"mut_param\":{},\"is_ref\":{}}}",
                                esc(&pname), esc(&ty_str(tcx, *t)), esc(&orig_ty_str(tcx, *t)), is_mut, is_non_str_ref(*t))
                    }).collect();
                    let ret = ty_str(tcx, fn_sig.output());
                    let ret_is_ref = is_non_str_ref(fn_sig.output());
                    let body_json = expr_json(tcx, typeck, body.value);
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    let did_s = def_id_key(tcx, def_id.to_def_id());
                    let dpath_s = canonical_def_path(tcx, def_id.to_def_id());
                    functions.push(format!(
                        "{{\"name\":{},\"path\":{},\"def_id\":{},\"def_path\":{},\"public\":{},\"type_params\":{},\"params\":[{}],\"result\":{},\"result_is_ref\":{},\"body\":{},\"blocked_reason\":null}}",
                        esc(&name), esc(&fpath), esc(&did_s), esc(&dpath_s), public, format_type_params_json(&type_params), params.join(","), esc(&ret), ret_is_ref, body_json
                    ));
                }
                hir::ItemKind::Impl(imp) if imp.of_trait.is_none() => {
                    let raw_self_ty = tcx.type_of(def_id).skip_binder();
                    let self_ty = ty_str(tcx, raw_self_ty);
                    let base_ty = adt_base_name(tcx, raw_self_ty).unwrap_or_else(|| self_ty.clone());
                    let (impl_type_params, impl_has_lifetime) = match classify_generics(tcx, def_id.to_def_id(), false, "impl", true) {
                        Ok(res) => res,
                        Err(reason) => {
                            for item_ref in imp.items {
                                let m_def = item_ref.owner_id.def_id;
                                if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                                    continue;
                                }
                                let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                                let public = tcx.visibility(m_def).is_public();
                                methods.push(format!(
                                    "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                    esc(&base_ty), esc(&m_name), public, esc(&reason)
                                ));
                            }
                            continue;
                        }
                    };
                    if impl_has_lifetime {
                        for item_ref in imp.items {
                            let m_def = item_ref.owner_id.def_id;
                            if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                                continue;
                            }
                            let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                            let public = tcx.visibility(m_def).is_public();
                            methods.push(format!(
                                "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":\"lifetime-parameterized impl unsupported\"}}",
                                esc(&base_ty), esc(&m_name), public
                            ));
                        }
                        continue;
                    }
                    for item_ref in imp.items {
                        let m_def = item_ref.owner_id.def_id;
                        if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                            continue;
                        }
                        let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                        let public = tcx.visibility(m_def).is_public();
                        let is_async = tcx.asyncness(m_def.to_def_id()).is_async();
                        let (own_type_params, _m_has_lifetime) = match classify_generics(tcx, m_def.to_def_id(), is_async, "method", true) {
                            Ok(res) => res,
                            Err(reason) => {
                                methods.push(format!(
                                    "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                    esc(&base_ty), esc(&m_name), public, esc(&reason)
                                ));
                                continue;
                            }
                        };
                        let mut combined_tp = impl_type_params.clone();
                        combined_tp.extend(own_type_params);
                        let fn_sig = tcx.fn_sig(m_def).skip_binder().skip_binder();
                        if matches!(fn_sig.output().kind(), ty::Alias(_, ty::AliasTy { kind: ty::Opaque { .. }, .. })) {
                            let out_s = format!("{}", fn_sig.output());
                            let reason = if out_s.contains("Future") {
                                "async method unsupported (returns impl Future)".to_string()
                            } else {
                                format!("trait-bounded generic method unsupported (returns {})", out_s)
                            };
                            methods.push(format!(
                                "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":{}}}",
                                esc(&base_ty), esc(&m_name), public, esc(&reason)
                            ));
                            continue;
                        }
                        let typeck = tcx.typeck(m_def);
                        let body = tcx.hir_body_owned_by(m_def);
                        let params: Vec<String> = body.params.iter().zip(fn_sig.inputs().iter()).map(|(p, t)| {
                            let (pname, is_mut) = match p.pat.kind {
                                hir::PatKind::Binding(bm, _, ident, None) => (
                                    ident.name.as_str().to_string(),
                                    matches!(bm.1, ast::Mutability::Mut),
                                ),
                                _ => ("_".to_string(), false),
                            };
                            format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{},\"mut_param\":{},\"is_ref\":{}}}",
                                    esc(&pname), esc(&ty_str(tcx, *t)), esc(&orig_ty_str(tcx, *t)), is_mut, is_non_str_ref(*t))
                        }).collect();
                        let ret = ty_str(tcx, fn_sig.output());
                        let ret_is_ref = is_non_str_ref(fn_sig.output());
                        let body_json = expr_json(tcx, typeck, body.value);
                        let mpath = tcx.def_path_str(m_def.to_def_id());
                        let mdid_s = def_id_key(tcx, m_def.to_def_id());
                        let mdpath_s = canonical_def_path(tcx, m_def.to_def_id());
                        methods.push(format!(
                            "{{\"type\":{},\"self_ty\":{},\"name\":{},\"path\":{},\"def_id\":{},\"def_path\":{},\"public\":{},\"type_params\":{},\"params\":[{}],\"result\":{},\"result_is_ref\":{},\"body\":{},\"blocked_reason\":null}}",
                            esc(&base_ty), esc(&self_ty), esc(&m_name), esc(&mpath), esc(&mdid_s), esc(&mdpath_s), public, format_type_params_json(&combined_tp), params.join(","), esc(&ret), ret_is_ref, body_json
                        ));
                    }
                }
                hir::ItemKind::Impl(imp) if imp.of_trait.is_some() => {
                    let tref = tcx.impl_trait_ref(def_id).skip_binder();
                    let tpath = tcx.def_path_str(tref.def_id);
                    let raw_self_ty = tcx.type_of(def_id).skip_binder();
                    let self_ty = ty_str(tcx, raw_self_ty);
                    let is_auto = tcx.is_automatically_derived(def_id.to_def_id());
                    let is_default_trait = matches!(tpath.as_str(), "core::default::Default" | "std::default::Default");
                    let is_hasher_trait = matches!(tpath.as_str(), "core::hash::Hasher" | "std::hash::Hasher");
                    let is_display_trait = matches!(tpath.as_str(), "core::fmt::Display" | "std::fmt::Display");
                    let is_local_trait = tref.def_id.is_local();
                    if is_default_trait && !is_auto {
                        if let Some(name) = adt_base_name(tcx, raw_self_ty) {
                            custom_default_types.push(esc(&name));
                        }
                    }
                    if (is_default_trait && !is_auto) || is_hasher_trait || is_display_trait || is_local_trait {
                        let base_ty = adt_base_name(tcx, raw_self_ty).unwrap_or_else(|| self_ty.clone());
                        let (impl_tp, impl_lt) = match classify_generics(tcx, def_id.to_def_id(), false, "impl", true) {
                            Ok(res) => res,
                            Err(_) => continue,
                        };
                        if impl_lt || !impl_tp.is_empty() {
                            continue;
                        }
                        let mut assoc_entries: Vec<String> = Vec::new();
                        for item_ref in imp.items {
                            let a_def = item_ref.owner_id.def_id;
                            if matches!(tcx.def_kind(a_def), hir::def::DefKind::AssocTy) {
                                let a_name = tcx.item_name(a_def.to_def_id()).to_string();
                                let a_ty = ty_str(tcx, tcx.type_of(a_def).skip_binder());
                                assoc_entries.push(format!("{}:{}", esc(&a_name), esc(&a_ty)));
                            }
                        }
                        let assoc_json = format!("{{{}}}", assoc_entries.join(","));
                        for item_ref in imp.items {
                            let m_def = item_ref.owner_id.def_id;
                            if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                                continue;
                            }
                            let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                            let is_async = tcx.asyncness(m_def.to_def_id()).is_async();
                            if classify_generics(tcx, m_def.to_def_id(), is_async, "method", true).is_err() {
                                continue;
                            }
                            let fn_sig = tcx.fn_sig(m_def).skip_binder().skip_binder();
                            let typeck = tcx.typeck(m_def);
                            let body = tcx.hir_body_owned_by(m_def);
                            let params: Vec<String> = body.params.iter().zip(fn_sig.inputs().iter()).map(|(p, t)| {
                                let (pname, is_mut) = match p.pat.kind {
                                    hir::PatKind::Binding(bm, _, ident, None) => (
                                        ident.name.as_str().to_string(),
                                        matches!(bm.1, ast::Mutability::Mut),
                                    ),
                                    _ => ("_".to_string(), false),
                                };
                                format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{},\"mut_param\":{},\"is_ref\":{}}}",
                                        esc(&pname), esc(&ty_str(tcx, *t)), esc(&orig_ty_str(tcx, *t)), is_mut, is_non_str_ref(*t))
                            }).collect();
                            let ret = ty_str(tcx, fn_sig.output());
                            let ret_is_ref = is_non_str_ref(fn_sig.output());
                            let body_json = expr_json(tcx, typeck, body.value);
                            let mpath = tcx.def_path_str(m_def.to_def_id());
                            let mdid_s = def_id_key(tcx, m_def.to_def_id());
                            let mdpath_s = canonical_def_path(tcx, m_def.to_def_id());
                            methods.push(format!(
                                "{{\"type\":{},\"self_ty\":{},\"name\":{},\"path\":{},\"def_id\":{},\"def_path\":{},\"trait\":{},\"assoc_types\":{},\"public\":true,\"type_params\":[],\"params\":[{}],\"result\":{},\"result_is_ref\":{},\"body\":{},\"blocked_reason\":null}}",
                                esc(&base_ty), esc(&self_ty), esc(&m_name), esc(&mpath), esc(&mdid_s), esc(&mdpath_s), esc(&tpath), assoc_json, params.join(","), esc(&ret), ret_is_ref, body_json
                            ));
                        }
                    }
                }
                hir::ItemKind::Const(_, _, _, hir::ConstItemRhs::Body(body_id)) => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let did_s = def_id_key(tcx, def_id.to_def_id());
                    let dpath_s = canonical_def_path(tcx, def_id.to_def_id());
                    let c_ty = ty_str(tcx, tcx.type_of(def_id).skip_binder());
                    let c_typeck = tcx.typeck(def_id);
                    let c_expr = expr_json(tcx, c_typeck, tcx.hir_body(body_id).value);
                    consts.push(format!(
                        "{{\"name\":{},\"def_id\":{},\"def_path\":{},\"ty\":{},\"expr\":{}}}",
                        esc(&name), esc(&did_s), esc(&dpath_s), esc(&c_ty), c_expr
                    ));
                }
                _ => {}
            }
        }
        let crate_name = tcx.crate_name(rustc_span::def_id::LOCAL_CRATE).to_string();
        let raw_args: Vec<String> = env::args().collect();
        let crate_type = raw_args
            .windows(2)
            .find(|w| w[0] == "--crate-type")
            .map(|w| w[1].clone())
            .unwrap_or_else(|| "lib".to_string());
        let json_out = format!(
            "{{\"crate\":{},\"crate_type\":{},\"structs\":[{}],\"enums\":[{}],\"functions\":[{}],\"methods\":[{}],\"consts\":[{}],\"custom_default_types\":[{}]}}",
            esc(&crate_name), esc(&crate_type), structs.join(","), enums.join(","), functions.join(","), methods.join(","), consts.join(","), custom_default_types.join(",")
        );
        if let Ok(out_dir) = env::var("TRANSFUSION_IR_OUT_DIR") {
            let out_path = std::path::Path::new(&out_dir).join(format!("{}_{}_{}.json", crate_name, crate_type, std::process::id()));
            let _ = std::fs::write(out_path, json_out);
            rustc_driver::Compilation::Continue
        } else {
            println!("{}", json_out);
            rustc_driver::Compilation::Stop
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    rustc_driver::compiler_entrypoint(&args, &mut Extract);
}
