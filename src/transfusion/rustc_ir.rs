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

fn ty_str<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> String {
    match ty.kind() {
        ty::Int(ty::IntTy::Isize) => "i64".to_string(),
        ty::Uint(ty::UintTy::Usize) => "u64".to_string(),
        ty::Int(i) => i.name_str().to_string(),
        ty::Uint(u) => u.name_str().to_string(),
        ty::Float(f) => f.name_str().to_string(),
        ty::Bool => "bool".to_string(),
        ty::Str => "str".to_string(),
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
        _ => format!("{}", ty),
    }
}

fn pat_json<'tcx>(tcx: TyCtxt<'tcx>, typeck: &TypeckResults<'tcx>, pat: &hir::Pat<'tcx>) -> String {
    match pat.kind {
        hir::PatKind::Binding(_, _, ident, None) => {
            format!("{{\"kind\":\"bind\",\"name\":{}}}", esc(ident.name.as_str()))
        }
        hir::PatKind::Wild => "{\"kind\":\"wild\"}".to_string(),
        hir::PatKind::TupleStruct(qpath, pats, dd) => {
            if dd.as_opt_usize().is_some() {
                return "{\"kind\":\"unsupported\",\"reason\":\".. in tuple struct pattern\"}".to_string();
            }
            let res = typeck.qpath_res(&qpath, pat.hir_id);
            let name = match res {
                hir::def::Res::Def(_, did) => tcx.def_path_str(did),
                _ => "unknown".to_string(),
            };
            let items: Vec<String> = pats.iter().map(|p| pat_json(tcx, typeck, p)).collect();
            format!("{{\"kind\":\"tuple_struct\",\"path\":{},\"pats\":[{}]}}", esc(&name), items.join(","))
        }
        hir::PatKind::Struct(qpath, fields, rest) => {
            if rest.is_some() {
                return "{\"kind\":\"unsupported\",\"reason\":\".. in struct pattern\"}".to_string();
            }
            let res = typeck.qpath_res(&qpath, pat.hir_id);
            let name = match res {
                hir::def::Res::Def(_, did) => tcx.def_path_str(did),
                _ => "unknown".to_string(),
            };
            let fs: Vec<String> = fields.iter()
                .map(|f| format!("{{\"name\":{},\"pat\":{}}}", esc(f.ident.name.as_str()), pat_json(tcx, typeck, f.pat)))
                .collect();
            format!("{{\"kind\":\"struct\",\"path\":{},\"fields\":[{}]}}", esc(&name), fs.join(","))
        }
        hir::PatKind::Or(pats) => {
            let items: Vec<String> = pats.iter().map(|p| pat_json(tcx, typeck, p)).collect();
            format!("{{\"kind\":\"or\",\"pats\":[{}]}}", items.join(","))
        }
        hir::PatKind::Expr(pat_expr) => {
            match pat_expr.kind {
                hir::PatExprKind::Lit { lit, negated } => {
                    let val = match lit.node {
                        ast::LitKind::Int(v, _) => format!("{}{}", if negated { "-" } else { "" }, v.get()),
                        ast::LitKind::Bool(b) => if b { "true" } else { "false" }.to_string(),
                        ast::LitKind::Str(sym, _) if !negated => sym.as_str().to_string(),
                        _ => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported literal pattern\"}".to_string(),
                    };
                    let ty = ty_str(tcx, typeck.pat_ty(pat));
                    format!("{{\"kind\":\"lit\",\"ty\":{},\"value\":{}}}", esc(&ty), esc(&val))
                }
                hir::PatExprKind::Path(qpath) => {
                    let res = typeck.qpath_res(&qpath, pat_expr.hir_id);
                    let path = match res {
                        hir::def::Res::Def(_, did) => tcx.def_path_str(did),
                        _ => "unknown".to_string(),
                    };
                    format!("{{\"kind\":\"path\",\"path\":{}}}", esc(&path))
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
            let val = match lit.node {
                ast::LitKind::Int(v, _) => v.get().to_string(),
                ast::LitKind::Bool(b) => if b { "true" } else { "false" }.to_string(),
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
                    format!("{{\"kind\":\"ctor\",\"path\":{},\"ty\":{}}}", esc(&path), esc(&ty))
                }
                hir::def::Res::SelfCtor(impl_did) => {
                    let path = ty_str(tcx, tcx.type_of(impl_did).skip_binder());
                    format!("{{\"kind\":\"ctor\",\"path\":{},\"ty\":{}}}", esc(&path), esc(&ty))
                }
                hir::def::Res::Def(_, did) => {
                    let path = tcx.def_path_str(did);
                    format!("{{\"kind\":\"path\",\"path\":{},\"ty\":{}}}", esc(&path), esc(&ty))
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
            format!("{{\"kind\":\"if\",\"ty\":{},\"cond\":{},\"then\":{},\"else\":{}}}",
                    esc(&ty), expr_json(tcx, typeck, cond), expr_json(tcx, typeck, then_e), else_s)
        }
        hir::ExprKind::Block(blk, _) => {
            let mut stmts = Vec::new();
            for st in blk.stmts {
                match st.kind {
                    hir::StmtKind::Let(loc) => {
                        let name = match loc.pat.kind {
                            hir::PatKind::Binding(_, _, ident, None) => ident.name.as_str().to_string(),
                            _ => return "{\"kind\":\"unsupported\",\"reason\":\"unsupported let pattern\"}".to_string(),
                        };
                        let init = match loc.init {
                            Some(e) => expr_json(tcx, typeck, e),
                            None => return "{\"kind\":\"unsupported\",\"reason\":\"uninitialized let\"}".to_string(),
                        };
                        let lty = ty_str(tcx, typeck.pat_ty(loc.pat));
                        stmts.push(format!("{{\"kind\":\"let\",\"name\":{},\"ty\":{},\"init\":{}}}",
                                           esc(&name), esc(&lty), init));
                    }
                    hir::StmtKind::Expr(e) | hir::StmtKind::Semi(e) => {
                        stmts.push(format!("{{\"kind\":\"expr_stmt\",\"expr\":{}}}", expr_json(tcx, typeck, e)));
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
            let path = match res {
                hir::def::Res::Def(_, did) => tcx.def_path_str(did),
                _ => ty.clone(),
            };
            let fs: Vec<String> = fields.iter()
                .map(|f| format!("{{\"name\":{},\"expr\":{}}}", esc(f.ident.name.as_str()), expr_json(tcx, typeck, f.expr)))
                .collect();
            format!("{{\"kind\":\"struct_lit\",\"path\":{},\"ty\":{},\"fields\":[{}]}}",
                    esc(&path), esc(&ty), fs.join(","))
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
        hir::ExprKind::Match(scrut, arms, _) => {
            let arms_json: Vec<String> = arms.iter().map(|arm| {
                if arm.guard.is_some() {
                    return "{\"pat\":{\"kind\":\"unsupported\",\"reason\":\"match guard\"},\"body\":null}".to_string();
                }
                format!("{{\"pat\":{},\"body\":{}}}", pat_json(tcx, typeck, arm.pat), expr_json(tcx, typeck, arm.body))
            }).collect();
            format!("{{\"kind\":\"match\",\"ty\":{},\"scrut\":{},\"arms\":[{}]}}",
                    esc(&ty), expr_json(tcx, typeck, scrut), arms_json.join(","))
        }
        hir::ExprKind::Cast(inner, _) => {
            format!("{{\"kind\":\"cast\",\"ty\":{},\"expr\":{}}}",
                    esc(&ty), expr_json(tcx, typeck, inner))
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
            format!("{{\"kind\":\"method_call\",\"method\":{},\"ty\":{},\"recv\":{},\"args\":[{}]}}",
                    esc(seg.ident.name.as_str()), esc(&ty), expr_json(tcx, typeck, recv), a_json.join(","))
        }
        hir::ExprKind::DropTemps(inner) => expr_json(tcx, typeck, inner),
        hir::ExprKind::Loop(blk, _, _, _) => {
            let body = expr_json(tcx, typeck, &hir::Expr {
                hir_id: expr.hir_id,
                kind: hir::ExprKind::Block(blk, None),
                span: expr.span,
            });
            format!("{{\"kind\":\"loop\",\"ty\":{},\"body\":{}}}", esc(&ty), body)
        }
        hir::ExprKind::Break(_, None) => "{\"kind\":\"break\",\"ty\":\"()\"}".to_string(),
        hir::ExprKind::Continue(_) => "{\"kind\":\"continue\",\"ty\":\"()\"}".to_string(),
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

        for id in tcx.hir_free_items() {
            let item = tcx.hir_item(id);
            let def_id = item.owner_id.def_id;
            match item.kind {
                hir::ItemKind::Struct(_, generics, _) => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    if !generics.params.is_empty() {
                        structs.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":\"generic struct\"}}",
                                             esc(&name), public));
                        continue;
                    }
                    let adt = tcx.adt_def(def_id);
                    let variant = adt.non_enum_variant();
                    let is_tuple = matches!(variant.ctor_kind(), Some(hir::def::CtorKind::Fn));
                    let fs: Vec<String> = variant.fields.iter()
                        .map(|f| {
                            let fname = if is_tuple { format!("f{}", f.name.as_str()) } else { f.name.as_str().to_string() };
                            format!("{{\"name\":{},\"ty\":{},\"public\":{}}}",
                                    esc(&fname), esc(&ty_str(tcx, tcx.type_of(f.did).skip_binder())),
                                    tcx.visibility(f.did).is_public())
                        })
                        .collect();
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    structs.push(format!("{{\"name\":{},\"path\":{},\"public\":{},\"is_tuple\":{},\"fields\":[{}],\"blocked_reason\":null}}",
                                         esc(&name), esc(&fpath), public, is_tuple, fs.join(",")));
                }
                hir::ItemKind::Enum(_, generics, _) => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    if !generics.params.is_empty() {
                        enums.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":\"generic enum\"}}",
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
                            .map(|f| format!("{{\"name\":{},\"ty\":{}}}",
                                             esc(f.name.as_str()), esc(&ty_str(tcx, tcx.type_of(f.did).skip_binder()))))
                            .collect();
                        format!("{{\"name\":{},\"kind\":{},\"fields\":[{}]}}", esc(v.name.as_str()), esc(kind), fs.join(","))
                    }).collect();
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    enums.push(format!("{{\"name\":{},\"path\":{},\"public\":{},\"variants\":[{}],\"blocked_reason\":null}}",
                                       esc(&name), esc(&fpath), public, vs.join(",")));
                }
                hir::ItemKind::Fn { sig: _, generics, body: body_id, .. } => {
                    let name = tcx.item_name(def_id.to_def_id()).to_string();
                    let public = tcx.visibility(def_id).is_public();
                    if generics.params.iter().any(|p| !matches!(p.kind, hir::GenericParamKind::Lifetime { .. })) {
                        functions.push(format!("{{\"name\":{},\"public\":{},\"blocked_reason\":\"generic function\"}}",
                                               esc(&name), public));
                        continue;
                    }
                    let fn_sig = tcx.fn_sig(def_id).skip_binder().skip_binder();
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
                        format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{},\"mut_param\":{}}}", esc(&pname), esc(&ty_str(tcx, *t)), esc(&orig_ty_str(tcx, *t)), is_mut)
                    }).collect();
                    let ret = ty_str(tcx, fn_sig.output());
                    let body_json = expr_json(tcx, typeck, body.value);
                    let fpath = tcx.def_path_str(def_id.to_def_id());
                    functions.push(format!(
                        "{{\"name\":{},\"path\":{},\"public\":{},\"params\":[{}],\"result\":{},\"body\":{},\"blocked_reason\":null}}",
                        esc(&name), esc(&fpath), public, params.join(","), esc(&ret), body_json
                    ));
                }
                hir::ItemKind::Impl(imp) if imp.of_trait.is_none() => {
                    if !imp.generics.params.is_empty() {
                        let self_ty = ty_str(tcx, tcx.type_of(def_id).skip_binder());
                        for item_ref in imp.items {
                            let m_def = item_ref.owner_id.def_id;
                            if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                                continue;
                            }
                            let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                            let public = tcx.visibility(m_def).is_public();
                            methods.push(format!(
                                "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":\"generic impl\"}}",
                                esc(&self_ty), esc(&m_name), public
                            ));
                        }
                        continue;
                    }
                    let self_ty = ty_str(tcx, tcx.type_of(def_id).skip_binder());
                    for item_ref in imp.items {
                        let m_def = item_ref.owner_id.def_id;
                        if !matches!(tcx.def_kind(m_def), hir::def::DefKind::AssocFn) {
                            continue;
                        }
                        let m_name = tcx.item_name(m_def.to_def_id()).to_string();
                        let public = tcx.visibility(m_def).is_public();
                        let generics = tcx.generics_of(m_def);
                        if !generics.own_params.is_empty() {
                            methods.push(format!(
                                "{{\"type\":{},\"name\":{},\"public\":{},\"blocked_reason\":\"generic method\"}}",
                                esc(&self_ty), esc(&m_name), public
                            ));
                            continue;
                        }
                        let fn_sig = tcx.fn_sig(m_def).skip_binder().skip_binder();
                        let typeck = tcx.typeck(m_def);
                        let body = tcx.hir_body_owned_by(m_def);
                        let params: Vec<String> = body.params.iter().zip(fn_sig.inputs().iter()).map(|(p, t)| {
                            let pname = match p.pat.kind {
                                hir::PatKind::Binding(_, _, ident, None) => ident.name.as_str().to_string(),
                                _ => "_".to_string(),
                            };
                            format!("{{\"name\":{},\"ty\":{},\"orig_ty\":{}}}", esc(&pname), esc(&ty_str(tcx, *t)), esc(&orig_ty_str(tcx, *t)))
                        }).collect();
                        let ret = ty_str(tcx, fn_sig.output());
                        let body_json = expr_json(tcx, typeck, body.value);
                        let mpath = tcx.def_path_str(m_def.to_def_id());
                        methods.push(format!(
                            "{{\"type\":{},\"name\":{},\"path\":{},\"public\":{},\"params\":[{}],\"result\":{},\"body\":{},\"blocked_reason\":null}}",
                            esc(&self_ty), esc(&m_name), esc(&mpath), public, params.join(","), esc(&ret), body_json
                        ));
                    }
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
            "{{\"crate\":{},\"crate_type\":{},\"structs\":[{}],\"enums\":[{}],\"functions\":[{}],\"methods\":[{}]}}",
            esc(&crate_name), esc(&crate_type), structs.join(","), enums.join(","), functions.join(","), methods.join(",")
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
