#![feature(rustc_private)]
extern crate rustc_ast;
extern crate rustc_driver;
extern crate rustc_parse;
extern crate rustc_session;
extern crate rustc_span;

use rustc_ast as ast;
use rustc_ast::visit::{self, Visitor};
use rustc_session::parse::ParseSess;
use rustc_span::symbol::sym;
use std::env;
use std::path::Path;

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

fn has_cfg_test(attrs: &[ast::Attribute]) -> bool {
    for attr in attrs {
        if attr.has_name(sym::cfg) {
            if let Some(items) = attr.meta_item_list() {
                for item in items {
                    if item.has_name(sym::test) {
                        return true;
                    }
                }
            }
        }
    }
    false
}

fn has_test_attr(attrs: &[ast::Attribute]) -> bool {
    for attr in attrs {
        if attr.has_name(sym::test) {
            return true;
        }
        if let ast::AttrKind::Normal(norm) = &attr.kind {
            if let Some(last) = norm.item.path.segments.last() {
                if last.ident.name == sym::test {
                    return true;
                }
            }
        }
    }
    false
}

fn ty_simple_name(ty: &ast::Ty) -> String {
    match &ty.kind {
        ast::TyKind::Path(_, path) => path
            .segments
            .iter()
            .map(|s| s.ident.name.as_str())
            .collect::<Vec<_>>()
            .join("::"),
        _ => "_".to_string(),
    }
}

struct FnCounter {
    file: String,
    in_cfg_test: bool,
    impl_type: Option<String>,
    items: Vec<(String, String, Option<String>, bool)>,
}

impl<'ast> Visitor<'ast> for FnCounter {
    fn visit_item(&mut self, item: &'ast ast::Item) {
        let prev_cfg = self.in_cfg_test;
        if has_cfg_test(&item.attrs) {
            self.in_cfg_test = true;
        }
        let is_test = self.in_cfg_test || has_test_attr(&item.attrs);
        match &item.kind {
            ast::ItemKind::Fn(f) => {
                if f.body.is_some() {
                    self.items.push((
                        self.file.clone(),
                        f.ident.name.as_str().to_string(),
                        self.impl_type.clone(),
                        is_test,
                    ));
                }
                visit::walk_item(self, item);
            }
            ast::ItemKind::Impl(imp) => {
                let prev_impl = self.impl_type.clone();
                self.impl_type = Some(ty_simple_name(&imp.self_ty));
                visit::walk_item(self, item);
                self.impl_type = prev_impl;
            }
            ast::ItemKind::Trait(tr) => {
                let prev_impl = self.impl_type.clone();
                self.impl_type = Some(tr.ident.name.as_str().to_string());
                visit::walk_item(self, item);
                self.impl_type = prev_impl;
            }
            _ => visit::walk_item(self, item),
        }
        self.in_cfg_test = prev_cfg;
    }

    fn visit_assoc_item(&mut self, item: &'ast ast::AssocItem, ctxt: ast::visit::AssocCtxt) {
        let prev_cfg = self.in_cfg_test;
        if has_cfg_test(&item.attrs) {
            self.in_cfg_test = true;
        }
        let is_test = self.in_cfg_test || has_test_attr(&item.attrs);
        if let ast::AssocItemKind::Fn(f) = &item.kind {
            if f.body.is_some() {
                self.items.push((
                    self.file.clone(),
                    f.ident.name.as_str().to_string(),
                    self.impl_type.clone(),
                    is_test,
                ));
            }
        }
        visit::walk_assoc_item(self, item, ctxt);
        self.in_cfg_test = prev_cfg;
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let files: Vec<String> = if args.len() == 1 && args[0].starts_with('@') {
        std::fs::read_to_string(&args[0][1..])
            .unwrap_or_default()
            .lines()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect()
    } else {
        args
    };
    rustc_span::create_session_globals_then(rustc_span::edition::Edition::Edition2024, &[], None, || {
        let psess = ParseSess::new();
        let mut all_items: Vec<(String, String, Option<String>, bool)> = Vec::new();
        let mut parse_errors: Vec<String> = Vec::new();
        for fpath in &files {
            let path = Path::new(fpath);
            let mut parser = match rustc_parse::new_parser_from_file(
                &psess,
                path,
                rustc_parse::lexer::StripTokens::Nothing,
                None,
            ) {
                Ok(p) => p,
                Err(errs) => {
                    for e in errs {
                        e.cancel();
                    }
                    parse_errors.push(fpath.clone());
                    continue;
                }
            };
            match parser.parse_crate_mod() {
                Ok(krate) => {
                    let mut counter = FnCounter {
                        file: fpath.clone(),
                        in_cfg_test: false,
                        impl_type: None,
                        items: Vec::new(),
                    };
                    counter.visit_crate(&krate);
                    all_items.extend(counter.items);
                }
                Err(err) => {
                    err.cancel();
                    parse_errors.push(fpath.clone());
                }
            }
        }
        let prod_fns = all_items.iter().filter(|x| !x.3).count();
        let test_fns = all_items.iter().filter(|x| x.3).count();
        let json_items: Vec<String> = all_items
            .iter()
            .map(|(f, n, imp, t)| {
                let imp_json = match imp {
                    Some(s) => esc(s),
                    None => "null".to_string(),
                };
                format!(
                    "{{\"file\":{},\"name\":{},\"impl_type\":{},\"is_test\":{}}}",
                    esc(f),
                    esc(n),
                    imp_json,
                    t
                )
            })
            .collect();
        let errs_json: Vec<String> = parse_errors.iter().map(|e| esc(e)).collect();
        println!(
            "{{\"prod_fns\":{},\"test_fns\":{},\"parse_errors\":[{}],\"functions\":[{}]}}",
            prod_fns,
            test_fns,
            errs_json.join(","),
            json_items.join(",")
        );
    });
}
